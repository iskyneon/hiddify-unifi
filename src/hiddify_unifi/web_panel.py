"""Authenticated local Hiddify test-client control panel.

No internet-facing socket, host route changes, native UniFi VPN/PBR writes,
or subscription-URL disclosure. Access is gated by UniFi nginx
auth.conf, which injects the authenticated X-UserId/X-UserRole headers into
an nginx-group-only UNIX socket. Direct untrusted HTTP access is forbidden.
"""
from __future__ import annotations

import argparse
import grp
import hmac
import hashlib
import secrets
import time
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import socketserver
from urllib.parse import urlsplit

from . import __version__
from .engine import slot_spec
from .native import query_native_clients, NativeInventoryError
from .namespace import Namespace, NamespaceError
from .subscriptions import SubscriptionStore, SubscriptionError
from .client_runtime import TestClient, ClientError
from .unifi_api import LocalUniFiAPI, UniFiAPIError
from .unifi_pilot import NativePilot, ProvisionError

SOCKET_PATH = Path("/run/hiddify-unifi-panel/admin.sock")
ROOT = Path("/data/hiddify-native")
MAX_BODY = 8192
MAX_STATE = 256 * 1024


class PanelError(ValueError):
    """Sanitized, user-safe errors only."""


class StateProvider:
    """Local proxy test client state plus read-only UniFi inventory."""

    def __init__(self, root: Path | str = ROOT):
        self.root = Path(root)
        self.client = TestClient(root)

    def state(self, owner: dict) -> dict:
        api = LocalUniFiAPI(owner)
        backend_ok = False
        targets = []
        native = None
        try:
            networks = api.networks()
            # IDs are valid references needed by the explicit LAN selector.
            targets = [
                {"id": n["_id"], "name": n["name"]}
                for n in networks
                if n.get("purpose") in ("corporate", "vlan-only")
                and isinstance(n.get("_id"), str)
                and isinstance(n.get("name"), str)
                and len(n["name"]) <= 120
                and re.fullmatch(r"[a-fA-F0-9]{24}", n["_id"])
            ]
            targets.sort(key=lambda t: t["name"].casefold())
            backend_ok = True
        except (OSError, ValueError):
            targets = []
        try:
            native = query_native_clients()
        except (OSError, ValueError):
            pass
        try:
            subscriptions = [
                {"alias": s["alias"], "count": s["count"],
                 "updated_utc": s["updated_utc"]}
                for s in SubscriptionStore(self.root).list()
            ]
        except (OSError, ValueError, KeyError, TypeError):
            subscriptions = []
        try:
            ns = Namespace(self.root).status()
            namespace = {
                "exists": bool(ns.get("exists")),
                "owned": bool(ns.get("owned")),
                "isolation": ns.get("isolation", "unverified"),
            }
        except (OSError, ValueError):
            namespace = {"exists": False, "owned": False, "isolation": "unavailable"}
        slots = []
        for slot in range(1, 5):
            spec = slot_spec(slot)
            folder = self.root / "connections" / str(slot)
            profile, pbr = "not-provisioned", "not-provisioned"
            if (folder / "unifi-pilot-journal.json").exists():
                try:
                    state = NativePilot(self.root, api).inspect(slot)
                    profile, pbr = state["native_profile"], state["pbr"]
                except (OSError, ValueError, KeyError):
                    profile, pbr = "manual-review", "manual-review"
            slots.append({
                "slot": slot, "tun": spec["tun"], "bridge": spec["bridge"],
                "port": spec["bridge_port"],
                "engine_staged": (folder / "engine.json").is_file(),
                "bridge_staged": (folder / "bridge-staging.json").is_file(),
                "profile": profile, "pbr": pbr,
            })
        return {
            "version": __version__,
            "mode": "client-test",
            "native_menu_registered": False,
            "network_api_available": backend_ok,
            "namespace": namespace,
            "subscriptions": subscriptions,
            "slots": slots,
            "native": native,
            "targets": targets,
            "activation_supported": False,
            "client": self.client.status(),
            "changes_made": False,
        }

    def plan(self, owner: dict, data: dict) -> dict:
        if not isinstance(data, dict) or set(data) != {
                "slot", "name", "target_type", "target_value"}:
            raise PanelError("Invalid request fields")
        slot = data.get("slot")
        if type(slot) is not int or not 1 <= slot <= 4:
            raise PanelError("Select a valid VPN slot")
        name, kind, value = (data.get(x) for x in
                             ("name", "target_type", "target_value"))
        if not isinstance(kind, str) or kind != "NETWORK":
            raise PanelError("Only a specific LAN network may be previewed")
        if not isinstance(name, str) or not 1 <= len(name) <= 64:
            raise PanelError("Enter a VPN profile name")
        if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{24}", value):
            raise PanelError("Select an existing LAN network")
        return NativePilot(self.root, LocalUniFiAPI(owner)).plan(slot, name, kind, value)


    def client_action(self, owner: dict, path: str, data: dict) -> dict:
        if not isinstance(data, dict):
            raise PanelError("Expected a JSON object")
        fields = {
            "/subscription/add": {"alias", "url"},
            "/subscription/refresh": {"alias"},
            "/endpoints": {"alias"},
            "/client/start": {"alias", "endpoint_id"},
            "/client/stop": set(),
            "/client/test": set(),
        }
        if path not in fields or set(data) != fields[path]:
            raise PanelError("Invalid client operation or parameters")
        if path == "/subscription/add":
            return self.client.add(data["alias"], data["url"])
        if path == "/subscription/refresh":
            return self.client.refresh(data["alias"])
        if path == "/endpoints":
            return {"endpoints": self.client.endpoints(data["alias"])}
        if path == "/client/start":
            return self.client.start(data["alias"], data["endpoint_id"])
        if path == "/client/stop":
            return self.client.stop()
        return self.client.test()


def _trusted_admin(handler: BaseHTTPRequestHandler) -> dict | None:
    """Only meaningful behind trusted nginx proxy and group-restricted UDS."""
    user = handler.headers.get("X-UserId", "")
    role = handler.headers.get("X-UserRole", "").lower()
    if (re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", user)
            and role in {"owner", "super_admin", "admin"}):
        return {"id": user, "role": role}
    return None


def _same_origin(handler: BaseHTTPRequestHandler) -> bool:
    host = handler.headers.get("Host", "")
    origin = handler.headers.get("Origin", "")
    try:
        parts = urlsplit(origin)
        # Exact scheme/authority comparison; reject userinfo and non-HTTPS.
        return (parts.scheme == "https" and parts.netloc == host
                and not parts.path and not parts.query and not parts.fragment
                and parts.username is None and parts.password is None
                and bool(host) and len(host) <= 253)
    except ValueError:
        return False


def make_handler(provider: StateProvider):
    # The CSRF key is unique per server process. A token is only emitted
    # after nginx has authenticated a UniFi admin session, and requests
    # must also have a matching HTTPS Origin. Never accept a token that
    # a request can invent as both the expected and provided value.
    csrf_secret = secrets.token_bytes(32)

    def issue_csrf(user: str, timestamp: int | None = None) -> str:
        bucket = (int(time.time()) if timestamp is None else timestamp) // 900
        payload = (user + ":" + str(bucket)).encode("utf-8")
        return hmac.new(csrf_secret, payload, hashlib.sha256).hexdigest()

    def verify_csrf(user: str, value: str) -> bool:
        if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
            return False
        return (hmac.compare_digest(issue_csrf(user), value)
                or hmac.compare_digest(issue_csrf(user, int(time.time()) - 900), value))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            # Never log paths, credentials, admin IDs or native errors.
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def reply(self, body: dict, status: int = 200, csrf_token: str | None = None):
            raw = (json.dumps(body, ensure_ascii=False, separators=(",", ":"))
                   + "\n").encode("utf-8")
            self.send_response(status)
            for k, v in (
                ("Content-Type", "application/json; charset=utf-8"),
                ("Content-Length", str(len(raw))),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
                ("X-Frame-Options", "DENY"),
                ("Referrer-Policy", "no-referrer"),
                ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
            ):
                self.send_header(k, v)
            if csrf_token is not None:
                self.send_header("X-CSRF-Token", csrf_token)
            self.end_headers()
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            owner = _trusted_admin(self)
            if owner is None:
                return self.reply({"error": "UniFi administrator session required"}, 403)
            if self.path != "/state":
                return self.reply({"error": "Not found"}, 404)
            try:
                result = provider.state(owner)
                if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_STATE:
                    raise PanelError("Panel state exceeds the size limit")
                return self.reply(result, csrf_token=issue_csrf(owner["id"]))
            except Exception:
                return self.reply({"error": "Hiddify panel state unavailable"}, 503)

        def do_POST(self):
            owner = _trusted_admin(self)
            if owner is None:
                return self.reply({"error": "UniFi administrator session required"}, 403)
            paths = {"/plan", "/subscription/add", "/subscription/refresh",
                     "/endpoints", "/client/start", "/client/stop", "/client/test"}
            if self.path not in paths:
                return self.reply({"error": "Not found"}, 404)
            provided = self.headers.get("X-CSRF-Token", "")
            if not _same_origin(self) or not verify_csrf(owner["id"], provided):
                return self.reply({"error": "A valid same-origin session and CSRF token are required"}, 403)
            if self.headers.get("Transfer-Encoding") or (
                self.headers.get("Content-Type", "").split(";")[0] != "application/json"
            ):
                return self.reply({"error": "JSON request required"}, 400)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_BODY:
                    raise ValueError()
                data = json.loads(self.rfile.read(length))
                if self.path == "/plan":
                    result = provider.plan(owner, data)
                else:
                    result = provider.client_action(owner, self.path, data)
                return self.reply(result)
            except (PanelError, ProvisionError, UniFiAPIError, ClientError, SubscriptionError) as exc:
                return self.reply({"error": str(exc)}, 400)
            except (ValueError, KeyError, TypeError):
                return self.reply({"error": "Invalid JSON request"}, 400)
            except Exception:
                return self.reply({"error": "Hiddify client operation unavailable"}, 503)

        def do_PUT(self):
            self.reply({"error": "Unsupported method"}, 405)

        def do_DELETE(self):
            self.reply({"error": "Unsupported method"}, 405)

        def do_PATCH(self):
            self.reply({"error": "Unsupported method"}, 405)

    return Handler


class UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = False


def serve(socket_path: Path = SOCKET_PATH, root: Path = ROOT):
    """Start only on a trusted root-owned service, never a TCP listener."""
    if os.geteuid() != 0:
        raise PanelError("The panel UNIX socket service requires root")
    if socket_path != SOCKET_PATH:
        raise PanelError("The production panel socket path is fixed")
    directory = socket_path.parent
    if not directory.is_dir() or directory.is_symlink():
        raise PanelError("The trusted RuntimeDirectory must be created by systemd")
    if socket_path.exists() or socket_path.is_symlink():
        raise PanelError("Refusing to overwrite an existing panel socket")
    provider = StateProvider(root)
    group = grp.getgrnam("nginx").gr_gid
    old_mask = os.umask(0o117)
    try:
        server = UnixServer(str(socket_path), make_handler(provider))
        os.chown(socket_path, 0, group)
        os.chmod(socket_path, 0o660)
    finally:
        os.umask(old_mask)
    try:
        server.serve_forever(poll_interval=0.3)
    finally:
        server.server_close()
        socket_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Hiddify UniFi local test-client control panel")
    parser.add_argument("--serve-readonly", action="store_true",
                        help="Listen on the systemd-created UNIX socket; no native UniFi writes")
    args = parser.parse_args()
    if not args.serve_readonly:
        parser.error("Explicit --serve-readonly is required")
    try:
        serve()
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit("Unable to start isolated Hiddify read-only panel") from exc


if __name__ == "__main__":
    main()
