"""Authenticated native UniFi panel API tests. No gateway is modified."""
import base64
import copy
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
from hiddify_unifi.binding import BindingError
from hiddify_unifi.engine import EngineConfigError
from hiddify_unifi.subscriptions import SubscriptionStore, endpoints_from_config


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

    def connection_action(self, owner, path, body):
        self.calls.append(("connection_action", owner, path, body))
        return {"slot": body.get("slot", 1), "state": "connecting"}

    def beta_action(self, owner, path, body):
        self.calls.append(("beta_action", owner, path, body))
        return {"ok": True}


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
            try:
                client.request(method, path, body=body, headers=request_headers)
            except BrokenPipeError:
                # HTTPConnection sends headers and body separately. An early
                # authorization rejection can close the socket before the body
                # write. Its real HTTP response is still required below; a
                # missing/malformed response must continue to fail this test.
                pass
            response = client.getresponse()
            raw = response.read()
            self.last_csrf = response.getheader("X-CSRF-Token") or ""
            self.last_location = response.getheader("Location")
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

    def test_beta_reads_and_mutations_require_same_origin_admin_and_csrf(self):
        token = {"X-Expected-Csrf-Token": "session-token", "X-Provided-Csrf-Token": "session-token"}
        for path, body in (("/settings/get", {}), ("/settings/update", {"revision": "old", "settings": {}}),
                           ("/events/list", {}), ("/history", {"hours": 24}),
                           ("/diagnostics/start", {"alias": "demo"}), ("/diagnostics/cancel", {"job_id": "id"}),
                           ("/connections/operation/status", {}), ("/connections/operation/cancel", {"job_id": "id"}),
                           ("/subscription/update", {"alias": "demo"}), ("/subscription/delete", {"alias": "demo"})):
            with self.subTest(path=path):
                before = len(self.provider.calls)
                self.assertEqual(self.request("POST", path, {**self.admin, **token}, body)[0], 403)
                self.assertEqual(self.request("POST", path, {**self.admin, **self.csrf}, body)[0], 403)
                self.assertEqual(len(self.provider.calls), before)
                self.assertEqual(self.request("POST", path, {**self.admin, **self.csrf, **token}, body)[0], 200)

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

    def test_managed_connection_write_requires_same_origin_admin_and_csrf(self):
        payload = {"slot": 1, "connection_id": "a" * 32, "enabled": True}
        headers = {**self.admin, "X-Expected-Csrf-Token": "token",
                   "X-Provided-Csrf-Token": "token"}
        invalid = (
            (headers, "This operation requires a same-origin UniFi admin session"),
            ({**headers, **self.csrf, "X-UserRole": "viewer"}, "UniFi administrator session required"),
            ({**headers, **self.csrf, "X-Provided-Csrf-Token": "wrong"},
             "Refresh the UniFi page: CSRF token is unavailable or expired"),
        )
        for bad, expected_error in invalid:
            with self.subTest(error=expected_error):
                status, response = self.request("POST", "/connections/enable", bad, payload)
                self.assertEqual(status, 403)
                self.assertEqual(response, {"error": expected_error})
        self.assertEqual(self.provider.calls, [])
        status, response = self.request("POST", "/connections/enable",
                                        {**headers, **self.csrf}, payload)
        self.assertEqual(status, 200)
        self.assertEqual(response["state"], "connecting")
        self.assertEqual(self.provider.calls[0][2:], ("/connections/enable", payload))

    def test_early_rejection_response_is_read_after_body_write_breaks(self):
        payload = {"slot": 1, "connection_id": "a" * 32, "enabled": True}
        body_bytes = json.dumps(payload).encode("ascii")
        closed = threading.Event()
        broken_writes = []
        shutdown = self.server.shutdown_request
        send = UnixHTTP.send

        def finish_response(request):
            shutdown(request)
            closed.set()

        def send_after_rejection(client, data):
            if data == body_bytes:
                self.assertTrue(closed.wait(4), "Server must reject the headers before the body write")
                try:
                    return send(client, data)
                except BrokenPipeError:
                    broken_writes.append(True)
                    raise
            return send(client, data)

        # Preserve the real handler, socket and response. Delay only the body
        # send until its missing-origin rejection has closed the server end.
        headers = {**self.admin, "X-Expected-Csrf-Token": "token",
                   "X-Provided-Csrf-Token": "token"}
        with patch.object(self.server, "shutdown_request", side_effect=finish_response), \
                patch.object(UnixHTTP, "send", new=send_after_rejection):
            status, response = self.request("POST", "/connections/enable", headers, payload)
        self.assertEqual(broken_writes, [True])
        self.assertEqual(status, 403)
        self.assertEqual(response, {"error": "This operation requires a same-origin UniFi admin session"})
        self.assertEqual(self.provider.calls, [])

    def test_broken_write_without_an_http_response_is_not_an_authorization_result(self):
        with patch.object(UnixHTTP, "request", side_effect=BrokenPipeError), \
                self.assertRaises(http.client.ResponseNotReady):
            self.request("POST", "/connections/enable", self.admin, {"enabled": True})
        self.assertEqual(self.provider.calls, [])

    def test_removed_static_ui_is_not_served_or_redirected_by_the_api(self):
        for path in ("/ui", "/ui/", "/ui/app.js", "/ui/styles.css", "/index.html"):
            with self.subTest(path=path):
                status, result = self.request("GET", path, self.admin)
                self.assertEqual(status, 404)
                self.assertEqual(result, {"error": "Not found"})
                self.assertIsNone(self.last_location)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(self.request("GET", "/state", self.admin)[0], 200)
        self.assertEqual(self.provider.calls[0][0], "state")

    def test_native_validation_errors_keep_their_safe_operator_message(self):
        headers = {**self.admin, **self.csrf,
                   "X-Expected-Csrf-Token": "token",
                   "X-Provided-Csrf-Token": "token"}
        for error in (
                EngineConfigError("Selected endpoint is not present in the subscription"),
                BindingError("Native UniFi VPN inventory is unavailable")):
            with self.subTest(error=type(error).__name__), patch.object(
                    self.provider, "native_action", side_effect=error):
                status, result = self.request("POST", "/native/stage", headers,
                                              {"alias": "demo", "endpoint_id": "a" * 16})
                self.assertEqual(status, 400)
                self.assertEqual(result, {"error": str(error)})


class StateProviderTests(unittest.TestCase):
    def test_native_menu_requires_verified_embedded_and_served_module(self):
        api = type("FakeAPI", (), {"networks": lambda self: [],
                                   "routes": lambda self: []})()
        with tempfile.TemporaryDirectory() as temp, \
             patch("hiddify_unifi.web_panel.LocalUniFiAPI", lambda _: api):
            for state, embedded, served, expected in (
                    ("current", True, True, True),
                    ("stale", False, True, False),
                    ("incomplete", True, False, False),
                    ("unverified", False, False, False)):
                result = {"state": state, "staged": True,
                          "embedded_current": embedded, "served_current": served}
                with self.subTest(state=state), patch(
                        "hiddify_unifi.web_panel.native_ui_status", return_value=result):
                    actual = StateProvider(temp).state({"id": "owner", "role": "owner"})
                    self.assertEqual(actual["native_menu_registered"], expected)
                    self.assertEqual(actual["native_ui"], result)

    def test_no_secret_and_no_network_mutations_from_status(self):
        with tempfile.TemporaryDirectory() as temp:
            fake = type("FakeAPI", (), {"networks": lambda self: [
                {"_id": "a" * 24, "name": "Office", "purpose": "corporate",
                 "privateKey": "SECRET_SHOULD_NOT_APPEAR"},
                {"_id": "11111111-2222-4333-8444-555555555555",
                 "name": "VLAN", "purpose": "corporate"},
                {"_id": "../invalid", "name": "Invalid", "purpose": "corporate"},
                {"_id": "b" * 24, "name": "Existing AWG", "purpose": "vpn-client"},
            ]})()
            with patch("hiddify_unifi.web_panel.LocalUniFiAPI", lambda owner: fake):
                state = StateProvider(temp).state({"id": "owner", "role": "owner"})
            self.assertTrue(state["network_api_available"])
            self.assertEqual(state["targets"], [
                {"id": "a" * 24, "name": "Office"},
                {"id": "11111111-2222-4333-8444-555555555555", "name": "VLAN"},
            ])
            self.assertEqual(state["connections"], [])
            self.assertEqual(state["mode"], "native-connections")
            self.assertEqual(state["site"], "default")
            self.assertTrue(state["activation_supported"])
            self.assertNotIn("SECRET_SHOULD_NOT_APPEAR", json.dumps(state))

    def test_connection_poll_uses_one_native_snapshot_and_no_legacy_runtime_probes(self):
        class FakeAPI:
            def __init__(self): self.calls = []
            def networks(self): self.calls.append("networks"); return []
            def routes(self): self.calls.append("routes"); return []
        api = FakeAPI()
        with tempfile.TemporaryDirectory() as temp, \
             patch("hiddify_unifi.web_panel.LocalUniFiAPI", lambda _: api), \
             patch("hiddify_unifi.web_panel.native_ui_status", return_value={}) as ui, \
             patch("hiddify_unifi.web_panel.NativeDataplane.status", side_effect=AssertionError("Legacy runtime poll")), \
             patch("hiddify_unifi.web_panel.NativePilot.inspect", side_effect=AssertionError("Legacy pilot poll")), \
             patch("hiddify_unifi.web_panel.TestClient.status", side_effect=AssertionError("Legacy proxy poll")):
            provider = StateProvider(temp)
            for _ in range(2):
                self.assertEqual(provider.state({"id": "owner", "role": "owner"})["connections"], [])
            self.assertEqual(api.calls, ["networks", "routes", "networks", "routes"])
            self.assertEqual(ui.call_count, 1)

    def test_stage_preview_provision_and_rollback_with_network_11_ids(self):
        """Exercise the real panel/provider/pilot path with only external IO faked."""
        lan = "11111111-2222-4333-8444-555555555555"
        profile = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        route = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
        source = {"outbounds": [{"type": "vless", "tag": "Example WS",
                                "server": "example.org", "server_port": 443}]}
        endpoint = endpoints_from_config(source)[0]["id"]

        class FakeAPI:
            def __init__(self):
                self.items = [{"_id": lan, "purpose": "corporate", "name": "LAN"}]
                self.policies = []
                self.writes = []
            def networks(self): return copy.deepcopy(self.items)
            def routes(self): return copy.deepcopy(self.policies)
            def create_network(self, payload):
                self.writes.append(("create_network", copy.deepcopy(payload)))
                created = {"_id": profile, **copy.deepcopy(payload)}
                self.items.append(created)
                return copy.deepcopy(created)
            def create_route(self, payload):
                self.writes.append(("create_route", copy.deepcopy(payload)))
                created = {"_id": route, **copy.deepcopy(payload)}
                self.policies.append(created)
                return copy.deepcopy(created)
            def delete_route(self, identifier):
                self.writes.append(("delete_route", identifier))
                self.policies = [r for r in self.policies if r["_id"] != identifier]
            def delete_network(self, identifier):
                self.writes.append(("delete_network", identifier))
                self.items = [n for n in self.items if n["_id"] != identifier]

        api = FakeAPI()
        owner = {"id": "admin", "role": "owner"}
        key = lambda byte: base64.b64encode(bytes([byte]) * 32).decode()
        pairs = iter([(key(1), key(2)), (key(3), key(4))])
        with tempfile.TemporaryDirectory() as temp:
            store = SubscriptionStore(temp, fetcher=lambda _: json.dumps(source).encode(),
                                      parser=lambda _: endpoints_from_config(source))
            store.add("demo", "https://sub.example.org/test")
            provider = StateProvider(temp)
            with patch("hiddify_unifi.engine.parse_config_with_core",
                       lambda payload, _: json.loads(payload)), \
                 patch("hiddify_unifi.bridge.generate_keypair", lambda: next(pairs)), \
                 patch("hiddify_unifi.web_panel.LocalUniFiAPI", lambda _: api), \
                 patch("hiddify_unifi.unifi_pilot.query_native_clients_raw", lambda: []), \
                 patch("hiddify_unifi.native_dataplane.shell",
                       side_effect=AssertionError("No host networking commands allowed")):
                staged = provider.native_action(owner, "/native/stage",
                                                {"alias": "demo", "endpoint_id": endpoint})
                self.assertFalse(staged["native_profile_created"])
                proposal = {"slot": 1, "name": "Hiddify VPN", "target_type": "NETWORK",
                            "target_value": lan}
                self.assertFalse(provider.plan(owner, proposal)["changes_made"])
                preview = provider.native_action(owner, "/native/plan", proposal)
                self.assertFalse(preview["changes_made"])
                self.assertEqual(api.writes, [])
                with self.assertRaises(PanelError):
                    provider.native_action(owner, "/native/provision-disabled",
                                           {**proposal, "confirmed": False})
                result = provider.native_action(owner, "/native/provision-disabled",
                                                {**proposal, "confirmed": True})
                self.assertEqual(result["state"], "ready-disabled")
                self.assertFalse(result["routing_enabled"])
                self.assertEqual([op for op, _ in api.writes],
                                 ["create_network", "create_route"])
                self.assertTrue(all(payload["enabled"] is False
                                    for _, payload in api.writes))
                self.assertEqual(api.policies[0]["network_id"], profile)
                self.assertEqual(api.policies[0]["target_devices"],
                                 [{"type": "NETWORK", "network_id": lan}])
                self.assertTrue(api.policies[0]["kill_switch_enabled"])
                result = provider.native_action(owner, "/native/rollback-disabled",
                                                {"slot": 1, "confirmed": True})
                self.assertEqual(result["state"], "rolled-back")
                self.assertEqual([op for op, _ in api.writes][-2:],
                                 ["delete_route", "delete_network"])
                self.assertEqual(len(api.items), 1)
                self.assertEqual(api.policies, [])
                self.assertFalse(Path(temp, "connections/1/unifi-pilot-journal.json").exists())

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

