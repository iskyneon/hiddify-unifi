import json
from pathlib import Path
import tempfile
import unittest

from hiddify_unifi.routing import (FALLBACK_METRIC, RouteGuard,
                                   RouteGuardError, route_plan)
from hiddify_unifi.namespace import NAMESPACE


class Runner:
    def __init__(self, exists=True, blocked=True):
        self.exists = exists
        self.blocked = blocked
        self.calls = []
        self.table = {4: [], 6: []}
        self.rules = {4: [], 6: []}
        self.conflict = False

    def __call__(self, *cmd):
        self.calls.append(cmd)
        if cmd == ("ip", "netns", "list"):
            return NAMESPACE + "\n" if self.exists else ""
        if cmd[:4] != ("ip", "netns", "exec", NAMESPACE):
            raise AssertionError(f"Unexpected host mutation: {cmd}")
        tail = cmd[4:]
        fam = 4 if "-4" in tail else 6
        if tail[-3:] == ("route", "show", "default"):
            return ("blackhole default\n" if fam == 4 else
                    "unreachable default\n") if self.blocked else "default via 10.0.0.1\n"
        if "route" in tail and "show" in tail and "table" in tail:
            return "\n".join(x.replace("default", "default table 2401", 1) for x in self.table[fam])
        if "rule" in tail and "show" in tail:
            native = ["0:\tfrom all lookup local", "32766:\tfrom all lookup main"]
            if self.conflict and fam == 4:
                native.append("5401:\tfrom all iif other lookup 2401")
            return "\n".join(native + self.rules[fam])
        if "route" in tail and "replace" in tail and "table" in tail:
            typ = "blackhole" if fam == 4 else "unreachable"
            if typ in tail:
                self.table[fam] = [f"{typ} default metric 8192"]
            return ""
        if "rule" in tail and "add" in tail:
            spec = f"{tail[tail.index('pref')+1]}:\tfrom all iif {tail[tail.index('iif')+1]} lookup {tail[-1]}"
            self.rules[fam].append(spec)
            return ""
        raise AssertionError(f"Unexpected operation: {cmd}")


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        home.joinpath("namespace.json").write_text(json.dumps({
            "owner": "hiddify-unifi", "namespace": NAMESPACE,
        }))
        self.runner = Runner()
        self.guard = RouteGuard(home, runner=self.runner, euid=lambda: 0)

    def test_plan_never_changes_host_routing(self):
        for slot in range(1, 5):
            plan = route_plan(slot)
            self.assertEqual(len(plan), 4)
            self.assertTrue(all(c[:4] == ["ip", "netns", "exec", NAMESPACE] for c in plan))
            self.assertTrue(any("blackhole" in x for x in plan[0]))
            self.assertTrue(any("unreachable" in x for x in plan[1]))
            self.assertIn("iif", plan[2])
        self.assertEqual(self.runner.calls, [])

    def test_arm_requires_confirmation_and_blocks_both_families(self):
        with self.assertRaises(RouteGuardError):
            self.guard.arm(1)
        result = self.guard.arm(1, confirm=True)
        self.assertEqual(result["state"], "armed")
        self.assertTrue(result["ipv4_fallback"])
        self.assertTrue(result["ipv6_fallback"])
        self.assertEqual(self.guard.status(1)["state"], "armed")
        self.assertEqual(self.guard.arm(1, confirm=True)["state"], "armed")
        self.assertEqual(len(self.runner.rules[4]), 1)
        self.assertEqual(len(self.runner.rules[6]), 1)

    def test_refuse_foreign_rule_or_existing_egress(self):
        self.runner.conflict = True
        with self.assertRaises(RouteGuardError):
            self.guard.arm(1, confirm=True)
        self.runner.conflict = False
        self.runner.blocked = False
        with self.assertRaises(RouteGuardError):
            self.guard.arm(1, confirm=True)

    def test_refuse_unowned_namespace(self):
        Path(self.temp.name, "namespace.json").unlink()
        with self.assertRaises(RouteGuardError):
            self.guard.arm(1, confirm=True)

    def test_not_arm_without_root(self):
        guard = RouteGuard(self.temp.name, runner=self.runner, euid=lambda: 1000)
        with self.assertRaises(RouteGuardError):
            guard.arm(1, confirm=True)


if __name__ == "__main__":
    unittest.main()
