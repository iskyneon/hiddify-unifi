"""Functional, host-isolated Hiddify Core test client (SOCKS5/HTTP).

Runs one selected real proxy on 127.0.0.1:53180 via a separately hardened
systemd service. Does NOT change WAN, native UniFi profiles, TUN or PBR.
This is a usable on-gateway proxy client, NOT full LAN VPN routing.
"""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time
from contextlib import contextmanager
from urllib.parse import urlsplit, urlunsplit

from .engine import EngineConfigError, config_bytes, render_core_config
from .live_test import local_proxy_config
from .subscriptions import (
    SubscriptionStore, SubscriptionError, atomic_write,
    parse_config_with_core, check_alias, endpoints_from_config, public_subscription,
)

DEFAULT_ROOT = Path("/data/hiddify-native")
SERVICE = "hiddify-unifi-client.service"
PORT = 53180
TIMEOUT = 15
HEALTH_URL = "https://cp.cloudflare.com/generate_204"


class ClientError(ValueError):
    """Sanitized operator-facing error without credentials or server addresses."""


def _safe_subscription_url(url: object) -> str:
    if not isinstance(url, str):
        raise ClientError("Subscription URL is required")
    try:
        split = urlsplit(url.strip())
        without_fragment = urlunsplit((split.scheme, split.netloc,
                                      split.path, split.query, ""))
        from .subscriptions import check_url
        return check_url(without_fragment)
    except (ValueError, SubscriptionError) as exc:
        raise ClientError("Use a valid HTTPS subscription URL") from exc


@contextmanager
def _lock(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = root / ".client-control.lock"
    descriptor = os.open(file, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _run(*argv: str, timeout: int = 18) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ClientError("Local Hiddify service is unavailable") from exc


def _service_active(runner, service: str = SERVICE) -> bool:
    result = runner("systemctl", "is-active", "--quiet", service)
    return result.returncode == 0


def _port_ready(port: int = PORT) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def _service_result(runner) -> dict:
    """Allowlisted systemd machine data only; never expose Core stderr or config."""
    try:
        cmd = runner(
            "systemctl", "show", SERVICE, "--no-pager",
            "--property=ActiveState,SubState,Result,ExecMainStatus,NRestarts",
        )
        if cmd.returncode:
            return {}
        output = getattr(cmd, "stdout", b"")
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
        result = {}
        for line in str(output).splitlines():
            field, sep, value = line.partition("=")
            if sep and field in {"ActiveState", "SubState", "Result",
                                "ExecMainStatus", "NRestarts"}:
                result[field] = value[:48]
        return result
    except (OSError, ValueError, ClientError):
        return {}


class TestClient:
    """Single real Hiddify proxy endpoint managed by systemd."""

    __test__ = False

    def __init__(self, root: Path | str = DEFAULT_ROOT,
                 core: Path | str | None = None, runner=None, probe=None):
        self.root = Path(root)
        self.core = Path(core) if core is not None else self.root / "bin/hiddify-core"
        self.runtime = self.root / "runtime"
        self.config = self.runtime / "client.json"
        self.marker = self.runtime / "client-state.json"
        self.runner = runner or _run
        self.probe = probe or _port_ready

    def _installed(self) -> bool:
        return self.core.is_file() and os.access(self.core, os.X_OK)

    def status(self) -> dict:
        try:
            active = _service_active(self.runner)
        except ClientError:
            active = False
        health = _service_result(self.runner)
        service_state = health.get("ActiveState", "")
        state = "connected" if active and self.probe(PORT) else (
            "starting" if active else
            "error" if service_state == "failed" or (
                health.get("Result") not in ("", "success")
                and health.get("ExecMainStatus") not in (None, "", "0")
            ) else "stopped"
        )
        metadata = {}
        if self.marker.is_file() and not self.marker.is_symlink():
            try:
                payload = json.loads(self.marker.read_text(encoding="utf-8"))
                if isinstance(payload, dict) and payload.get("schema") == 1:
                    metadata = {
                        "alias": payload.get("alias"), "endpoint_id": payload.get("endpoint_id"),
                        "protocol": payload.get("protocol"),
                        "name": payload.get("name"),
                    }
            except (OSError, UnicodeError, ValueError):
                pass
        return {"mode": "local-proxy-test", "state": state,
                "proxy_host": "127.0.0.1", "proxy_port": PORT,
                "installed": self._installed(),
                "service_state": service_state or None,
                "service_result": health.get("Result") or None,
                "service_exit_code": health.get("ExecMainStatus") if state == "error" else None,
                "pbr_enabled": False, "native_vpn_profile_enabled": False,
                **metadata}

    def subscriptions(self) -> list:
        return SubscriptionStore(self.root, core_binary=str(self.core)).list()

    def endpoints(self, alias: str) -> list:
        from .candidates import candidate_metadata
        record = SubscriptionStore(self.root, core_binary=str(self.core)).show(check_alias(alias))
        return [candidate_metadata(x) for x in record["endpoints"]]

    def add(self, alias: str, url: str, name: str | None = None) -> dict:
        if not self._installed():
            raise ClientError("Install the Hiddify Core binary before adding subscriptions")
        with _lock(self.root):
            store = SubscriptionStore(self.root, core_binary=str(self.core))
            record = store.add(check_alias(alias), _safe_subscription_url(url), name)
            return public_subscription(record)

    def refresh(self, alias: str) -> dict:
        if not self._installed():
            raise ClientError("Hiddify Core is not installed")
        with _lock(self.root):
            store = SubscriptionStore(self.root, core_binary=str(self.core))
            record = store.refresh(check_alias(alias))
            return public_subscription(record)

    def update_subscription(self, alias, name, url, revision):
        if not isinstance(url, str):
            raise ClientError("Use a valid HTTPS subscription URL")
        replacement = _safe_subscription_url(url) if url.strip() else ""
        if replacement and not self._installed():
            raise ClientError("Hiddify Core is not installed")
        with _lock(self.root):
            store = SubscriptionStore(self.root, core_binary=str(self.core))
            record = store.update(alias, name, replacement, expected_revision=revision)
            return public_subscription(record)

    def delete_subscription(self, alias, revision):
        from .connections import locked, records
        alias = check_alias(alias)
        if not isinstance(revision, str) or not re.fullmatch(r"(?:[a-f0-9]{32}|[a-f0-9]{64})", revision):
            raise ClientError("Reopen the subscription before deleting it")
        # A concurrent Create must not pass its reference check while deletion
        # removes the subscription. No systemd/native operation occurs here.
        with locked(self.root, operation=True), _lock(self.root):
            with locked(self.root):
                dependencies = [row for row in records(self.root, strict=True) if row.get("alias") == alias]
            if dependencies:
                names = ", ".join(row["name"] for row in dependencies)
                raise ClientError("Subscription is used by saved connections: " + names)
            if self.marker.exists():
                try:
                    legacy = json.loads(self.marker.read_text())
                    if legacy.get("alias") == alias and _service_active(self.runner):
                        raise ClientError("Stop the legacy local test connection before deleting this subscription")
                except (OSError, ValueError, TypeError) as error:
                    if isinstance(error, ClientError):
                        raise
                    raise ClientError("Legacy subscription usage could not be verified") from error
            SubscriptionStore(self.root).remove(alias, expected_revision=revision)
            return {"alias": alias, "deleted": True}

    def _config_for(self, alias: str, endpoint_id: str) -> tuple[bytes, dict]:
        alias = check_alias(alias)
        if not isinstance(endpoint_id, str) or not re.fullmatch(r"[a-f0-9]{16}", endpoint_id):
            raise ClientError("Select a valid endpoint from this subscription")
        store = SubscriptionStore(self.root, core_binary=str(self.core))
        record = store.show(alias)
        matches = [item for item in record["endpoints"] if item["id"] == endpoint_id]
        if len(matches) != 1:
            raise ClientError("Selected endpoint no longer exists in the subscription")
        parsed = parse_config_with_core(store.config_path(alias).read_bytes(), str(self.core))
        tun = render_core_config(parsed, endpoint_id, 1)
        # Reuse the production-tested real ARM64 SOCKS config, without any
        # implicit direct outbound, router mode, transparent routing or TUN.
        proxy = local_proxy_config(tun, PORT)
        if (len(proxy["inbounds"]) != 1
                or proxy["inbounds"][0].get("listen") != "127.0.0.1"
                or len(proxy["outbounds"]) != 1
                or proxy["outbounds"][0].get("type") == "direct"):
            raise ClientError("Generated proxy configuration is unsafe")
        metadata = {
            "schema": 1, "alias": alias, "endpoint_id": endpoint_id,
            "name": matches[0]["name"], "protocol": matches[0]["protocol"],
        }
        return config_bytes(proxy), metadata

    def start(self, alias: str, endpoint_id: str) -> dict:
        if not self._installed():
            raise ClientError("Hiddify Core is not installed")
        with _lock(self.root):
            if _service_active(self.runner):
                raise ClientError("Stop the current connection before selecting another server")
            # Refuse unknown pre-existing owner files or symlinks.
            if self.config.is_symlink() or self.marker.is_symlink():
                raise ClientError("Runtime files have unrecognized ownership")
            payload, metadata = self._config_for(alias, endpoint_id)
            atomic_write(self.config, payload)
            atomic_write(self.marker, (json.dumps(metadata, ensure_ascii=False) + "\n").encode())
            # systemd remembers the previous failure even if we disable auto
            # restart; clearing that state is needed before starting again.
            self.runner("systemctl", "reset-failed", SERVICE)
            result = self.runner("systemctl", "start", SERVICE, timeout=30)
            if result.returncode != 0:
                health = _service_result(self.runner)
                raise ClientError(
                    "Hiddify Core start failed (systemd result: "
                    + (health.get("Result") or "unavailable")
                    + ", exit: " + (health.get("ExecMainStatus") or "unknown") + ")"
                )
            for _ in range(24):
                if not _service_active(self.runner):
                    health = _service_result(self.runner)
                    self.runner("systemctl", "stop", SERVICE, timeout=20)
                    raise ClientError(
                        "Hiddify Core exited before the local proxy opened "
                        "(result: " + (health.get("Result") or "unknown")
                        + ", exit: " + (health.get("ExecMainStatus") or "unknown") + ")"
                    )
                if self.probe(PORT):
                    return self.status()
                time.sleep(0.25)
            self.runner("systemctl", "stop", SERVICE, timeout=20)
            raise ClientError(
                "Core was started but did not listen on 127.0.0.1:53180. "
                "Check systemctl show hiddify-unifi-client.service."
            )

    def stop(self) -> dict:
        with _lock(self.root):
            result = self.runner("systemctl", "stop", SERVICE, timeout=20)
            if result.returncode != 0:
                raise ClientError("Could not stop Hiddify Core; review systemd status")
            # Disable autostart so a stopped experimental connection stays
            # stopped after a gateway reboot.
            self.runner("systemctl", "disable", SERVICE)
            return self.status()

    def test(self) -> dict:
        if not _service_active(self.runner) or not self.probe(PORT):
            raise ClientError("Start a Hiddify connection before testing")
        command = [
            "curl", "--silent", "--noproxy", "",
            "--proxy", f"socks5h://127.0.0.1:{PORT}",
            "--connect-timeout", "6", "--max-time", str(TIMEOUT),
            "--output", os.devnull, "--write-out", "%{http_code}",
            HEALTH_URL,
        ]
        try:
            result = subprocess.run(command, capture_output=True,
                                    timeout=TIMEOUT + 4, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return {"ok": False, "status": "timeout-or-unavailable",
                    "via_proxy": True}
        valid = result.returncode == 0 and result.stdout.strip() == b"204"
        return {"ok": valid, "status": "passed" if valid else "failed",
                "via_proxy": True, "http_code": 204 if valid else None}
