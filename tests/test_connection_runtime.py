"""Reconciliation behavior with real lifecycle files and controlled async work."""
from concurrent.futures import Future
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from hiddify_unifi import connections as managed
from hiddify_unifi.connection_runtime import (ConnectionRuntime, LocalWireGuardUnavailable,
                                             SystemRuntime, handshake_for, process_owns_udp_port,
                                             read_native_handshakes)
from test_connections import A, B, FakeAPI, FakeRuntime, render


class Executor:
    def __init__(self, immediate=True):
        self.immediate, self.jobs = immediate, []

    def submit(self, function, *args):
        future = Future()
        self.jobs.append((future, function, args))
        if self.immediate:
            self.complete(len(self.jobs) - 1)
        return future

    def complete(self, index):
        future, function, args = self.jobs[index]
        try:
            future.set_result(function(*args))
        except Exception as error:
            future.set_exception(error)

    def shutdown(self, **kwargs):
        pass


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.api = FakeAPI()
        self.engine = FakeRuntime(self.root)
        self.now = 1000
        self.manager = managed.ConnectionManager(self.root, self.api, renderer=render, runtime=self.engine,
                                                 native_reader=self.api.native, clock=lambda: self.now)
        self.executor = Executor()
        self.daemon = ConnectionRuntime(self.root, native_reader=self.api.native, runtime=self.engine,
                                        handshake_reader=lambda: [("wgclt" + str(i), managed.config_identity(n["wireguard_client_configuration_file"])[2], int(self.now))
                                                                  for i, n in enumerate(self.api.items)],
                                        clock=lambda: self.now, executor=self.executor)
        self.addCleanup(self.daemon.close)

    def create(self, enabled=True):
        return self.manager.create("Home VPN", "main", A, enabled)

    def settle(self):
        self.daemon.tick()
        self.daemon.tick()

    def state(self):
        return self.manager.status(1)

    def test_online_requires_verified_enabled_native_and_remote_health(self):
        self.create()
        self.assertEqual(self.state()["state"], "connecting")
        self.settle()
        row = self.state()
        self.assertEqual(row["state"], "online")
        self.assertTrue(row["native_verified"])
        self.assertTrue(row["native_enabled"])
        self.assertEqual(row["public_ip"], "203.0.113.8")
        self.assertEqual(row["native_handshake"], int(self.now))
        self.assertEqual(row["native_handshake_state"], "fresh")

    def test_native_disable_and_enable_drive_engine_without_policy_changes(self):
        self.create()
        self.settle()
        generation = managed.read_record(self.root, 1)["generation"]
        self.api.items[0]["enabled"] = False
        self.settle()
        self.assertEqual(self.state()["state"], "disabled")
        self.assertFalse(self.engine.running)
        self.assertGreater(managed.read_record(self.root, 1)["generation"], generation)
        self.api.items[0]["enabled"] = True
        self.settle()
        self.assertEqual(self.state()["state"], "online")
        self.assertIn(1, self.engine.running)
        self.assertEqual(self.api.calls, [("create",)])

    def test_unavailable_native_inventory_retains_working_engine_and_reports_unknown(self):
        self.create()
        self.settle()
        before = list(self.engine.calls)
        def unavailable():
            raise RuntimeError("secret inventory body")
        self.daemon.native_reader = unavailable
        self.settle()
        self.assertIn(1, self.engine.running)
        self.assertEqual(self.engine.calls, before)
        row = self.state()
        self.assertEqual(row["state"], "unavailable")
        self.assertFalse(row["native_available"])
        self.assertNotIn("secret", json.dumps(row))

    def test_queued_start_is_invalidated_by_native_disable_without_ten_second_delay(self):
        self.create()
        executor = Executor(immediate=False)
        self.daemon.pool = executor
        self.daemon.tick()
        starts = sum(call[0] == "start" for call in self.engine.calls)
        generation = managed.read_record(self.root, 1)["generation"]
        self.api.items[0]["enabled"] = False
        self.daemon.tick()
        self.assertGreater(managed.read_record(self.root, 1)["generation"], generation)
        executor.complete(0)
        self.daemon.tick()
        self.assertEqual(sum(call[0] == "start" for call in self.engine.calls), starts)
        self.assertEqual(len(executor.jobs), 2)
        executor.complete(1)
        self.daemon.tick()
        self.assertFalse(self.engine.running)
        self.assertEqual(self.state()["state"], "disabled")

    def test_inflight_probe_cannot_restore_online_after_native_disable(self):
        self.create()
        def disable_during_probe():
            self.api.items[0]["enabled"] = False
            with managed.locked(self.root):
                record = managed.read_record(self.root, 1)
                record.update(generation=record["generation"] + 1, enabled=False, pending_enabled=False,
                              native_enabled=False, state="disabled")
                managed.write_record(self.root, record)
        self.engine.probe_hook = disable_during_probe
        self.daemon.tick()
        self.engine.probe_hook = None
        self.settle()
        self.assertNotEqual(self.state()["state"], "online")
        self.assertFalse(self.engine.running)

    def test_queued_worker_cannot_touch_a_new_connection_reusing_slot_and_generation(self):
        old = self.create()
        executor = Executor(immediate=False)
        self.daemon.pool = executor
        self.daemon.tick()
        self.manager.delete(1, expected_id=old["connection_id"])
        new = self.create()
        calls = list(self.engine.calls)
        executor.complete(0)
        self.assertEqual(self.engine.calls, calls)
        self.daemon.tick()
        self.assertEqual(managed.read_record(self.root, 1)["connection_id"], new["connection_id"])
        self.assertNotEqual(old["connection_id"], new["connection_id"])

    def test_health_failure_reports_offline_and_recovers_without_native_recreation(self):
        self.create()
        self.engine.healthy = False
        self.settle()
        self.assertEqual(self.state()["state"], "offline")
        self.assertIn(1, self.engine.running)
        self.engine.healthy = True
        self.now += 11
        self.settle()
        self.assertEqual(self.state()["state"], "online")
        self.assertEqual(self.api.calls, [("create",)])

    def test_missing_local_wireguard_reports_its_cause_and_recovers(self):
        self.create()
        start = self.engine.start
        self.engine.start = MagicMock(side_effect=LocalWireGuardUnavailable())
        probes = sum(call[0] == "probe" for call in self.engine.calls)
        self.settle()
        self.daemon.tick()  # Native observation must not replace the cause.
        row = self.state()
        self.assertEqual(row["state"], "offline")
        self.assertEqual(row["message"], "Local WireGuard listener is unavailable")
        self.assertIsNone(row["public_ip"])
        self.assertEqual(sum(call[0] == "probe" for call in self.engine.calls), probes)
        self.engine.start = start
        self.now += 11
        self.settle()
        self.assertEqual(self.state()["state"], "online")
        self.assertIsNone(managed.read_record(self.root, 1)["engine_error"])
        self.assertEqual(self.api.calls, [("create",)])

    def test_listener_lost_during_successful_probe_cannot_be_online(self):
        self.create()
        self.engine.probe_hook = lambda: setattr(self.engine, "local_available", False)
        self.settle()
        row = self.state()
        self.assertEqual(row["state"], "offline")
        self.assertEqual(row["message"], "Local WireGuard listener is unavailable")
        self.assertIsNone(row["public_ip"])
        self.assertIn(("local-ready", 1, 1), self.engine.calls)
        self.assertEqual(self.api.calls, [("create",)])

    def test_reboot_reconciles_saved_identity_and_restarts_owned_engine(self):
        self.create()
        native_id = self.api.items[0]["_id"]
        self.engine.running.clear()
        self.settle()
        self.assertIn(1, self.engine.running)
        self.assertEqual(self.state()["network_id"], native_id)
        self.assertEqual(self.state()["state"], "online")
        self.assertEqual(self.api.calls, [("create",)])

    def test_interrupted_server_change_restores_committed_config_before_reconciliation(self):
        self.create()
        before = managed.read_record(self.root, 1)
        path = self.root / "managed/1"
        core = (path / "core.json").read_bytes()
        identity = json.loads((path / "identity.json").read_bytes())
        (path / "core.previous.json").write_bytes(core)
        (path / "rollback.json").write_text(json.dumps(before))
        changed = dict(before, generation=before["generation"] + 1, endpoint_id=B,
                       transaction={"kind": "update", "submitted": False}, updated_at=self.now)
        with managed.locked(self.root):
            self.manager._store_bundle(changed, render(self.root, 1, "main", B, identity))
        self.now += 121
        self.settle()
        record = managed.read_record(self.root, 1)
        self.assertEqual(record["endpoint_id"], A)
        self.assertEqual((path / "core.json").read_bytes(), core)
        self.assertIsNone(record["transaction"])
        self.assertEqual(self.state()["state"], "online")
        self.assertEqual(self.api.calls, [("create",)])

    def test_daemon_finishes_authorized_delete_after_udapi_disappears(self):
        self.create()
        lingering = self.api.native()
        self.manager.native_reader = lambda: lingering
        self.assertEqual(self.manager.delete(1)["state"], "deleting")
        self.settle()
        self.assertFalse((self.root / "managed/1").exists())
        self.assertFalse(self.engine.running)

    def test_corrupt_other_slot_does_not_prevent_healthy_reconciliation(self):
        self.create()
        path = self.root / "managed/2"
        path.mkdir()
        (path / "connection.json").write_text("invalid JSON")
        self.settle()
        self.assertEqual(self.state()["state"], "online")
        self.assertTrue(path.exists())

    def test_stale_health_never_remains_online_in_readonly_status(self):
        self.create()
        self.settle()
        self.now += 46
        row = self.state()
        self.assertEqual(row["state"], "unavailable")
        self.assertIsNone(row["public_ip"])
        self.assertIsNone(row["latency_ms"])

    def test_remote_health_alone_is_not_online_without_a_fresh_native_handshake(self):
        self.create()
        self.daemon.handshake_reader = lambda: []
        self.settle()
        self.assertEqual(self.state()["state"], "connecting")
        self.assertEqual(self.state()["native_handshake_state"], "pending")
        public = managed.config_identity(self.api.items[0]["wireguard_client_configuration_file"])[2]
        self.daemon.handshake_reader = lambda: [("wgclt0", public, int(self.now) - 181)]
        self.settle()
        self.assertEqual(self.state()["state"], "connecting")
        self.assertEqual(self.state()["native_handshake_state"], "stale")
        self.daemon.handshake_reader = lambda: [("wgclt0", public, int(self.now)), ("wgclt1", public, int(self.now))]
        self.settle()
        self.assertEqual(self.state()["state"], "conflict")
        self.assertEqual(self.state()["native_handshake_state"], "ambiguous")

    def test_unavailable_handshake_read_keeps_engine_but_cannot_claim_online(self):
        self.create()
        def unavailable():
            raise OSError("wg unavailable")
        self.daemon.handshake_reader = unavailable
        self.settle()
        self.assertEqual(self.state()["state"], "unavailable")
        self.assertEqual(self.state()["native_handshake_state"], "unavailable")
        self.assertIn(1, self.engine.running)


class SystemRuntimeTests(unittest.TestCase):
    @staticmethod
    def systemctl(command, **kwargs):
        body = b"42\n" if command[1] == "show" else b""
        return subprocess.CompletedProcess(command, 0, body, b"")

    def test_handshake_reader_uses_only_public_latest_handshakes_and_exact_peer(self):
        runner = MagicMock(return_value=subprocess.CompletedProcess([], 0, b"wgclt0\tpeer-a\t900\nwgclt1\tpeer-b\t999\n", b""))
        entries = read_native_handshakes(runner)
        self.assertEqual(runner.call_args.args[0], ["wg", "show", "all", "latest-handshakes"])
        self.assertEqual(handshake_for({"bridge_public_key": "peer-a"}, entries, 1000),
                         {"native_handshake": 900, "native_handshake_state": "fresh"})
        self.assertEqual(handshake_for({"bridge_public_key": "peer"}, entries, 1000)["native_handshake_state"], "pending")
    def test_start_waits_for_port_and_keeps_checking_owned_service(self):
        runner = MagicMock(side_effect=self.systemctl)
        ready = MagicMock()
        with patch("hiddify_unifi.connection_runtime.socket.create_connection",
                   side_effect=[ConnectionRefusedError(), ConnectionRefusedError(), ready]) as connect, patch(
                       "hiddify_unifi.connection_runtime.time.sleep"), patch(
                           "hiddify_unifi.connection_runtime.process_owns_udp_port", return_value=True) as owned:
            SystemRuntime(runner).start(1)
        self.assertEqual(connect.call_count, 3)
        self.assertEqual(connect.call_args.args[0], ("127.0.0.1", 53101))
        self.assertGreaterEqual(runner.call_count, 4)
        owned.assert_called_with(42, 53001, Path("/proc"))

    def test_ready_health_port_does_not_hide_missing_wireguard_socket(self):
        runner = MagicMock(side_effect=self.systemctl)
        with patch("hiddify_unifi.connection_runtime.socket.create_connection", return_value=MagicMock()), patch(
                "hiddify_unifi.connection_runtime.process_owns_udp_port", return_value=False), patch(
                "hiddify_unifi.connection_runtime.time.monotonic", side_effect=[0, 0, 1, 11]), patch(
                "hiddify_unifi.connection_runtime.time.sleep"):
            with self.assertRaisesRegex(LocalWireGuardUnavailable, "Local WireGuard listener is unavailable"):
                SystemRuntime(runner).start(1)

    def test_main_pid_change_restarts_readiness_check(self):
        runtime = SystemRuntime(MagicMock(side_effect=self.systemctl))
        with patch.object(runtime, "_main_pid", side_effect=[42, 43, 43, 43]), patch(
                "hiddify_unifi.connection_runtime.socket.create_connection", return_value=MagicMock()) as connect, patch(
                "hiddify_unifi.connection_runtime.process_owns_udp_port", return_value=True) as owned, patch(
                "hiddify_unifi.connection_runtime.time.sleep"):
            runtime.start(1)
        self.assertEqual(connect.call_count, 2)
        self.assertEqual([call.args[:2] for call in owned.call_args_list], [(42, 53001), (43, 53001)])

    def test_post_probe_listener_check_rejects_missing_socket_and_changed_process(self):
        runtime = SystemRuntime(MagicMock(side_effect=self.systemctl))
        with patch("hiddify_unifi.connection_runtime.process_owns_udp_port", return_value=True):
            self.assertEqual(runtime.ensure_local_listener(1, expected_pid=42), 42)
            with self.assertRaises(LocalWireGuardUnavailable):
                runtime.ensure_local_listener(1, expected_pid=41)
            with patch.object(runtime, "_main_pid", side_effect=[42, 43]):
                with self.assertRaises(LocalWireGuardUnavailable):
                    runtime.ensure_local_listener(1, expected_pid=42)
        with patch("hiddify_unifi.connection_runtime.process_owns_udp_port", return_value=False):
            with self.assertRaises(LocalWireGuardUnavailable):
                runtime.ensure_local_listener(1, expected_pid=42)

    def test_udp6_table_requires_owned_inode_and_expected_port(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            process = root / "42"
            (process / "fd").mkdir(parents=True)
            (process / "net").mkdir()
            (process / "fd/4").symlink_to("socket:[123]")
            table = process / "net/udp6"
            table.write_text("sl local_address rem_address st queues timers uid timeout inode\n"
                             "0: 00000000000000000000000000000000:CF09 "
                             "00000000000000000000000000000000:0000 07 0:0 00:0 0 0 0 456\n")
            self.assertFalse(process_owns_udp_port(42, 53001, root))
            table.write_text(table.read_text().replace("456", "123"))
            self.assertTrue(process_owns_udp_port(42, 53001, root))
            self.assertFalse(process_owns_udp_port(42, 53002, root))
            self.assertFalse(process_owns_udp_port(43, 53001, root))

    @unittest.skipUnless(sys.platform.startswith("linux"), "requires Linux proc socket tables")
    def test_real_udp_socket_in_same_namespace_must_belong_to_main_pid(self):
        # A child shares our network namespace; its socket appears in both
        # /proc/PID/net/udp tables but only in the child's descriptor table.
        program = ("import socket, sys\n"
                   "sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
                   "sock.bind(('127.0.0.1', 0))\n"
                   "print(sock.getsockname()[1], flush=True)\n"
                   "sys.stdin.read()\n")
        child = subprocess.Popen([sys.executable, "-c", program], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            value = child.stdout.readline()
            self.assertTrue(value, "local UDP child did not start")
            port = int(value)
            self.assertTrue(process_owns_udp_port(child.pid, port))
            self.assertFalse(process_owns_udp_port(os.getpid(), port))
        finally:
            child.communicate(timeout=5)

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as own:
            own.bind(("127.0.0.1", 0))
            self.assertTrue(process_owns_udp_port(os.getpid(), own.getsockname()[1]))

    def test_health_uses_explicit_socks_without_direct_no_proxy_exclusion(self):
        runner = MagicMock(return_value=subprocess.CompletedProcess([], 0, b"ip=1.1.1.1\nhiddify_time=0.025", b""))
        result = SystemRuntime(runner).probe(53102)
        self.assertTrue(result["healthy"])
        self.assertEqual(result["latency_ms"], 25)
        command = runner.call_args.args[0]
        self.assertEqual(command[command.index("--proxy") + 1], "socks5h://127.0.0.1:53102")
        self.assertEqual(command[command.index("--noproxy") + 1], "")


if __name__ == "__main__":
    unittest.main()
