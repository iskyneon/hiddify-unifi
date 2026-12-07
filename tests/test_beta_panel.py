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
        self.assertEqual(before["version"], "0.3.3")
        self.assertEqual(before["channel"], "Release")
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

    def test_automatic_connection_is_queued_without_running_manager_in_request(self):
        payload = {"name": "VPN", "alias": "demo", "endpoint_id": "", "enabled": True,
                   "selection_mode": "automatic", "candidate_ids": []}
        job = {"job_id": "b" * 32, "state": "queued", "cancellable": True}
        with patch("hiddify_unifi.web_panel.ConnectionManager") as manager, \
             patch("hiddify_unifi.web_panel.LocalUniFiAPI") as api, \
             patch("hiddify_unifi.web_panel.ConnectionJobs") as jobs:
            jobs.return_value.start.return_value = job
            accepted = self.provider.connection_action(OWNER, "/connections/create", {**payload, "request_id": "c" * 32})
            self.assertEqual(accepted, {"operation": job})
            jobs.return_value.start.assert_called_once_with(OWNER, "create", payload, request_id="c" * 32)
            manager.assert_not_called()
            api.assert_not_called()
            with self.assertRaises(PanelError):
                self.provider.connection_action(OWNER, "/connections/update", {**payload, "slot": 1})
            with self.assertRaises(PanelError):
                self.provider.connection_action(OWNER, "/connections/create", {**payload, "owner": OWNER})

    def test_automatic_connect_uses_saved_mode_and_exact_identity(self):
        payload = {"slot": 1, "connection_id": "a" * 32, "enabled": True}
        with patch("hiddify_unifi.web_panel.read_record", return_value={"connection_id": "a" * 32, "selection_mode": "automatic"}), \
             patch("hiddify_unifi.web_panel.ConnectionJobs") as jobs, \
             patch("hiddify_unifi.web_panel.ConnectionManager") as manager:
            jobs.return_value.start.return_value = {"job_id": "b" * 32}
            self.assertIn("operation", self.provider.connection_action(OWNER, "/connections/enable", payload))
            jobs.return_value.start.assert_called_once_with(OWNER, "enable", payload, request_id=None)
            manager.assert_not_called()
            with self.assertRaisesRegex(PanelError, "replaced"):
                self.provider.connection_action(OWNER, "/connections/enable", {**payload, "connection_id": "c" * 32})

    def test_stop_records_cancellation_before_changing_native_connection(self):
        order = []
        payload = {"slot": 1, "connection_id": "a" * 32, "enabled": False}
        with patch("hiddify_unifi.web_panel.ConnectionJobs") as jobs, \
             patch("hiddify_unifi.web_panel.ConnectionManager") as manager, \
             patch("hiddify_unifi.web_panel.LocalUniFiAPI"):
            jobs.return_value.cancel_for.side_effect = lambda *args: order.append(("cancel", args))
            manager.return_value.set_enabled.side_effect = lambda *args, **kwargs: order.append(("stop", args, kwargs))
            self.provider.connection_action(OWNER, "/connections/enable", payload)
        self.assertEqual(order, [("cancel", (1, "a" * 32)), ("stop", (1, False), {"expected_id": "a" * 32})])

    def test_operation_routes_and_live_state_do_not_start_or_repeat_work(self):
        job = {"job_id": "b" * 32, "state": "running", "phase": "selecting", "tested": 2, "total": 8}
        with patch("hiddify_unifi.web_panel.ConnectionJobs") as jobs, \
             patch("hiddify_unifi.web_panel.ConnectionManager") as manager, \
             patch("hiddify_unifi.web_panel.LocalUniFiAPI") as api, \
             patch("hiddify_unifi.web_panel.native_ui_status", return_value={}):
            jobs.return_value.status.return_value = job
            jobs.return_value.cancel.return_value = {**job, "state": "cancelling"}
            manager.return_value.list.return_value = []
            api.return_value.networks.return_value = []
            self.assertEqual(self.provider.state(OWNER)["connection_operation"], job)
            self.assertEqual(self.provider.connection_action(OWNER, "/connections/operation/status", {}), job)
            result = self.provider.connection_action(OWNER, "/connections/operation/cancel", {"job_id": "b" * 32})
            self.assertEqual(result["state"], "cancelling")
            jobs.return_value.start.assert_not_called()
            jobs.return_value.tick.assert_not_called()
            with self.assertRaises(PanelError):
                self.provider.connection_action(OWNER, "/connections/operation/cancel", {})
            with self.assertRaises(PanelError):
                self.provider.connection_action(OWNER, "/connections/operation/status", {"owner": OWNER})

    def test_diagnostics_jobs_are_dispatched_as_raw_public_jobs(self):
        with patch("hiddify_unifi.diagnostics.DiagnosticJobs") as jobs:
            jobs.return_value.start.return_value = {"job_id": "a" * 32, "state": "queued", "results": []}
            started = self.provider.beta_action(OWNER, "/diagnostics/start", {"alias": "demo", "candidate_ids": []})
            self.assertEqual(started["state"], "queued")
            jobs.return_value.start.assert_called_once_with("demo", [])
            jobs.return_value.status.return_value = None
            self.assertIsNone(self.provider.beta_action(OWNER, "/diagnostics/status", {}))
