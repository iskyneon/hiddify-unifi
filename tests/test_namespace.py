import json
from pathlib import Path
import tempfile
import unittest

from hiddify_unifi.namespace import Namespace, NamespaceError, NAMESPACE


class Runner:
    def __init__(self):
        self.exists = False
        self.calls = []
        self.pids = ""

    def __call__(self, *argv):
        self.calls.append(argv)
        if argv == ("ip", "netns", "list"):
            return NAMESPACE + "\n" if self.exists else ""
        if argv == ("ip", "netns", "add", NAMESPACE):
            self.exists = True
        if argv == ("ip", "netns", "del", NAMESPACE):
            self.exists = False
        if argv == ("ip", "netns", "pids", NAMESPACE):
            return self.pids
        if argv[-3:] == ("route", "show", "default"):
            if "-4" in argv:
                return "blackhole default\n"
            return "unreachable default\n"
        return ""


class NamespaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run = Runner()
        self.ns = Namespace(self.tmp.name, runner=self.run, euid=lambda: 0)

    def test_plan_and_status_are_read_only(self):
        plan = self.ns.plan()
        self.assertEqual(len(plan), 4)
        self.assertFalse(self.ns.status()["exists"])
        self.assertTrue(all(call[2] == "list" for call in self.run.calls))

    def test_prepare_and_remove_own_namespace_only(self):
        with self.assertRaises(NamespaceError):
            self.ns.prepare()
        result = self.ns.prepare(confirm=True)
        self.assertEqual(result["isolation"], "blocked")
        self.assertTrue(result["owned"])
        with self.assertRaises(NamespaceError):
            self.ns.prepare(confirm=True)
        self.run.pids = "1234\n"
        with self.assertRaises(NamespaceError):
            self.ns.remove(confirm=True)
        self.run.pids = ""
        self.assertEqual(self.ns.remove(confirm=True)["removed"], NAMESPACE)
        self.assertFalse(self.run.exists)

    def test_refuse_unowned_namespace(self):
        self.run.exists = True
        with self.assertRaises(NamespaceError):
            self.ns.prepare(confirm=True)
        with self.assertRaises(NamespaceError):
            self.ns.remove(confirm=True)
        self.assertTrue(self.run.exists)

    def test_refuse_invalid_marker(self):
        Path(self.tmp.name, "namespace.json").write_text(json.dumps({"owner": "other"}))
        with self.assertRaises(NamespaceError):
            self.ns.prepare(confirm=True)


if __name__ == "__main__":
    unittest.main()
