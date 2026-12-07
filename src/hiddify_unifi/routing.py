"""Fail-closed *ingress-only* routes inside the owned network namespace.

This stage reserves policy tables, but NEVER activates a TUN or adds a host
egress path. Tables start with blackhole IPv4 / unreachable IPv6 defaults.
A later service may add a lower-metric TUN route only after verifying engine
liveness. If that TUN disappears, fallback routes must remain in place.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Callable

from .engine import slot_spec
from .namespace import NAMESPACE, Namespace, NamespaceError, execute

FALLBACK_METRIC = 8192


class RouteGuardError(ValueError):
    """Sanitized route state error."""


def route_plan(slot: int) -> list[list[str]]:
    spec = slot_spec(slot)
    ns = ["ip", "netns", "exec", NAMESPACE, "ip"]
    return [
        ns + ["-4", "route", "replace", "blackhole", "default",
              "metric", str(FALLBACK_METRIC), "table", str(spec["route_table"])],
        ns + ["-6", "route", "replace", "unreachable", "default",
              "metric", str(FALLBACK_METRIC), "table", str(spec["route_table"])],
        ns + ["-4", "rule", "add", "pref", str(spec["rule_priority"]),
              "iif", spec["bridge"], "lookup", str(spec["route_table"])],
        ns + ["-6", "rule", "add", "pref", str(spec["rule_priority"]),
              "iif", spec["bridge"], "lookup", str(spec["route_table"])],
    ]


def _matching_rule(line: str, slot: int) -> bool:
    spec = slot_spec(slot)
    return (line.lstrip().startswith(str(spec["rule_priority"]) + ":")
            and ("iif " + spec["bridge"]) in line
            and re.search(r"\blookup\s+" + str(spec["route_table"]) + r"\b", line) is not None)


def _fallback_present(line: str, family: int) -> bool:
    kind = "blackhole" if family == 4 else "unreachable"
    return (line.lstrip().startswith(kind + " default")
            and re.search(r"\bmetric\s+" + str(FALLBACK_METRIC) + r"\b", line) is not None)


class RouteGuard:
    def __init__(self, home: str | Path, runner: Callable[..., str] | None = None,
                 euid: Callable[[], int] | None = None):
        self.home = Path(home)
        self.run = runner or execute
        self.euid = euid or os.geteuid

    def _namespace(self) -> Namespace:
        return Namespace(self.home, runner=self.run, euid=self.euid)

    def plan(self, slot: int) -> list[list[str]]:
        return route_plan(slot)

    def _lines(self, slot: int, family: int, part: str) -> list[str]:
        spec = slot_spec(slot)
        # Query ALL tables and filter our numeric table. On Linux, requesting
        # an unused table directly can fail with "FIB table does not exist".
        # Table-all inspection does not treat an unused reserved table as an
        # operational failure.
        command = (["ip", "netns", "exec", NAMESPACE, "ip",
                    f"-{family}", "rule", "show"] if part == "rule" else
                   ["ip", "netns", "exec", NAMESPACE, "ip",
                    f"-{family}", "route", "show", "table", "all"])
        try:
            lines = [x.strip() for x in self.run(*command).splitlines() if x.strip()]
        except NamespaceError as exc:
            raise RouteGuardError("Could not inspect namespace routing") from exc
        if part == "route":
            marker = "table " + str(spec["route_table"])
            lines = [line for line in lines if marker in line.split("metric")[0]]
        return lines

    def status(self, slot: int) -> dict:
        spec = slot_spec(slot)
        owner = self._namespace()
        try:
            state = owner.status()
        except NamespaceError:
            return {"slot": slot, "state": "unavailable", "owned": False}
        if not state["exists"] or not state["owned"]:
            return {"slot": slot, "state": "unowned" if state["exists"] else "missing",
                    "owned": state["owned"]}
        families = []
        for family in (4, 6):
            rules = [x for x in self._lines(slot, family, "rule")
                     if x.startswith(str(spec["rule_priority"]) + ":")]
            routes = self._lines(slot, family, "route")
            own_rule = len(rules) == 1 and _matching_rule(rules[0], slot)
            own_fallback = any(_fallback_present(x, family) for x in routes)
            # Unexpected defaults in the reserved table are a conflict; a future
            # active TUN route is deliberately not treated as "armed" here.
            unexpected_defaults = any("default" in x and not _fallback_present(x, family)
                                      for x in routes)
            families.append((own_rule, own_fallback, bool(rules), unexpected_defaults))
        if all(r and f for r, f, _, x in families if not x) and not any(x for _,_,_,x in families):
            state_name = "armed"
        elif any(has_rule or bad for _, _, has_rule, bad in families):
            state_name = "partial-or-conflict"
        else:
            state_name = "not-armed"
        return {"slot": slot, "state": state_name, "owned": True,
                "bridge": spec["bridge"], "table": spec["route_table"],
                "priority": spec["rule_priority"],
                "ipv4_fallback": families[0][1], "ipv6_fallback": families[1][1]}

    def arm(self, slot: int, confirm: bool = False) -> dict:
        spec = slot_spec(slot)
        if not confirm:
            raise RouteGuardError("Explicit --confirm-experimental is required")
        if self.euid() != 0:
            raise RouteGuardError("Root privileges are required")
        namespace = self._namespace()
        if not namespace._exists() or not namespace._owned():
            raise RouteGuardError("Refusing to modify an unowned or missing namespace")
        # Must still be an offline blackholed namespace; adding WAN egress is
        # deliberately out of scope until the data path is tested.
        if namespace._check_routes() != "blocked":
            raise RouteGuardError("Namespace main default is not safely blocked")
        plan = route_plan(slot)
        for family in (4, 6):
            rules = self._lines(slot, family, "rule")
            at_priority = [line for line in rules
                           if line.startswith(str(spec["rule_priority"]) + ":")]
            if at_priority and not (len(at_priority) == 1 and
                                    _matching_rule(at_priority[0], slot)):
                raise RouteGuardError("Routing priority already belongs to another rule")
            routes = self._lines(slot, family, "route")
            if any("default" in line and not _fallback_present(line, family)
                   for line in routes):
                raise RouteGuardError("Reserved route table already has an unexpected default")
        # Install both fail-closed defaults BEFORE any ingress rule; if a later
        # operation fails, existing tables stay blackholed (never direct WAN).
        try:
            self.run(*plan[0])
            self.run(*plan[1])
            for i, family in ((2, 4), (3, 6)):
                if not any(_matching_rule(line, slot)
                           for line in self._lines(slot, family, "rule")):
                    self.run(*plan[i])
        except NamespaceError as exc:
            raise RouteGuardError("Failed to arm namespace route guard; inspect partial state") from exc
        result = self.status(slot)
        if result["state"] != "armed":
            raise RouteGuardError("Route guard verification failed; no TUN was activated")
        return result
