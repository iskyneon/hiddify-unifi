"""Read-only local UniFi companion panel tests. No gateway is modified."""
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from hiddify_unifi.web_panel import (
    StateProvider, UnixServer, make_handler, _same_origin, PanelError,
)
from hiddify_unifi.unifi_api import UniFiAPIError


class FakeProvider:
    def __init__(self):
        self.calls = []
    def state(self, owner):
        self.calls.append(("state", owner))
        return {"mode": "read-only", "version": "0.1.0", "changes_made": False,
                "subscriptions": [{"alias": "test", "count": 7}],
                "slots": [], "activation_supported": False}
    def plan(self, owner, body):
        if set(body) != {"slot", "name", "target_type", "target_value"}:
            raise PanelError("Invalid request fields")
        self.calls.append(("plan", owner, body))
        return {"slot": body["slot"], "state": "planned-only",
                "changes_made": False, "kill_switch": True}

    def client_action(self, owner, path, body):
        self.calls.append(("client_action", owner, path))
        if path == "/client/start":
            return {"state": "connected", "proxy_port": 53180, "pbr_enabled": False}
        if path == "/client/stop":
            return {"state": "stopped", "pbr_enabled": False}
        if path == "/client/test":
            return {"ok": True, "status": "passed", "via_proxy": True}
        if path == "/subscription/add":
            return {"alias": body.get("alias"), "count": 6}
        return {"endpoints": []}


    def native_action(self, owner, path, body):
        self.calls.append(("native_action", owner, path))
        if path == "/native/stage":
            return {"slot": 1, "state": "staged-only",
                    "native_profile_created": False, "pbr_enabled": False}
        if path == "/native/provision-disabled":
            return {"slot": 1, "state": "ready-disabled",
                    "routing_enabled": False, "pbr_kill_switch": True}
        if path == "/native/rollback-disabled":
            return {"slot": 1, "state": "rolled-back"}
        return {"slot": 1, "changes_made": False}


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=4)
        self.path_to_socket = path
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path_to_socket)


class PanelAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "panel.sock")
        self.provider = FakeProvider()
        self.server = UnixServer(self.path, make_handler(self.provider))
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.addCleanup(self.stop_server)
        self.admin = {"X-UserId": "admin-123", "X-UserRole": "owner"}
        self.csrf = {"Origin": "https://unifi.example.org",
                     "Host": "unifi.example.org"}
    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=3)
    def request(self, method, path, headers=None, value=None):
        client = UnixHTTP(self.path)
        try:
            request_headers = {"Host": "unifi.example.org"}
            request_headers.update(headers or {})
            body = json.dumps(value) if value is not None else None
            if body is not None:
                request_headers["Content-Type"] = "application/json"
            client.request(method, path, body=body, headers=request_headers)
            response = client.getresponse()
            raw = response.read()
            self.last_csrf = response.getheader("X-CSRF-Token") or ""
            return response.status, json.loads(raw)
        finally:
            client.close()

    def test_anonymous_or_non_admin_cannot_read(self):
        status, _ = self.request("GET", "/state")
        self.assertEqual(status, 403)
        status, _ = self.request("GET", "/state",
                                 {"X-UserId": "viewer", "X-UserRole": "viewer"})
        self.assertEqual(status, 403)
        self.assertEqual(self.provider.calls, [])

    def test_admin_get_can_only_read_state(self):
        status, body = self.request("GET", "/state", self.admin)
        self.assertEqual(status, 200)
        self.assertEqual(body["mode"], "read-only")
        self.assertFalse(body["changes_made"])
        self.assertEqual(self.provider.calls[0][1]["role"], "owner")
        status, _ = self.request("GET", "/settings", self.admin)
        self.assertEqual(status, 404)
        self.assertEqual(len(self.provider.calls), 1)

    def test_unifi_nginx_csrf_contract_for_plan(self):
        payload = {"slot": 1, "name": "Preview", "target_type": "NETWORK",
                   "target_value": "a" * 24}
        status, _ = self.request("POST", "/plan", self.admin)
        self.assertEqual(status, 403)
        csrf = {"X-Expected-Csrf-Token": "the-unifi-session-token",
                "X-Provided-Csrf-Token": "the-unifi-session-token"}
        status, _ = self.request("POST", "/plan",
                                  {**self.admin, **self.csrf,
                                   "X-Expected-Csrf-Token": "the-unifi-session-token",
                                   "X-Provided-Csrf-Token": "forged"})
        self.assertEqual(status, 403)
        status, response = self.request("POST", "/plan",
                                         {**self.admin, **csrf}, payload)
        self.assertEqual(status, 200)
        self.assertEqual(response["state"], "planned-only")
        self.assertEqual(len([v for v in self.provider.calls if v[0] == "plan"]), 1)

    def test_unifi_nginx_session_token_is_not_replaced(self):
        status, body = self.request("GET", "/state", self.admin)
        self.assertEqual(status, 200)
        self.assertFalse(self.last_csrf)
        self.assertEqual(body["mode"], "read-only")

    def test_no_mutating_endpoints_even_for_admin(self):
        for method in ("PUT", "DELETE", "PATCH"):
            with self.subTest(method=method):
                status, _ = self.request(method, "/apply-disabled",
                                         {**self.admin, **self.csrf})
                self.assertEqual(status, 405)
        status, _ = self.request("POST", "/apply-disabled",
                                  {**self.admin, **self.csrf}, {"enabled": False})
        self.assertEqual(status, 404)
        self.assertEqual(self.provider.calls, [])

    def test_invalid_request_and_never_echo_secrets(self):
        self.request("GET", "/state", self.admin)
        token = self.last_csrf
        status, body = self.request("POST", "/plan",
                                    {**self.admin, **self.csrf, "X-Expected-Csrf-Token": "test-token", "X-Provided-Csrf-Token": "test-token"},
                                    {"subscription": "https://private-url/token"})
        self.assertEqual(status, 400)
        # The handler returns a sanitized error, never the malformed request.
        self.assertNotIn("private-url", json.dumps(body))

    def test_authenticated_real_client_actions_over_unix_socket(self):
        status, _ = self.request("GET", "/state", self.admin)
        self.assertEqual(status, 200)
        token = self.last_csrf
        headers = {**self.admin, **self.csrf, "X-Expected-Csrf-Token": "test-token", "X-Provided-Csrf-Token": "test-token"}
        start = {"alias": "test", "endpoint_id": "a" * 16}
        status, body = self.request("POST", "/client/start", headers, start)
        self.assertEqual(status, 200)
        self.assertEqual(body["state"], "connected")
        self.assertFalse(body["pbr_enabled"])
        status, body = self.request("POST", "/client/test", headers, {})
        self.assertEqual(status, 200)
        self.assertTrue(body["via_proxy"])
        status, body = self.request("POST", "/client/stop", headers, {})
        self.assertEqual(status, 200)
        self.assertEqual(body["state"], "stopped")
        self.assertEqual(
            [x[2] for x in self.provider.calls if x[0] == "client_action"],
            ["/client/start", "/client/test", "/client/stop"])

    def test_subscription_body_and_client_control_are_admin_and_csrf_protected(self):
        sensitive = "https://sub.example.org/long-private-token"
        body = {"alias": "demo", "url": sensitive}
        status, response = self.request("POST", "/subscription/add",
                                        {**self.admin, **self.csrf})
        self.assertEqual(status, 403)
        status, response = self.request("POST", "/subscription/add",
                                        {"X-UserId": "viewer", "X-UserRole": "viewer",
                                         **self.csrf, "X-CSRF-Token": "a" * 64})
        self.assertEqual(status, 403)
        self.request("GET", "/state", self.admin)
        valid = {**self.admin, **self.csrf, "X-Expected-Csrf-Token": "test-token", "X-Provided-Csrf-Token": "test-token"}
        status, response = self.request("POST", "/subscription/add", valid, body)
        self.assertEqual(status, 200)
        self.assertEqual(response["alias"], "demo")
        self.assertNotIn(sensitive, json.dumps(response))
        status, response = self.request("POST", "/client/start",
                                        {**self.admin, **self.csrf,
                                         "X-CSRF-Token": "b" * 64},
                                        )
        self.assertEqual(status, 403)

    def test_native_pilot_requires_real_same_origin_and_csrf(self):
        action = "/native/provision-disabled"
        payload = {"slot": 1, "name": "Hiddify Pilot", "target_type": "NETWORK",
                   "target_value": "a" * 24, "confirmed": True}
        headers = {**self.admin,
                   "X-Expected-Csrf-Token": "token",
                   "X-Provided-Csrf-Token": "token"}
        status, _ = self.request("POST", action, headers, payload)
        self.assertEqual(status, 403)
        forged = {**headers, **self.csrf, "X-Provided-Csrf-Token": "forged"}
        status, _ = self.request("POST", action, forged, payload)
        self.assertEqual(status, 403)
        valid = {**headers, **self.csrf}
        status, response = self.request("POST", action, valid, payload)
        self.assertEqual(status, 200)
        self.assertEqual(response["state"], "ready-disabled")
        self.assertFalse(response["routing_enabled"])
        self.assertEqual([x[0] for x in self.provider.calls],
                         ["native_action"])

    def test_native_stage_and_rollback_are_scoped_to_admin(self):
        valid = {**self.admin, **self.csrf,
                 "X-Expected-Csrf-Token": "token",
                 "X-Provided-Csrf-Token": "token"}
        status, response = self.request("POST", "/native/stage", valid,
                                        {"alias": "test", "endpoint_id": "a" * 16})
        self.assertEqual(status, 200)
        self.assertEqual(response["state"], "staged-only")
        self.assertFalse(response["pbr_enabled"])
        status, response = self.request("POST", "/native/rollback-disabled", valid,
                                        {"slot": 1, "confirmed": True})
        self.assertEqual(status, 200)
        self.assertEqual(response["state"], "rolled-back")
        status, _ = self.request("POST", "/native/stage",
                                 {"X-UserId": "viewer", "X-UserRole": "viewer",
                                  **self.csrf}, {"alias": "test", "endpoint_id": "a" * 16})
        self.assertEqual(status, 403)

    def test_static_ui_never_uses_innerhtml_to_render_untrusted_names(self):
        base = Path(__file__).resolve().parents[1] / "web"
        html = (base / "index.html").read_text()
        script = (base / "app.js").read_text()
        css = (base / "styles.css").read_text()
        self.assertIn("Hiddify Client", html)
        self.assertIn("UniFi Integration", html)
        self.assertIn("textContent", script)
        self.assertNotIn(".innerHTML", script)
        self.assertNotIn("eval(", script)
        self.assertNotIn("document.cookie", script)
        self.assertIn("data-tab", html)
        self.assertIn("@media", css)


class StateProviderTests(unittest.TestCase):
    def test_no_secret_and_no_network_mutations_from_status(self):
        with tempfile.TemporaryDirectory() as temp:
            fake = type("FakeAPI", (), {"networks": lambda self: [
                {"_id": "a" * 24, "name": "Office", "purpose": "corporate",
                 "privateKey": "SECRET_SHOULD_NOT_APPEAR"},
                {"_id": "b" * 24, "name": "Existing AWG", "purpose": "vpn-client"},
            ]})()
            class FakeNamespace:
                def __init__(self, root): pass
                def status(self): return {"exists": False, "owned": False,
                                          "isolation": "unverified"}
            with patch("hiddify_unifi.web_panel.LocalUniFiAPI", lambda owner: fake), \
                 patch("hiddify_unifi.web_panel.Namespace", FakeNamespace), \
                 patch("hiddify_unifi.web_panel.query_native_clients",
                       lambda: {"native_clients": 2, "awg_range_occupied": [52001],
                                "hiddify_range_occupied": [], "free_client_profiles": 2}):
                state = StateProvider(temp).state({"id": "owner", "role": "owner"})
            self.assertTrue(state["network_api_available"])
            self.assertEqual(state["targets"], [{"id": "a" * 24, "name": "Office"}])
            self.assertEqual(len(state["slots"]), 4)
            self.assertEqual(state["mode"], "client-test")
            self.assertFalse(state["activation_supported"])
            self.assertNotIn("SECRET_SHOULD_NOT_APPEAR", json.dumps(state))

    def test_preview_rejects_all_clients_or_other_fields(self):
        class FakeAPI:
            pass
        provider = StateProvider("/unused")
        for payload in [
            {"slot": 1, "name": "VPN", "target_type": "ALL_CLIENTS",
             "target_value": "a" * 24},
            {"slot": True, "name": "VPN", "target_type": "NETWORK",
             "target_value": "a" * 24},
            {"slot": 1, "name": "VPN", "target_type": "NETWORK",
             "target_value": "a" * 24, "enabled": True},
        ]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                provider.plan({"id": "admin", "role": "owner"}, payload)


if __name__ == "__main__":
    unittest.main()
