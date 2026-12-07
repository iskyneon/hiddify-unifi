#!/usr/bin/env python3
"""Disposable ARM64 CI proof of the unchanged production WG endpoint config.

No UniFi API is called. No router is contacted. All kernel interfaces other
than an explicitly tracked ingress test veth live in disposable namespaces.
Private subscription material, generated keys, configs and Core logs are
never printed or uploaded.
"""
from __future__ import annotations

import hashlib
import http.server
import ipaddress
import json
import math
import os
from pathlib import Path
import platform
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

from hiddify_unifi.endpoint import EndpointError, new_identity, prepare, render
from hiddify_unifi.connection_runtime import process_owns_udp_port
from hiddify_unifi.engine import render_core_config
from hiddify_unifi.live_test import subscription_from_environment, transport_description
from hiddify_unifi.subscriptions import SubscriptionStore, endpoints_from_config, parse_config_with_core

HTTPS_HOST = "cp.cloudflare.com"
HTTPS_URL = "https://cp.cloudflare.com/generate_204"


class ProofError(Exception):
    pass


def run(args: list[str], *, timeout: float = 25, check: bool = True,
        input: bytes | None = None) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(args, input=input, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout, env=CLEAN_ENV)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProofError("A required test command failed or timed out") from exc
    if check and result.returncode:
        # Exceptions must never echo argv or command stderr (which may contain
        # remote server information or native client key material).
        raise ProofError("A required test command returned an error")
    return result


def ns(name: str, *args: str, **kwargs) -> subprocess.CompletedProcess:
    return run(["ip", "netns", "exec", name, *args], **kwargs)


def put(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    path.chmod(0o600)


def pass_check(message: str) -> None:
    print("PASS: " + message, flush=True)


def server_is_hostname(config: dict) -> bool:
    server = config["outbounds"][0].get("server")
    if not isinstance(server, str) or not server:
        return False
    try:
        ipaddress.ip_address(server.strip("[]"))
        return False
    except ValueError:
        return ":" not in server and any(char.isalpha() for char in server)


def policy_route_fixture() -> bool:
    if os.environ.get("HIDDIFY_POLICY_ROUTING") != "1":
        return False
    main = json.loads(run(["ip", "-4", "-j", "route", "show", "table", "main", "default"]).stdout)
    custom = json.loads(run(["ip", "-4", "-j", "route", "show", "table", "100", "default"]).stdout)
    rules = json.loads(run(["ip", "-4", "-j", "rule", "show"]).stdout)
    resolved = json.loads(run(["ip", "-4", "-j", "route", "get", "1.1.1.1"]).stdout)
    nameservers = [line.split()[1] for line in Path("/etc/resolv.conf").read_text().splitlines()
                   if line.split() and line.split()[0] == "nameserver"]
    if (main or not any(route.get("dst") == "default" and route.get("dev") == "wan0" for route in custom)
            or not any(rule.get("priority") == 40000 and str(rule.get("table")) == "100" for rule in rules)
            or not resolved or resolved[0].get("dev") != "wan0" or nameservers != ["1.1.1.1"]):
        raise ProofError("The required policy-only WAN and nonloopback DNS fixture is unavailable")
    pass_check("Core namespace has no main default; rule 40000/table 100 supplies WAN and nonloopback DNS")
    return True


class Proof:
    def __init__(self, directory: Path, core: Path):
        self.directory, self.core = directory, core
        self.proc: subprocess.Popen | None = None
        self.log = None
        self.namespaces: list[str] = []
        self.host_links: list[str] = []
        self.startup_state = "not-started"
        self.prefix = os.environ.get("HIDDIFY_PROOF_PREFIX") or "hg" + os.urandom(3).hex()
        if not re.fullmatch(r"hg[a-z0-9]{6,9}", self.prefix):
            raise ProofError("The disposable namespace ownership prefix is invalid")
        self.defaults = run(["ip", "-4", "route", "show", "default"]).stdout

    def namespace(self, suffix: str) -> str:
        name = self.prefix + suffix
        run(["ip", "netns", "add", name])
        self.namespaces.append(name)
        run(["ip", "-n", name, "link", "set", "lo", "up"])
        return name

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
            self.proc = None
        if self.log is not None:
            self.log.close()
            self.log = None

    def close(self) -> None:
        self.stop()
        for name in reversed(self.namespaces):
            run(["ip", "netns", "del", name], check=False)
        for name in reversed(self.host_links):
            run(["ip", "link", "del", name], check=False)
        if run(["ip", "-4", "route", "show", "default"]).stdout != self.defaults:
            raise ProofError("Host default route changed during the isolated proof")

    def start(self, result: dict) -> bool:
        self.stop()
        folder = self.directory / "managed" / "1"
        put(folder / "core.json", result["config"])
        put(folder / "native-client.conf", result["native_config"])
        put(folder / "identity.json", json.dumps(result["identity"]))
        self.log = (self.directory / "core-private.log").open("wb")
        self.proc = subprocess.Popen(
            ["setpriv", "--bounding-set=-all,+net_raw", "--no-new-privs",
             str(self.core), "srun", "-c", str(folder / "core.json")],
            stdout=self.log, stderr=subprocess.STDOUT, cwd=folder,
            env={**CLEAN_ENV, "HOME": str(folder)},
        )
        self.startup_state = "waiting-for-listener"
        for _ in range(80):
            if self.proc.poll() is not None:
                self.startup_state = "core-exit-" + str(self.proc.returncode)
                return False
            try:
                with socket.create_connection(("127.0.0.1", result["health_port"]), timeout=.2):
                    status = Path(f"/proc/{self.proc.pid}/status").read_text()
                    caps = {line.split(":")[0]: int(line.split(":")[1].strip(), 16)
                            for line in status.splitlines() if line.startswith(("CapBnd:", "CapEff:"))}
                    if caps != {"CapBnd": 1 << 13, "CapEff": 1 << 13}:
                        raise ProofError("Core did not run with only CAP_NET_RAW")
                    if process_owns_udp_port(self.proc.pid, result["metadata"]["bridge_port"]):
                        self.startup_state = "listeners-ready"
                        return True
                    self.startup_state = "wireguard-listener-unavailable"
            except OSError:
                pass
            time.sleep(.1)
        if self.startup_state != "wireguard-listener-unavailable":
            self.startup_state = "listener-timeout"
        return False

    def https(self, *, namespace: str | None = None, proxy: int | None = None,
              target_ip: str | None = None, timeout: int = 20) -> bool:
        args = ["curl", "-4", "--silent", "--output", "/dev/null", "--write-out", "%{http_code}",
                "--connect-timeout", str(min(timeout, 10)), "--max-time", str(timeout)]
        if proxy is not None:
            args += ["--noproxy", "", "--proxy", f"socks5h://127.0.0.1:{proxy}"]
        else:
            args += ["--noproxy", "*", "--proxy", ""]
        if target_ip is not None:
            args += ["--resolve", f"{HTTPS_HOST}:443:{target_ip}"]
        args.append(HTTPS_URL)
        result = ns(namespace, *args, timeout=timeout + 3, check=False) if namespace else run(
            args, timeout=timeout + 3, check=False)
        return result.returncode == 0 and result.stdout == b"204"

    @staticmethod
    def dns(namespace: str, timeout: int = 10) -> bool:
        result = ns(namespace, "dig", "+short", f"+time={timeout}", "+tries=1",
                    "@1.1.1.1", "cloudflare.com", "A", timeout=timeout + 3, check=False)
        if result.returncode:
            return False
        for line in result.stdout.splitlines():
            try:
                if ipaddress.ip_address(line.decode("ascii")).version == 4:
                    return True
            except (ValueError, UnicodeError):
                pass
        return False

    def reject_nonloopback(self, native_config: str) -> None:
        """A peer with the RIGHT keys must not handshake through a host veth."""
        bad = self.namespace("bad")
        outside = self.prefix + "o"
        run(["ip", "link", "add", outside, "type", "veth", "peer", "name", "outside",
             "netns", bad])
        self.host_links.append(outside)
        run(["ip", "addr", "add", "10.254.242.1/30", "dev", outside])
        run(["ip", "link", "set", outside, "up"])
        run(["ip", "-n", bad, "addr", "add", "10.254.242.2/30", "dev", "outside"])
        run(["ip", "-n", bad, "link", "set", "outside", "up"])
        # Prove this is a working ingress path, not a disconnected negative test.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
            control.bind(("10.254.242.1", 53011))
            control.settimeout(4)
            received: list[bytes] = []

            def receive():
                try:
                    data, peer = control.recvfrom(1024)
                    received.append(data)
                    control.sendto(data, peer)
                except OSError:
                    return

            thread = threading.Thread(target=receive, daemon=True)
            thread.start()
            ns(bad, "python3", "-c", "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); "
               "s.settimeout(3); s.sendto(b'ingress-control',('10.254.242.1',53011)); "
               "assert s.recv(64)==b'ingress-control'")
            thread.join(timeout=4)
            if received != [b"ingress-control"]:
                raise ProofError("The external ingress control packet was not received")
        wrong_path = native_config.replace("127.0.0.1:53001", "10.254.242.1:53001")
        wrong_path = wrong_path.replace("PersistentKeepalive = 15", "PersistentKeepalive = 1")
        self.configure_peer(bad, "publicprobe", wrong_path, born_on_host=False)
        run(["ip", "-n", bad, "route", "add", "203.0.113.1/32", "dev", "publicprobe"])
        ns(bad, "ping", "-c", "1", "-W", "1", "203.0.113.1", timeout=3, check=False)
        time.sleep(3)
        handshakes = ns(bad, "wg", "show", "publicprobe", "latest-handshakes").stdout.splitlines()
        if len(handshakes) != 1 or handshakes[0].split()[-1] != b"0":
            raise ProofError("A valid native peer reached the endpoint over a nonloopback interface")
        run(["ip", "netns", "del", bad])
        self.namespaces.remove(bad)
        run(["ip", "link", "del", outside], check=False)
        self.host_links.remove(outside)
        pass_check("authenticated WireGuard peer rejected on working nonloopback ingress")

    def configure_peer(self, namespace: str, name: str, native_config: str,
                       *, born_on_host: bool) -> None:
        config_path = self.directory / (name + ".conf")
        put(config_path, native_config)
        stripped = run(["wg-quick", "strip", str(config_path)]).stdout
        put(config_path, stripped)
        if born_on_host:
            run(["ip", "link", "add", name, "type", "wireguard"])
            self.host_links.append(name)
            run(["wg", "setconf", name, str(config_path)])
            run(["ip", "link", "set", name, "netns", namespace])
            self.host_links.remove(name)
        else:
            run(["ip", "-n", namespace, "link", "add", name, "type", "wireguard"])
            ns(namespace, "wg", "setconf", name, str(config_path))
        run(["ip", "-n", namespace, "addr", "add", "10.254.244.6/32", "dev", name])
        run(["ip", "-n", namespace, "link", "set", name, "mtu", "1280", "up"])

    def native_and_lan(self, native_config: str) -> tuple[str, str, str]:
        native, lan = self.namespace("native"), self.namespace("lan")
        interface = self.prefix + "wg"
        self.configure_peer(native, interface, native_config, born_on_host=True)
        run(["ip", "-n", native, "route", "add", "default", "dev", interface])
        run(["ip", "-n", native, "link", "add", "lan", "type", "veth", "peer",
             "name", "gateway", "netns", lan])
        run(["ip", "-n", native, "addr", "add", "192.0.2.1/24", "dev", "lan"])
        run(["ip", "-n", native, "link", "set", "lan", "up"])
        run(["ip", "-n", lan, "addr", "add", "192.0.2.2/24", "dev", "gateway"])
        run(["ip", "-n", lan, "link", "set", "gateway", "up"])
        run(["ip", "-n", lan, "route", "add", "default", "via", "192.0.2.1"])
        ns(native, "sysctl", "-qw", "net.ipv4.ip_forward=1")
        ns(native, "sysctl", "-qw", "net.ipv4.conf.all.rp_filter=0")
        # There is deliberately no source NAT: the endpoint must accept and
        # return traffic for 192.0.2.2 as well as native client 10.254.244.6.
        return native, lan, interface

    @staticmethod
    def no_local_service_exposure(native: str) -> None:
        hits: list[bool] = []

        class Sentinel(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(True)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_):
                pass

        with http.server.HTTPServer(("127.0.0.1", 0), Sentinel) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_address[1]
            run(["curl", "--silent", "--noproxy", "*", "--max-time", "2",
                 f"http://127.0.0.1:{port}/"])
            if hits != [True]:
                raise ProofError("Local service exposure control failed")
            hits.clear()
            result = ns(native, "curl", "--silent", "--noproxy", "*", "--max-time", "3",
                        f"http://10.254.244.5:{port}/", check=False, timeout=5)
            server.shutdown()
            thread.join(timeout=2)
            if result.returncode == 0 or hits:
                raise ProofError("Endpoint own address exposed a host loopback service")
        pass_check("endpoint own address cannot reach a host loopback HTTP service")


def public_startup_fixture(directory: Path, core: Path) -> None:
    """Diagnose binary support before downloading any private subscription.

    Only this fully synthetic startup can emit its finite error excerpt. Its
    destination and UUID are public documentation values; generated WG keys
    and paths are replaced. Private subscription Core stderr stays private.
    """
    parsed = {"outbounds": [{"type": "vless", "tag": "public-startup-fixture",
                            "server": "192.0.2.1", "server_port": 443,
                            "uuid": "11111111-1111-4111-8111-111111111111"}]}
    result = render(parsed, endpoints_from_config(parsed)[0]["id"], 1, new_identity(1))
    proof = Proof(directory, core)
    try:
        if not proof.start(result):
            proof.stop()
            text = (directory / "core-private.log").read_text(errors="replace")
            text = re.sub(r"\x1b\[[0-9;]*m", "", text)
            for key, value in result["identity"].items():
                if key.endswith("_key"):
                    text = text.replace(value, "[fixture-key]")
            text = text.replace(str(directory), "[fixture]")
            lines = [line for line in text.splitlines()
                     if any(token in line.lower() for token in ("fatal", "error", "panic", "failed"))]
            for line in lines[-3:]:
                print("PUBLIC FIXTURE DIAGNOSTIC: " + line[:500], flush=True)
            raise ProofError("Synthetic production endpoint startup failed (" + proof.startup_state + ")")
    finally:
        proof.close()
    pass_check("synthetic production endpoint started before accessing private subscription")


def production_health(port: int, identity: dict, native: str, core_pid: int):
    """Use exactly the manager's HTTPS result parser and native WG observer."""
    from hiddify_unifi.connection_runtime import SystemRuntime, handshake_for, read_native_handshakes
    runtime = SystemRuntime()
    if not process_owns_udp_port(core_pid, 53000 + identity["slot"]):
        raise ProofError("The production socket observer did not verify Core's actual WG listener")
    result = runtime.probe(port)
    if (result.get("healthy") is not True
            or not ipaddress.ip_address(result.get("public_ip", "")).is_global
            or type(result.get("latency_ms")) not in (int, float)
            or not math.isfinite(result["latency_ms"]) or result["latency_ms"] <= 0
            or result.get("success_count") != 1 or result.get("sample_count") != 1):
        raise ProofError("Production managed HTTPS health contract did not pass")

    def in_native_namespace(argv, **kwargs):
        # The real native interface lives on the gateway host. This fixture
        # keeps its default route inside a namespace, so only the observation
        # location changes; wg arguments/output and production parsing do not.
        return subprocess.run(["ip", "netns", "exec", native, *argv], env=CLEAN_ENV, **kwargs)

    observed = read_native_handshakes(runner=in_native_namespace)
    status = handshake_for(identity, observed, time.time())
    if status.get("native_handshake_state") != "fresh":
        raise ProofError("Production native handshake observer did not verify the actual kernel peer")
    pass_check("production observers verified Core-owned UDP, remote HTTPS public IP/latency and fresh native handshake")
    return runtime


def main() -> int:
    if (os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("HIDDIFY_DISPOSABLE_CI") != "1"
            or platform.machine() not in {"aarch64", "arm64"}):
        raise ProofError("This proof requires the disposable GitHub ARM64 runner")
    def interrupted(*_):
        raise ProofError("The disposable proof was interrupted")
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    os.umask(0o077)
    workspace = Path(os.environ["GITHUB_WORKSPACE"])
    core = workspace / "src" / "bin" / "hiddify-core"
    version = json.loads((core.parent / "versions.json").read_text())["components"]["hiddify-core"]
    if hashlib.sha256(core.read_bytes()).hexdigest() != version["binary_sha256"]:
        raise ProofError("Bundled Core binary does not match the pinned product SHA-256")
    wanted = os.environ.get("HIDDIFY_TRANSPORT")
    if wanted not in {"ws", "xhttp"}:
        raise ProofError("A WS or XHTTP transport matrix entry is required")
    policy_only = policy_route_fixture()
    target_ip = socket.getaddrinfo(HTTPS_HOST, 443, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    # RUNNER_TEMP is runner-owned and may be 0700. After dropping DAC_OVERRIDE,
    # uid 0 cannot traverse that foreign private parent. /tmp plus a root-owned
    # 0700 child matches the product's root-owned /data/hiddify-native tree.
    with tempfile.TemporaryDirectory(prefix="managed-wg-", dir="/tmp") as temporary:
        directory = Path(temporary)
        (directory / "bin").mkdir(mode=0o700)
        (directory / "bin" / "hiddify-core").symlink_to(core)
        public_startup_fixture(directory, core)
        parsed: dict = {}

        def parser(content: bytes):
            parsed.update(parse_config_with_core(content, str(core)))
            return endpoints_from_config(parsed)

        store = SubscriptionStore(directory, core_binary=str(core), parser=parser)
        record = store.add("private-ci", subscription_from_environment())
        candidates = []
        for endpoint in record["endpoints"]:
            try:
                config = render_core_config(parsed, endpoint["id"], 1)
                if endpoint["protocol"] == "vless" and transport_description(config).split("+")[0] == wanted:
                    if policy_only and not server_is_hostname(config):
                        continue
                    candidates.append(endpoint["id"])
            except ValueError:
                continue
        if not candidates:
            raise ProofError("The private subscription has no matching transport with a DNS-hostname server" if policy_only
                             else "The private subscription has no matching supported transport")
        proof = Proof(directory, core)
        try:
            selected = None
            for candidate in candidates[:4]:
                result = prepare(directory, 1, "private-ci", candidate)
                if policy_only and not server_is_hostname(json.loads(result["config"])):
                    raise ProofError("The production-rendered upstream lost its hostname")
                if proof.start(result) and proof.https(proxy=result["health_port"]):
                    selected = result
                    break
                print("CHECK: private candidate unavailable (" + proof.startup_state + ")", flush=True)
            if selected is None:
                raise ProofError("No production-rendered endpoint passed startup and proxy HTTPS health")
            pass_check("exact bundled Core started production config with only CAP_NET_RAW; proxy HTTPS 204")
            if policy_only:
                pass_check("private upstream is a DNS hostname; production Core resolved it through policy-only WAN")
            proof.reject_nonloopback(selected["native_config"])
            native, lan, interface = proof.native_and_lan(selected["native_config"])
            for label, namespace in (("native client IPv4 source", native), ("forwarded LAN IPv4 source without NAT", lan)):
                if not proof.https(namespace=namespace, target_ip=target_ip):
                    raise ProofError("HTTPS 204 failed through " + label)
                if not proof.dns(namespace):
                    raise ProofError("UDP DNS failed through " + label)
                if policy_only and not proof.https(namespace=namespace):
                    raise ProofError("Hostname HTTPS with normal DNS resolution failed through " + label)
                pass_check(label + " carried real HTTPS 204 and UDP DNS over userspace WG and VLESS")
                if policy_only:
                    pass_check(label + " resolved the HTTPS hostname normally through the VPN")
            handshake = ns(native, "wg", "show", interface, "latest-handshakes").stdout.splitlines()
            if len(handshake) != 1 or int(handshake[0].split()[-1]) <= 0:
                raise ProofError("Native loopback peer did not complete a WireGuard handshake")
            counters = ns(native, "wg", "show", interface, "transfer").stdout.splitlines()
            if len(counters) != 1 or any(int(v) <= 0 for v in counters[0].split()[-2:]):
                raise ProofError("WireGuard transfer counters did not record bidirectional data")
            pass_check("loopback peer completed authenticated WireGuard handshake and bidirectional transfer")
            runtime = production_health(selected["health_port"], selected["identity"], native, proof.proc.pid)
            proof.no_local_service_exposure(native)
            proof.stop()
            stopped_health = runtime.probe(selected["health_port"])
            if (stopped_health.get("healthy") is not False
                    or stopped_health.get("public_ip") is not None or stopped_health.get("latency_ms") is not None
                    or stopped_health.get("success_count") != 0 or stopped_health.get("sample_count") != 1
                    or not stopped_health.get("error_code")):
                raise ProofError("Production health reported connectivity after Core stopped")
            if {path.name for path in (directory / "managed" / "1").iterdir()} != {
                    "core.json", "identity.json", "native-client.conf"}:
                raise ProofError("Core created unexpected files in the managed connection directory")
            pass_check("Core kept the managed working directory limited to its owned configuration files")
            for namespace in (native, lan):
                if (proof.https(namespace=namespace, target_ip=target_ip, timeout=4)
                        or proof.dns(namespace, timeout=2)):
                    raise ProofError("Traffic escaped after Core stopped")
            if not proof.https(target_ip=target_ip):
                raise ProofError("Host WAN control failed after Core stopped")
            if policy_only and not proof.https():
                raise ProofError("Policy-only WAN hostname resolution failed after Core stopped")
            pass_check("Core stop blocked native and forwarded LAN HTTPS/DNS while host WAN remained usable")
        finally:
            proof.close()
    pass_check("temporary namespaces cleaned and host default route unchanged; no UniFi API was used")
    return 0


CLEAN_ENV = {key: value for key, value in os.environ.items()
             if key != "HIDDIFY_SUBSCRIPTION_URL" and "proxy" not in key.lower()}

if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ProofError, EndpointError) as exc:
        print("FAIL: " + str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
    except Exception:
        # A traceback might include downloaded configuration. Keep failures
        # private and report the stage through the preceding controlled PASS.
        print("FAIL: managed WireGuard proof could not complete", file=sys.stderr, flush=True)
        sys.exit(1)
