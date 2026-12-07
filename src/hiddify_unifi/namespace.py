"""Opt-in, fail-closed namespace prototype. Never touches the host's default route.

This is a test scaffold, NOT an operational VPN data path. There is deliberately
no veth, WAN connection, UI patch, PBR rule or automatic Hiddify Core launch.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from .subscriptions import atomic_write

NAMESPACE = "hidunifi"
OWNER = "hiddify-unifi"


class NamespaceError(ValueError):
    pass


def execute(*argv: str) -> str:
    try:
        process = subprocess.run(argv, capture_output=True, text=True, timeout=12, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NamespaceError("iproute2 operation unavailable") from exc
    if process.returncode:
        # Do not echo arbitrary stderr into an administrative UI.
        raise NamespaceError("Namespace operation failed; check iproute2 and system logs")
    return process.stdout


class Namespace:
    def __init__(self, home: str | Path, runner=None, euid=None):
        self.home = Path(home)
        self.marker = self.home / "namespace.json"
        self.run = runner or execute
        self.euid = euid if euid is not None else os.geteuid

    def _exists(self) -> bool:
        return NAMESPACE in {line.split()[0] for line in
                             self.run("ip", "netns", "list").splitlines() if line.strip()}

    def _owned(self) -> bool:
        if not self.marker.exists():
            return False
        try:
            value = json.loads(self.marker.read_text(encoding="utf-8"))
            return value == {"owner": OWNER, "namespace": NAMESPACE}
        except (OSError, ValueError):
            return False

    def plan(self) -> list[list[str]]:
        return [
            ["ip", "netns", "add", NAMESPACE],
            ["ip", "netns", "exec", NAMESPACE, "ip", "link", "set", "lo", "up"],
            ["ip", "netns", "exec", NAMESPACE, "ip", "-4", "route", "replace",
             "blackhole", "default"],
            ["ip", "netns", "exec", NAMESPACE, "ip", "-6", "route", "replace",
             "unreachable", "default"],
        ]

    def status(self) -> dict:
        exists = self._exists()
        return {
            "name": NAMESPACE,
            "exists": exists,
            "owned": self._owned(),
            "isolation": "unverified" if not exists else self._check_routes(),
            "host_routes_changed": False,
        }

    def _check_routes(self) -> str:
        try:
            ipv4 = self.run("ip", "netns", "exec", NAMESPACE, "ip", "-4",
                            "route", "show", "default")
            ipv6 = self.run("ip", "netns", "exec", NAMESPACE, "ip", "-6",
                            "route", "show", "default")
        except NamespaceError:
            return "unverified"
        if "blackhole default" in ipv4 and "unreachable default" in ipv6:
            return "blocked"
        return "unsafe"

    def prepare(self, confirm: bool = False) -> dict:
        if not confirm:
            raise NamespaceError("Explicit --confirm-experimental is required")
        if self.euid() != 0:
            raise NamespaceError("Root privileges are required")
        if self._exists():
            raise NamespaceError("Namespace already exists; refusing to alter it")
        if self.marker.exists() and not self._owned():
            raise NamespaceError("Namespace ownership marker is invalid")
        created = False
        try:
            for index, command in enumerate(self.plan()):
                self.run(*command)
                if index == 0:
                    created = True
            if self._check_routes() != "blocked":
                raise NamespaceError("Fail-closed namespace routes could not be verified")
            atomic_write(self.marker, (json.dumps({
                "owner": OWNER, "namespace": NAMESPACE,
            }) + "\n").encode())
            return self.status()
        except Exception:
            if created:
                try:
                    self.run("ip", "netns", "del", NAMESPACE)
                except NamespaceError:
                    pass
            raise

    def remove(self, confirm: bool = False) -> dict:
        if not confirm:
            raise NamespaceError("Explicit --confirm-experimental is required")
        if self.euid() != 0:
            raise NamespaceError("Root privileges are required")
        if not self._owned():
            raise NamespaceError("No matching ownership marker; nothing will be removed")
        if self._exists():
            pids = self.run("ip", "netns", "pids", NAMESPACE)
            if pids.strip():
                raise NamespaceError("Namespace still has running processes")
            self.run("ip", "netns", "del", NAMESPACE)
        self.marker.unlink(missing_ok=True)
        return {"removed": NAMESPACE, "host_routes_changed": False}
