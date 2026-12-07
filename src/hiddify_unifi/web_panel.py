"""Authenticated local API for the native Hiddify UniFi panel.

Managed connections use ordinary UniFi VPN profiles; policy assignment stays
in UniFi. This service serves JSON only and never discloses subscription URLs.
Access is gated by UniFi nginx
auth.conf, which injects the authenticated X-UserId/X-UserRole headers into
an nginx-group-only UNIX socket. Direct untrusted HTTP access is forbidden.
"""
from __future__ import annotations

import argparse
import grp
import hmac
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import socketserver
import threading
import time
from urllib.parse import urlsplit

from . import __version__, __channel__, __core_version__, settings, telemetry
from .engine import stage_engine_config, EngineConfigError
from .bridge import stage_bridge, BridgeError
from .binding import BindingError
from .native_dataplane import NativeDataplane, DataplaneError
from .native_ui_sync import status as native_ui_status
from .subscriptions import SubscriptionStore, SubscriptionError, public_subscription
from .client_runtime import TestClient, ClientError
from .unifi_api import LocalUniFiAPI, UniFiAPIError, valid_object_id
from .unifi_pilot import NativePilot, ProvisionError
from .connections import ConnectionManager, ConnectionError, locked, records, read_record
from .connection_jobs import ConnectionJobs, ConnectionJobError
from .endpoint import EndpointError
from .candidates import CandidateError
from .diagnostics import DiagnosticError

SOCKET_PATH = Path("/run/hiddify-unifi-panel/admin.sock")
ROOT = Path("/data/hiddify-native")
MAX_BODY = 8192
MAX_STATE = 256 * 1024


class PanelError(ValueError):
    """Sanitized, user-safe errors only."""


class _ReadSnapshot:
    """One read of each native collection per state request, including failures."""

    def __init__(self, api):
        self.api, self.values, self.failed = api, {}, set()

    def _read(self, name):
        if name in self.failed:
            raise UniFiAPIError("UniFi state is temporarily unavailable")
        if name not in self.values:
            try:
                self.values[name] = getattr(self.api, name)()
            except Exception as error:
                self.failed.add(name)
                raise UniFiAPIError("UniFi state is temporarily unavailable") from error
        return self.values[name]

    def networks(self):
        return self._read("networks")

    def routes(self):
        return self._read("routes")


class StateProvider:
    """Managed connections and private subscriptions for authenticated admins."""

    def __init__(self, root: Path | str = ROOT):
        self.root = Path(root)
        self.client = TestClient(root)
        self._ui_lock = threading.Lock()
        self._ui_state = None
        self._ui_checked = 0

    def state(self, owner: dict) -> dict:
        backend = LocalUniFiAPI(owner)
        backend.read_timeout = 4
        api = _ReadSnapshot(backend)
        backend_ok = False
        targets = []
        try:
            networks = api.networks()
            # Retained for legacy previews; no LAN is selected by Add connection.
            targets = [
                {"id": n["_id"], "name": n["name"]}
                for n in networks
                if n.get("purpose") in ("corporate", "vlan-only")
                and valid_object_id(n.get("_id"))
                and isinstance(n.get("name"), str)
                and len(n["name"]) <= 120
            ]
            targets.sort(key=lambda t: t["name"].casefold())
            backend_ok = True
        except (OSError, ValueError):
            targets = []
        try:
            subscriptions = [public_subscription(s) for s in SubscriptionStore(self.root).list()]
        except (OSError, ValueError, KeyError, TypeError):
            subscriptions = []
        # Asset hashing is a diagnostic, not part of the 3-second connection
        # poll. Legacy TUN, namespace and SOCKS probes are not run from /state.
        with self._ui_lock:
            if self._ui_state is None or time.monotonic() - self._ui_checked >= 30:
                try:
                    self._ui_state = native_ui_status(self.root)
                except (OSError, ValueError):
                    self._ui_state = {"state": "unverified", "staged": False,
                                      "embedded_current": False, "served_current": False,
                                      "message": "Native UI verification is unavailable"}
                self._ui_checked = time.monotonic()
            native_ui = self._ui_state
        connections = ConnectionManager(self.root, api).list()
        operation_error = None
        try:
            connection_operation = ConnectionJobs(self.root).status()
        except (ConnectionJobError, OSError):
            connection_operation = None
            operation_error = "Connection operation status is unavailable; refresh before changing connections"
        for subscription in subscriptions:
            subscription["used_by"] = [{"connection_id": row.get("connection_id"), "name": row.get("name", "Connection")}
                                       for row in connections if row.get("alias") == subscription["alias"]]
        return {
            "connections": connections,
            "connection_operation": connection_operation,
            "connection_operation_error": operation_error,
            "version": __version__,
            "channel": __channel__,
            "mode": "native-connections",
            "site": "default",
            "native_ui": native_ui,
            "native_menu_registered": bool(native_ui.get("staged")
                                           and native_ui.get("embedded_current")
                                           and native_ui.get("served_current")),
            "network_api_available": backend_ok,
            "subscriptions": subscriptions,
            "targets": targets,
            "activation_supported": True,
            "changes_made": False,
        }

    def connection_action(self, owner: dict, path: str, data: dict) -> dict:
        """Explicit saved-connection operations, never implicit policy changes."""
        jobs = ConnectionJobs(self.root)
        if path in ("/connections/operation/status", "/connections/operation/cancel"):
            allowed = {"job_id"}
            if (not isinstance(data, dict) or set(data) - allowed
                    or path.endswith("/cancel") and set(data) != allowed):
                raise PanelError("Select the current connection operation")
            if path.endswith("/cancel"):
                return jobs.cancel(data["job_id"])
            return jobs.status(data.get("job_id"))
        fields = {
            "/connections/create": {"name", "alias", "endpoint_id", "enabled"},
            "/connections/update": {"slot", "connection_id", "name", "alias", "endpoint_id", "enabled"},
            "/connections/enable": {"slot", "connection_id", "enabled"},
            "/connections/delete": {"slot", "connection_id"},
        }
        optional = {"selection_mode", "candidate_ids"} if path in ("/connections/create", "/connections/update") else set()
        if path in ("/connections/create", "/connections/update", "/connections/enable"):
            optional = optional | {"request_id"}
        if (not isinstance(data, dict) or path not in fields
                or not fields[path] <= set(data) or set(data) - fields[path] - optional):
            raise PanelError("Invalid connection operation or parameters")
        if "slot" in data and (type(data["slot"]) is not int or not 1 <= data["slot"] <= 4):
            raise PanelError("Select a saved connection")
        if "connection_id" in data and (not isinstance(data["connection_id"], str)
                or not re.fullmatch(r"[a-f0-9]{32}", data["connection_id"])):
            raise PanelError("Refresh and select the current saved connection")
        if "enabled" in data and type(data["enabled"]) is not bool:
            raise PanelError("Choose whether to enable the connection")
        if "request_id" in data and (not isinstance(data["request_id"], str)
                or not re.fullmatch(r"[a-f0-9]{32}", data["request_id"])):
            raise PanelError("Invalid connection request identifier")
        command = {key: value for key, value in data.items() if key != "request_id"}
        mode = data.get("selection_mode", "manual")
        if (path in ("/connections/update", "/connections/enable")
                and "selection_mode" not in data and data.get("enabled") is True):
            with locked(self.root):
                current = read_record(self.root, data["slot"])
            if current["connection_id"] != data["connection_id"]:
                raise PanelError("This connection was replaced; refresh before applying changes")
            mode = current.get("selection_mode", "manual")
        if data.get("enabled") is True and mode == "automatic":
            return {"operation": jobs.start(owner, path.rsplit("/", 1)[-1], command,
                                             request_id=data.get("request_id"))}
        if "slot" in data:
            if data.get("enabled") is False:
                # Cancellation is recorded before Stop changes generation, so
                # an in-flight candidate scan cannot later enable this profile.
                jobs.cancel_for(data["slot"], data["connection_id"])
            else:
                operation = jobs.status()
                if (operation and operation.get("state") in ("queued", "running", "cancelling")
                        and operation.get("slot") == data["slot"]
                        and operation.get("connection_id") == data["connection_id"]):
                    raise PanelError("Wait for or cancel this connection's server selection before editing it")
        manager = ConnectionManager(self.root, LocalUniFiAPI(owner))
        selection = {key: data[key] for key in ("selection_mode", "candidate_ids") if key in data}
        if path == "/connections/create":
            return manager.create(data["name"], data["alias"], data["endpoint_id"], data["enabled"], **selection)
        if path == "/connections/update":
            return manager.update(data["slot"], data["name"], data["alias"],
                                  data["endpoint_id"], data["enabled"], expected_id=data["connection_id"], **selection)
        if path == "/connections/enable":
            return manager.set_enabled(data["slot"], data["enabled"], expected_id=data["connection_id"])
        return manager.delete(data["slot"], expected_id=data["connection_id"])

    def beta_action(self, owner: dict, path: str, data: dict):
        """Authenticated settings, observed history and isolated probe jobs."""
        from .diagnostics import DiagnosticJobs
        fields = {
            "/settings/get": set(), "/settings/update": {"revision", "settings"},
            "/events/list": set(), "/history": {"hours"},
            "/diagnostics/start": {"alias"}, "/diagnostics/status": set(),
            "/diagnostics/cancel": {"job_id"},
        }
        optional = {"/events/list": {"limit"}, "/diagnostics/start": {"candidate_ids"},
                    "/diagnostics/status": {"job_id"}}.get(path, set())
        if (not isinstance(data, dict) or path not in fields
                or not fields[path] <= set(data) or set(data) - fields[path] - optional):
            raise PanelError("Invalid settings or diagnostics operation")
        if path.startswith("/settings/"):
            if path == "/settings/update":
                result = settings.update(self.root, data["settings"], data["revision"])
                self._event("settings", "Health and automatic recovery settings were updated")
            else:
                result = settings.snapshot(self.root)
            return {"version": __version__, "channel": __channel__, "core_version": __core_version__, **result}
        if path == "/events/list":
            return telemetry.events(self.root, data.get("limit", 100))
        if path == "/history":
            with locked(self.root):
                current = records(self.root)
            config = settings.load(self.root)
            return telemetry.history(self.root, data["hours"], current=current,
                                     health_interval=config["health_interval"], health_timeout=config["health_timeout"])
        jobs = DiagnosticJobs(self.root)
        if path == "/diagnostics/start":
            return jobs.start(data["alias"], data.get("candidate_ids", []))
        if path == "/diagnostics/cancel":
            return jobs.cancel(data["job_id"])
        return jobs.status(data.get("job_id"))

    def _event(self, kind, message):
        try:
            telemetry.event(self.root, None, kind, message)
        except Exception:
            # Logging must not turn a committed operation into a retry.
            pass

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
        if not valid_object_id(value):
            raise PanelError("Select an existing LAN network")
        return NativePilot(self.root, LocalUniFiAPI(owner)).plan(slot, name, kind, value)


    def native_action(self, owner: dict, path: str, data: dict) -> dict:
        """Explicit, disabled-only native VPN/PBR experiment.

        This handler never enables a UniFi VPN/PBR or starts host routing.
        Only an authenticated local UniFi owner/admin can initiate it through
        the CSRF-protected private UNIX socket.
        """
        if not isinstance(data, dict):
            raise PanelError("Expected a JSON object")
        if path == "/native/stage":
            if set(data) != {"alias", "endpoint_id"}:
                raise PanelError("Choose exactly one saved subscription endpoint")
            if not isinstance(data["alias"], str) or not isinstance(data["endpoint_id"], str):
                raise PanelError("Invalid selected server")
            # Refuse replacing any existing staged identity. Changing a live
            # WireGuard identity would strand native UniFi profiles.
            root = self.root
            folder = root / "connections/1"
            if (root / "managed/1").exists():
                raise PanelError("Slot 1 belongs to a saved connection; use its connection controls")
            if (folder / "engine.json").exists() or (folder / "bridge-staging.json").exists():
                raise PanelError("Slot 1 is already staged; reconcile before changing identity")
            core = root / "bin/hiddify-core"
            staged = stage_engine_config(root, data["alias"], data["endpoint_id"],
                                         1, str(core))
            try:
                bridge = stage_bridge(root, 1)
            except Exception:
                # The config is not activated; a partial stage must remain
                # available for inspection rather than silently overwritten.
                raise PanelError("Bridge staging incomplete; manual review required")
            return {
                "slot": 1, "state": "staged-only",
                "engine_ready": staged["status"] == "staged-only",
                "bridge_ready": bridge["status"] == "staged-only",
                "native_profile_created": False,
                "pbr_enabled": False,
            }
        if path in ("/native/plan", "/native/provision-disabled"):
            expected = {"slot", "name", "target_type", "target_value"}
            if path == "/native/provision-disabled":
                expected.add("confirmed")
            if set(data) != expected:
                raise PanelError("Invalid native VPN request fields")
            slot = data.get("slot")
            if type(slot) is not int or slot != 1:
                raise PanelError("Only pilot slot 1 is supported")
            if data.get("target_type") != "NETWORK":
                raise PanelError("Choose one explicit LAN network")
            if not valid_object_id(data.get("target_value")):
                raise PanelError("Choose a valid LAN network")
            if not isinstance(data.get("name"), str) or not 1 <= len(data["name"]) <= 64:
                raise PanelError("Enter a native VPN profile name")
            # Require both config bundles to be valid before even previewing
            # a proposal that will appear in the native UniFi VPN Client list.
            NativeDataplane(self.root).plan()
            pilot = NativePilot(self.root, LocalUniFiAPI(owner))
            if path == "/native/plan":
                return pilot.plan(slot, data["name"], "NETWORK", data["target_value"])
            if data.get("confirmed") is not True:
                raise PanelError("Explicit disabled-only provisioning confirmation required")
            return pilot.apply_disabled(slot, data["name"], "NETWORK",
                                        data["target_value"], confirmed=True)
        if path == "/native/inspect":
            if data != {"slot": 1}:
                raise PanelError("Only pilot slot 1 is supported")
            state = NativePilot(self.root, LocalUniFiAPI(owner)).inspect(1)
            return {"pilot": state, "dataplane": NativeDataplane(self.root).status()}
        if path == "/native/rollback-disabled":
            if data != {"slot": 1, "confirmed": True}:
                raise PanelError("Explicit rollback confirmation required")
            return NativePilot(self.root, LocalUniFiAPI(owner)).rollback_disabled(
                1, confirmed=True)
        raise PanelError("Unsupported native VPN operation")


    def client_action(self, owner: dict, path: str, data: dict) -> dict:
        if not isinstance(data, dict):
            raise PanelError("Expected a JSON object")
        fields = {
            "/subscription/add": {"alias", "url"},
            "/subscription/refresh": {"alias"},
            "/subscription/update": {"alias", "name", "url", "revision"},
            "/subscription/delete": {"alias", "revision"},
            "/endpoints": {"alias"},
            "/client/start": {"alias", "endpoint_id"},
            "/client/stop": set(),
            "/client/test": set(),
        }
        optional = {"name"} if path == "/subscription/add" else set()
        if path not in fields or not fields[path] <= set(data) or set(data) - fields[path] - optional:
            raise PanelError("Invalid client operation or parameters")
        if path == "/subscription/add":
            result = self.client.add(data["alias"], data["url"], data.get("name"))
            self._event("subscription", "A subscription was added")
            return result
        if path == "/subscription/refresh":
            result = self.client.refresh(data["alias"])
            self._event("subscription", "A subscription was refreshed")
            return result
        if path == "/subscription/update":
            result = self.client.update_subscription(data["alias"], data["name"], data["url"], data["revision"])
            self._event("subscription", "A subscription was updated")
            return result
        if path == "/subscription/delete":
            result = self.client.delete_subscription(data["alias"], data["revision"])
            self._event("subscription", "An unused subscription was deleted")
            return result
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
    # UniFi's trusted nginx auth.conf/proxy.conf supplies X-Expected-Csrf-Token
    # (server session) and X-Provided-Csrf-Token (X-CSRF-Token from browser).
    # Match the proven Amnezia UniFi authorization contract; do not generate
    # a separate token which overwrites the UniFi response token.
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            # Never log paths, credentials, admin IDs or native errors.
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def reply(self, body: dict, status: int = 200):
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
                return self.reply(result)
            except Exception:
                return self.reply({"error": "Hiddify panel state unavailable"}, 503)

        def do_POST(self):
            owner = _trusted_admin(self)
            if owner is None:
                return self.reply({"error": "UniFi administrator session required"}, 403)
            paths = {"/plan", "/subscription/add", "/subscription/refresh",
                     "/subscription/update", "/subscription/delete",
                     "/endpoints", "/client/start", "/client/stop", "/client/test",
                     "/native/stage", "/native/plan", "/native/provision-disabled",
                     "/native/inspect", "/native/rollback-disabled",
                     "/connections/create", "/connections/update",
                     "/connections/enable", "/connections/delete",
                     "/connections/operation/status", "/connections/operation/cancel",
                     "/settings/get", "/settings/update", "/events/list", "/history",
                     "/diagnostics/start", "/diagnostics/status", "/diagnostics/cancel"}
            if self.path not in paths:
                return self.reply({"error": "Not found"}, 404)
            if (self.path.startswith(("/native/", "/connections/", "/subscription/", "/settings/", "/events/", "/diagnostics/"))
                    or self.path == "/history") and not _same_origin(self):
                return self.reply({"error": "This operation requires a same-origin UniFi admin session"}, 403)
            expected = self.headers.get("X-Expected-Csrf-Token", "")
            provided = self.headers.get("X-Provided-Csrf-Token", "")
            if not expected or not hmac.compare_digest(expected, provided):
                return self.reply({"error": "Refresh the UniFi page: CSRF token is unavailable or expired"}, 403)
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
                elif self.path.startswith("/native/"):
                    result = provider.native_action(owner, self.path, data)
                elif self.path.startswith("/connections/"):
                    result = provider.connection_action(owner, self.path, data)
                elif self.path.startswith(("/settings/", "/events/", "/diagnostics/")) or self.path == "/history":
                    result = provider.beta_action(owner, self.path, data)
                else:
                    result = provider.client_action(owner, self.path, data)
                if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_STATE:
                    raise PanelError("The result is too large; select fewer candidates")
                return self.reply(result)
            except (PanelError, ProvisionError, UniFiAPIError, ClientError,
                    SubscriptionError, EngineConfigError, BindingError,
                    BridgeError, DataplaneError, ConnectionError, EndpointError, settings.SettingsError,
                    CandidateError, DiagnosticError, ConnectionJobError) as exc:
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
    parser = argparse.ArgumentParser(description="Hiddify UniFi native panel control API")
    parser.add_argument("--serve", "--serve-readonly", dest="serve", action="store_true",
                        help="Listen on the authenticated systemd-created UNIX socket")
    args = parser.parse_args()
    if not args.serve:
        parser.error("Explicit --serve is required")
    try:
        serve()
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit("Unable to start authenticated Hiddify panel") from exc


if __name__ == "__main__":
    main()

