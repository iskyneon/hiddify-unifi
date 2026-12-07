"""Experimental host-native Hiddify dataplane for one *disabled-only* UniFi pilot.

Unlike the SOCKS client, the Core creates a host TUN. Only packets arriving
on our owned kernel WireGuard bridge use a separate fail-closed routing table.
The host's default route is never changed. No native UniFi VPN/PBR objects
are changed by this module. The installation process never calls start().

Running this on a real gateway requires an explicit pilot authorization and
a compatible local firewall; use Linux ARM64 CI tests before hardware tests.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from contextlib import contextmanager
import fcntl

from .engine import PROXY_TYPES, config_bytes, slot_spec
from .subscriptions import atomic_write

SERVICE = "hiddify-unifi-tun@1.service"
TABLE = "hiddify_unifi"
SLOT = 1
STATUS_FILE = "native-runtime.json"
ROUTE_PRIORITY = 5401
ROUTE_TABLE = 2401
CORE_WAIT_SECONDS = 12


class DataplaneError(ValueError):
    """Sanitized operator error; no keys, URLs or Core logs are displayed."""


def shell(*args: str, input: str | None = None,
          timeout: int = 12) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            args, input=input, text=True, capture_output=True,
            timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DataplaneError("A required local networking tool is unavailable") from exc


@contextmanager
def _exclusive(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = root / ".native-runtime.lock"
    fd = os.open(file, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def firewall() -> str:
    """Own nft table; no flush/change of UniFi or AWG-owned chains.

    An IPv4/IPv6 packet received from hidb1 can never be forwarded directly
    to WAN instead of the Hiddify TUN, even if policy routing disappears.
    """
    return (
        "table inet hiddify_unifi {\n"
        "  chain input {\n"
        "    type filter hook input priority -110; policy accept;\n"
        '    iifname != "lo" udp dport 53001 drop\n'
        "  }\n"
        "  chain forward {\n"
        "    type filter hook forward priority -110; policy accept;\n"
        '    iifname "hidb1" oifname != "hidt1" drop\n'
        '    iifname "hidt1" oifname != "hidb1" drop\n'
        "  }\n"
        "}\n"
    )


def guard_commands() -> list[tuple[str, ...]]:
    return [
        ("ip", "-4", "route", "replace", "blackhole", "default",
         "metric", "8192", "table", str(ROUTE_TABLE)),
        ("ip", "-6", "route", "replace", "unreachable", "default",
         "metric", "8192", "table", str(ROUTE_TABLE)),
        ("ip", "-4", "rule", "add", "pref", str(ROUTE_PRIORITY),
         "iif", "hidb1", "lookup", str(ROUTE_TABLE)),
        ("ip", "-6", "rule", "add", "pref", str(ROUTE_PRIORITY),
         "iif", "hidb1", "lookup", str(ROUTE_TABLE)),
    ]


def _check_json(path: Path) -> dict:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        raise DataplaneError("Staged configuration is unavailable or unowned")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError, OSError) as exc:
        raise DataplaneError("Staged configuration is invalid") from exc
    if not isinstance(value, dict):
        raise DataplaneError("Staged configuration is not an object")
    return value


class NativeDataplane:
    """One-slot pilot; injected runner permits deterministic offline tests."""

    def __init__(self, root: str | Path = "/data/hiddify-native",
                 *, runner=None, euid=None, sleep=None):
        self.root = Path(root)
        self.folder = self.root / "connections/1"
        self.marker = self.folder / STATUS_FILE
        self.run = runner or shell
        self.euid = euid if euid is not None else os.geteuid
        self.sleep = sleep or time.sleep

    def _exec(self, *args, input: str | None = None, required: bool = True):
        result = self.run(*args, input=input)
        if required and result.returncode:
            raise DataplaneError("Required networking operation failed: " + args[0])
        return result

    def _source(self, name: str) -> Path:
        file = self.folder / name
        if file.is_symlink() or not file.is_file() or file.stat().st_size > 2 * 1024 * 1024:
            raise DataplaneError("Missing or unrecognized staged native VPN file")
        return file

    def _validate_stage(self) -> dict:
        if self.root.is_symlink() or self.folder.is_symlink():
            raise DataplaneError("Unrecognized runtime directory")
        engine = self._source("engine.json")
        bridge = self._source("wg-bridge.conf")
        native = self._source("native-client.conf")
        e_meta = _check_json(self.folder / "staging.json")
        b_meta = _check_json(self.folder / "bridge-staging.json")
        if (e_meta.get("schema") != 1 or e_meta.get("slot") != SLOT
                or e_meta.get("status") != "staged-only"
                or e_meta.get("sha256") != hashlib.sha256(engine.read_bytes()).hexdigest()):
            raise DataplaneError("Staged Hiddify Core identity changed")
        if (b_meta.get("schema") != 1 or b_meta.get("slot") != SLOT
                or b_meta.get("status") != "staged-only"
                or b_meta.get("native_config_sha256") != hashlib.sha256(native.read_bytes()).hexdigest()
                or b_meta.get("loopback_endpoint") != "127.0.0.1:53001"):
            raise DataplaneError("Staged WireGuard bridge identity changed")
        config = _check_json(engine)
        items = config.get("inbounds")
        out = config.get("outbounds")
        if (not isinstance(items, list) or len(items) != 1
                or items[0].get("type") != "tun"
                or items[0].get("interface_name") != "hidt1"
                or items[0].get("auto_route") is not False
                or items[0].get("auto_redirect") is not False
                or not isinstance(out, list) or len(out) != 1
                or out[0].get("type") not in PROXY_TYPES
                or config.get("route", {}).get("final") != out[0].get("tag")):
            raise DataplaneError("Unsafe Hiddify TUN configuration")
        text = bridge.read_text(encoding="utf-8")
        if (not re.search(r"(?m)^ListenPort\s*=\s*53001\s*$", text)
                or "[Interface]" not in text or "[Peer]" not in text):
            raise DataplaneError("WireGuard bridge port or configuration changed")
        return {"tun": "hidt1", "bridge": "hidb1", "slot": SLOT,
                "engine_sha256": e_meta["sha256"],
                "bridge_sha256": hashlib.sha256(bridge.read_bytes()).hexdigest()}

    def plan(self) -> dict:
        stages = self._validate_stage()
        return {
            "stage": "experimental-native-host",
            "slot": SLOT,
            "bridge": stages["bridge"], "tun": stages["tun"],
            "loopback_port": 53001, "route_table": ROUTE_TABLE,
            "fail_closed": True,
            "changes_made": False,
            "steps": [
                "Reserve fail-closed IPv4/IPv6 ingress routing table",
                "Add isolated, owned nftables drop rules, never flush UniFi rules",
                "Start a kernel WireGuard bridge on UDP 53001",
                "Start the dedicated Hiddify TUN systemd unit",
                "Install lower-metric TUN route only after verified readiness",
            ],
            "native_profile_created": False,
            "pbr_enabled": False,
            "host_default_route_modified": False,
        }

    def _unoccupied(self):
        for name in ("hidb1", "hidt1"):
            if self._exec("ip", "link", "show", "dev", name, required=False).returncode == 0:
                raise DataplaneError("Reserved Hiddify interface name is in use")
        for family in ("-4", "-6"):
            rules = self._exec("ip", family, "rule", "show").stdout
            if re.search(r"(?m)^\s*5401:", rules):
                raise DataplaneError("Reserved host policy rule priority is in use")
            routes = self._exec("ip", family, "route", "show", "table", "all").stdout
            if re.search(r"(?m)^.*\btable 2401\b", routes):
                raise DataplaneError("Reserved host route table is in use")
        if self._exec("nft", "list", "table", "inet", TABLE, required=False).returncode == 0:
            raise DataplaneError("Reserved nftables table is already present")

    def start(self, *, confirm: bool = False) -> dict:
        if confirm is not True:
            raise DataplaneError("Explicit experimental pilot confirmation required")
        if self.euid() != 0:
            raise DataplaneError("Root privileges are required")
        with _exclusive(self.root):
            if self.marker.exists():
                raise DataplaneError("Existing native runtime requires reconciliation")
            stage = self._validate_stage()
            self._unoccupied()
            if self._exec("systemctl", "is-active", "--quiet", SERVICE,
                          required=False).returncode == 0:
                raise DataplaneError("Native Hiddify engine is already active")
            # Create an ownership marker BEFORE any writes so partial starts
            # never become invisible to later inspect/cleanup.
            marker = {"schema": 1, "slot": 1, "owner": "iskyneon/hiddify-unifi",
                      "state": "starting",
                      "engine_sha256": stage["engine_sha256"],
                      "bridge_sha256": stage["bridge_sha256"]}
            atomic_write(self.marker, (json.dumps(marker, sort_keys=True) + "\n").encode())
            try:
                # The blackholes precede the ingress rules and the WG interface.
                for command in guard_commands():
                    self._exec(*command)
                self._exec("nft", "-f", "-", input=firewall())
                # Scoped allowances analogous to the working AWG bridge.
                # Never alter the host FORWARD policy or other UniFi rules.
                self._exec("iptables", "-I", "FORWARD", "1", "-i", "hidb1",
                           "-o", "hidt1", "-j", "ACCEPT")
                self._exec("iptables", "-I", "FORWARD", "1", "-i", "hidt1",
                           "-o", "hidb1", "-j", "ACCEPT")
                self._exec("ip", "link", "add", "hidb1", "type", "wireguard")
                self._exec("wg", "setconf", "hidb1", str(self._source("wg-bridge.conf")))
                self._exec("ip", "address", "replace", "10.254.244.5/30",
                           "dev", "hidb1")
                self._exec("ip", "link", "set", "hidb1", "mtu", "1280", "up")
                # Explicitly limit rp_filter change to our own bridge.
                self._exec("sysctl", "-qw", "net.ipv4.conf.hidb1.rp_filter=0")
                self._exec("systemctl", "reset-failed", SERVICE)
                self._exec("systemctl", "start", SERVICE)
                ready = False
                for _ in range(CORE_WAIT_SECONDS * 4):
                    active = self._exec("systemctl", "is-active", "--quiet",
                                        SERVICE, required=False).returncode == 0
                    tun = self._exec("ip", "link", "show", "dev", "hidt1",
                                     required=False).returncode == 0
                    if not active:
                        raise DataplaneError("Hiddify TUN engine exited during startup")
                    if tun:
                        ready = True
                        break
                    self.sleep(0.25)
                if not ready:
                    raise DataplaneError("Hiddify Core did not create its dedicated TUN")
                self._exec("ip", "-4", "route", "replace", "default", "dev",
                           "hidt1", "metric", "10", "table", str(ROUTE_TABLE))
                marker["state"] = "tun-ready"
                atomic_write(self.marker, (json.dumps(marker, sort_keys=True) + "\n").encode())
                return self.status()
            except Exception:
                # Never remove the blackhole on uncertain partial state.
                marker["state"] = "manual-review"
                atomic_write(self.marker, (json.dumps(marker, sort_keys=True) + "\n").encode())
                raise

    def status(self) -> dict:
        try:
            marker = _check_json(self.marker) if self.marker.exists() else None
        except DataplaneError:
            marker = {"state": "manual-review", "owner": None}
        service = self._exec("systemctl", "is-active", "--quiet",
                             SERVICE, required=False).returncode == 0
        tun = self._exec("ip", "link", "show", "dev", "hidt1",
                         required=False).returncode == 0
        bridge = self._exec("ip", "link", "show", "dev", "hidb1",
                            required=False).returncode == 0
        v4 = self._exec("ip", "-4", "route", "show", "table", str(ROUTE_TABLE),
                        required=False).stdout
        v6 = self._exec("ip", "-6", "route", "show", "table", str(ROUTE_TABLE),
                        required=False).stdout
        guarded = "blackhole default" in v4 and "unreachable default" in v6
        routed = bool(re.search(r"\bdefault dev hidt1\b", v4))
        owned = bool(marker and marker.get("owner") == "iskyneon/hiddify-unifi"
                     and marker.get("schema") == 1)
        return {
            "slot": SLOT, "owned": owned, "bridge_ready": bridge,
            "tun_ready": tun and service, "guarded": guarded,
            "traffic_ready": bool(owned and guarded and routed and bridge and tun and service),
            "state": "ready" if (owned and guarded and routed and bridge and tun and service)
                     else "manual-review" if marker else "not-started",
            "host_default_route_modified": False,
            "native_pbr_enabled": False,
        }


    def stop(self, api=None, udapi=None, *, confirm: bool = False) -> dict:
        """Remove ONLY owned routes/interfaces after confirming native PBR is OFF.

        An unresponsive UniFi Network API is not evidence that PBR is disabled.
        Keep the blackhole if any operation is ambiguous, including after
        forced termination of the local Core service.
        """
        if confirm is not True:
            raise DataplaneError("Explicit experimental pilot confirmation required")
        if self.euid() != 0:
            raise DataplaneError("Root privileges are required")
        if api is None or udapi is None:
            raise DataplaneError("Verified native VPN and PBR inventory is required")
        with _exclusive(self.root):
            marker = _check_json(self.marker)
            if (marker.get("schema") != 1
                    or marker.get("slot") != SLOT
                    or marker.get("owner") != "iskyneon/hiddify-unifi"):
                raise DataplaneError("Native dataplane ownership marker mismatch")
            from .binding import staged_identity, verify_native_binding
            from .unifi_pilot import _profile_filename, _route_marker
            networks, routes = api.networks(), api.routes()
            peers = udapi()
            if not isinstance(networks, list) or not isinstance(routes, list):
                raise DataplaneError("Cannot verify native UniFi configuration")
            identity = staged_identity(self.root, SLOT)
            bound = verify_native_binding(identity, peers)
            if bound["state"] not in ("unbound", "verified"):
                raise DataplaneError("Native cryptographic peer identity mismatch")
            # Refuse removal if ANY configuration still refers to this bridge
            # while enabled, or if an unknown route references an owned ID.
            owned = [n for n in networks
                     if n.get("wireguard_client_configuration_filename")
                     == _profile_filename(SLOT)]
            if any(n.get("enabled") is not False for n in owned):
                raise DataplaneError("Disable native UniFi VPN profile before teardown")
            profile_ids = {n.get("_id") for n in owned}
            for item in routes:
                if (item.get("description") == _route_marker(SLOT)
                        or item.get("network_id") in profile_ids):
                    if item.get("enabled") is not False:
                        raise DataplaneError("Disable owned UniFi PBR before teardown")
            if any(isinstance(p, dict) and p.get("enabled") is True
                   and any(peer.get("address") == "127.0.0.1"
                           and peer.get("port") == 53001
                           for peer in p.get("remotePeers", []) or [])
                   for p in peers):
                raise DataplaneError("Native UniFi peer is still active")
            # First block ALL native ingress, then stop the engine. If Core
            # vanishes, only the blackhole remains in the policy table.
            try:
                self._exec("ip", "-4", "route", "replace", "blackhole",
                           "default", "metric", "1", "table", str(ROUTE_TABLE))
                self._exec("ip", "-6", "route", "replace", "unreachable",
                           "default", "metric", "1", "table", str(ROUTE_TABLE))
                self._exec("systemctl", "stop", SERVICE)
                self._exec("ip", "link", "delete", "hidb1", required=False)
                # Own two precise iptables allowances, never flush the chain.
                for origin, target in (("hidb1", "hidt1"), ("hidt1", "hidb1")):
                    self._exec("iptables", "-D", "FORWARD", "-i", origin,
                               "-o", target, "-j", "ACCEPT")
                self._exec("nft", "delete", "table", "inet", TABLE)
                for family in ("-4", "-6"):
                    self._exec("ip", family, "rule", "del", "pref",
                               str(ROUTE_PRIORITY), "iif", "hidb1",
                               "lookup", str(ROUTE_TABLE))
                for family in ("-4", "-6"):
                    self._exec("ip", family, "route", "flush", "table",
                               str(ROUTE_TABLE))
                self.marker.unlink()
                return {"slot": SLOT, "state": "stopped",
                        "native_pbr_enabled": False,
                        "host_default_route_modified": False}
            except Exception:
                marker["state"] = "manual-review"
                atomic_write(self.marker,
                             (json.dumps(marker, sort_keys=True) + "\n").encode())
                raise DataplaneError(
                    "Native pilot could not be removed completely; manual review required"
                )
