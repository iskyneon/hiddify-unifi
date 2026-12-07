"""Beta panel contracts and dependency-safe subscription mutations."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from hiddify_unifi.client_runtime import TestClient, ClientError
from hiddify_unifi.subscriptions import SubscriptionStore, record_revision
from hiddify_unifi.web_panel import StateProvider, PanelError

OWNER = {"id": "administrator", "role": "owner"}


class BetaPanelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.provider = StateProvider(self.root)
        self.store = SubscriptionStore(self.root, fetcher=lambda _: b"private-config",
                                       parser=lambda _: [{"id": "a" * 16, "name": "West", "protocol": "vless"}])
        self.subscription = self.store.add("demo", "https://sub.example.org/private-token", "Home")

    def test_settings_get_update_and_events_do_not_expose_subscription(self):
        before = self.provider.beta_action(OWNER, "/settings/get", {})
        self.assertEqual(before["version"], "0.3.1b")
        self.assertEqual(before["channel"], "Beta")
        changed = {**before["settings"], "failure_threshold": 4}
        after = self.provider.beta_action(OWNER, "/settings/update", {"settings": changed, "revision": before["revision"]})
        self.assertEqual(after["settings"]["failure_threshold"], 4)
        events = self.provider.beta_action(OWNER, "/events/list", {"limit": 10})
        self.assertEqual(events["events"][0]["kind"], "settings")
        self.assertNotIn("private-token", json.dumps([before, after, events]))
        with self.assertRaises(PanelError):
            self.provider.beta_action(OWNER, "/settings/get", {"raw_config": True})

    def test_revisioned_subscription_edit_and_guarded_delete(self):
        edited = self.provider.client_action(OWNER, "/subscription/update", {
            "alias": "demo", "name": "New name", "url": "", "revision": record_revision(self.subscription)})
        self.assertEqual(edited["name"], "New name")
        self.assertNotIn("url", edited)
        with patch("hiddify_unifi.connections.records", return_value=[{"alias": "demo", "name": "Office VPN"}]), \
             self.assertRaisesRegex(ClientError, "Office VPN"):
            self.provider.client_action(OWNER, "/subscription/delete", {"alias": "demo", "revision": edited["revision"]})
        self.assertEqual(self.store.show("demo")["name"], "New name")
        with self.assertRaises(ClientError):
            self.provider.client_action(OWNER, "/subscription/delete", {"alias": "demo", "revision": None})
        deleted = self.provider.client_action(OWNER, "/subscription/delete", {"alias": "demo", "revision": edited["revision"]})
        self.assertTrue(deleted["deleted"])
        self.assertEqual(self.store.list(), [])

    def test_stop_of_legacy_test_allows_unused_subscription_deletion(self):
        client = TestClient(self.root)
        client.runtime.mkdir()
        client.marker.write_text(json.dumps({"schema": 1, "alias": "demo"}))
        with patch("hiddify_unifi.client_runtime._service_active", return_value=True), self.assertRaisesRegex(ClientError, "Stop"):
            client.delete_subscription("demo", record_revision(self.subscription))
        with patch("hiddify_unifi.client_runtime._service_active", return_value=False):
            self.assertTrue(client.delete_subscription("demo", record_revision(self.subscription))["deleted"])

    def test_automatic_connection_fields_reach_manager_without_bypassing_identity(self):
        payload = {"name": "VPN", "alias": "demo", "endpoint_id": "", "enabled": True,
                   "selection_mode": "automatic", "candidate_ids": []}
        with patch("hiddify_unifi.web_panel.ConnectionManager") as manager, patch("hiddify_unifi.web_panel.LocalUniFiAPI"):
            manager.return_value.create.return_value = {"slot": 1}
            self.assertEqual(self.provider.connection_action(OWNER, "/connections/create", payload), {"slot": 1})
            manager.return_value.create.assert_called_once_with("VPN", "demo", "", True, selection_mode="automatic", candidate_ids=[])
            with self.assertRaises(PanelError):
                self.provider.connection_action(OWNER, "/connections/update", {**payload, "slot": 1})

    def test_diagnostics_jobs_are_dispatched_as_raw_public_jobs(self):
        with patch("hiddify_unifi.diagnostics.DiagnosticJobs") as jobs:
            jobs.return_value.start.return_value = {"job_id": "a" * 32, "state": "queued", "results": []}
            started = self.provider.beta_action(OWNER, "/diagnostics/start", {"alias": "demo", "candidate_ids": []})
            self.assertEqual(started["state"], "queued")
            jobs.return_value.start.assert_called_once_with("demo", [])
            jobs.return_value.status.return_value = None
            self.assertIsNone(self.provider.beta_action(OWNER, "/diagnostics/status", {}))
