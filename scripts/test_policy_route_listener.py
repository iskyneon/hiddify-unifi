#!/usr/bin/env python3
"""Disposable ARM64 reproduction of a paused local WG listener.

Run the exact bundled Core with a synthetic VLESS outbound; no subscription or
real WAN is used. Compare a main-table default, a policy-only default, and the
candidate explicit-local-interface configuration. All interfaces and routes
are confined to disposable network namespaces. Never print keys/config/logs.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import tempfile
import time

from hiddify_unifi.endpoint import new_identity, render
from hiddify_unifi.subscriptions import endpoints_from_config

TABLE = "100"
RULE = "100"
WG_PORT = 53001
HEALTH_PORT = 53101
STAGE = "preflight"
ENV = {key: value for key, value in os.environ.items()
       if key != "HIDDIFY_SUBSCRIPTION_URL" and "proxy" not in key.lower()}


class ProofError(Exception):
    pass


def stage(name):
    global STAGE
    STAGE = name


def report_failure(error):
    """Report code locations only: no values, source lines or exception text."""
    safe = lambda value: re.sub(r"[^a-zA-Z0-9_.<>:-]", "_", value)
    print("FAIL: stage=" + safe(STAGE) + " exception=" + safe(type(error).__name__),
          file=sys.stderr, flush=True)
    seen = set()
    while error is not None and id(error) not in seen and len(seen) < 8:
        seen.add(id(error))
        print("TRACE: exception=" + safe(type(error).__name__), file=sys.stderr, flush=True)
        frame = error.__traceback__
        while frame is not None:
            code = frame.tb_frame.f_code
            print("TRACE: " + safe(Path(code.co_filename).name) + ":" + str(frame.tb_lineno)
                  + " " + safe(code.co_name), file=sys.stderr, flush=True)
            frame = frame.tb_next
        error = error.__cause__ or error.__context__


def run(argv, *, check=True, timeout=10):
    try:
        result = subprocess.run(argv, capture_output=True, timeout=timeout, env=ENV)
    except (OSError, subprocess.SubprocessError) as error:
        raise ProofError("A required namespace command failed or timed out") from error
    if check and result.returncode:
        raise ProofError("A required namespace command returned an error")
    return result


def routes_snapshot():
    # Keep host details private; only equality is reported.
    return tuple(run(["ip", family, "-j", kind, "show", *extra]).stdout
                 for family in ("-4", "-6")
                 for kind, extra in (("route", ["table", "all"]), ("rule", [])))


def private_file(path, data):
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    path.chmod(0o600)


def owned_socket(pid, protocol, port):
    """Check socket ownership as well as the child's network namespace."""
    try:
        owned = {target[8:-1] for fd in (Path("/proc") / str(pid) / "fd").iterdir()
                 if (target := os.readlink(fd)).startswith("socket:[")}
        for suffix in ("", "6"):
            path = Path("/proc") / str(pid) / "net" / (protocol + suffix)
            if not path.exists():
                continue
            for line in path.read_text().splitlines()[1:]:
                values = line.split()
                if (len(values) > 9 and values[9] in owned
                        and int(values[1].rsplit(":", 1)[1], 16) == port
                        and (protocol != "tcp" or values[3] == "0A")):
                    return True
    except (OSError, ValueError):
        return False
    return False


def capability_check(pid):
    try:
        values = {line.split(":")[0]: int(line.split(":")[1].strip(), 16)
                  for line in (Path("/proc") / str(pid) / "status").read_text().splitlines()
                  if line.startswith(("CapBnd:", "CapEff:"))}
    except (OSError, ValueError):
        return False
    return values == {"CapBnd": 1 << 13, "CapEff": 1 << 13}


def classify(log):
    # Only finite classifications leave the fixture; never echo Core stderr.
    value = re.sub(r"\x1b\[[0-9;]*m", "", log.read_text(errors="replace")).lower()
    return {"missing default interface": "missing default interface" in value,
            "bind": "bind" in value,
            "operation not permitted": "operation not permitted" in value,
            "network": "network" in value}


def observe(directory, core, config, *, name, policy_only):
    stage(name + ":prepare-files")
    namespace = "hpl" + os.urandom(5).hex()
    created = False
    process = None
    output = None
    folder = directory / name
    folder.mkdir(mode=0o700)
    path, log = folder / "core.json", folder / "core-private.log"
    private_file(path, json.dumps(config).encode())
    private_file(log, b"")
    try:
        stage(name + ":create-namespace")
        run(["ip", "netns", "add", namespace])
        created = True
        prefix = ["ip", "-n", namespace]
        stage(name + ":configure-interfaces")
        run([*prefix, "link", "set", "lo", "up"])
        run([*prefix, "link", "add", "wan0", "type", "dummy"])
        run([*prefix, "addr", "add", "192.0.2.2/24", "dev", "wan0"])
        run([*prefix, "link", "set", "wan0", "up"])
        stage(name + ":configure-routes")
        if policy_only:
            run([*prefix, "route", "add", "table", TABLE, "default", "via", "192.0.2.1", "dev", "wan0", "onlink"])
            run([*prefix, "rule", "add", "priority", RULE, "lookup", TABLE])
        else:
            run([*prefix, "route", "add", "default", "via", "192.0.2.1", "dev", "wan0"])
        stage(name + ":read-main-default")
        main_default = bool(json.loads(run([*prefix, "-j", "route", "show", "table", "main", "default"]).stdout))
        stage(name + ":read-custom-default")
        custom = run([*prefix, "-j", "route", "show", "table", TABLE, "default"], check=False)
        # A missing FIB table may emit a partial '[' before ip exits nonzero.
        # It is expected only in the main-default control; do not JSON-parse it.
        if custom.returncode:
            if policy_only:
                raise ProofError("The expected custom routing table is unavailable")
            custom_default = False
        else:
            custom_default = bool(json.loads(custom.stdout))
        stage(name + ":verify-selected-route")
        selected_route = json.loads(run([*prefix, "-j", "route", "get", "198.51.100.1"]).stdout)
        if main_default == policy_only or custom_default != policy_only or selected_route[0].get("dev") != "wan0":
            raise ProofError("Disposable policy-route fixture did not match its requested layout")
        stage(name + ":start-core")
        output = log.open("wb")
        process = subprocess.Popen(
            ["ip", "netns", "exec", namespace, "setpriv", "--bounding-set=-all,+net_raw", "--no-new-privs",
             str(core), "srun", "-c", str(path)], cwd=folder, stdout=output, stderr=subprocess.STDOUT,
            env={**ENV, "HOME": str(folder)},
        )
        # Observe beyond initial startup: NetworkPause may asynchronously close
        # WG after the mixed TCP listener has already become available.
        samples = []
        stage(name + ":sample-listeners")
        until = time.monotonic() + 8
        while time.monotonic() < until:
            if process.poll() is not None:
                break
            samples.append((owned_socket(process.pid, "tcp", HEALTH_PORT),
                            owned_socket(process.pid, "udp", WG_PORT)))
            time.sleep(.25)
        live = process.poll() is None
        last = samples[-8:]
        tcp = live and len(last) == 8 and all(item[0] for item in last)
        udp = live and len(last) == 8 and all(item[1] for item in last)
        stage(name + ":connect-mixed-listener")
        tcp_connect = live and run(
            ["ip", "netns", "exec", namespace, sys.executable, "-c",
             "import socket; socket.create_connection(('127.0.0.1',53101),timeout=1).close()"],
            check=False, timeout=3).returncode == 0
        stage(name + ":classify-observation")
        observed = {"case": name, "main_default": main_default, "custom_default": custom_default,
                    "process_live": live, "cap_net_raw_only": live and capability_check(process.pid),
                    "tcp53101": tcp, "tcp53101_connect": tcp_connect,
                    "udp53001": udp, "udp53001_seen": any(item[1] for item in samples),
                    "udp53001_absent_last_2s": len(last) == 8 and not any(item[1] for item in last),
                    "log": classify(log)}
        print(json.dumps(observed, sort_keys=True), flush=True)
        return observed
    finally:
        if sys.exc_info()[0] is None:
            stage(name + ":cleanup")
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=4)
            else:
                process.wait()
        if output is not None:
            output.close()
        if created:
            run(["ip", "netns", "del", namespace])


def main():
    stage("preflight")
    if (os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("HIDDIFY_DISPOSABLE_CI") != "1"
            or platform.machine() not in {"aarch64", "arm64"}):
        raise ProofError("This reproduction requires a disposable GitHub ARM64 runner")
    stage("locate-bundled-core")
    workspace = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    core = workspace / "src" / "bin" / "hiddify-core"
    pinned = json.loads((core.parent / "versions.json").read_text())["components"]["hiddify-core"]["binary_sha256"]
    if not core.is_file() or hashlib.sha256(core.read_bytes()).hexdigest() != pinned:
        raise ProofError("Core does not match the product's pinned binary SHA-256")
    if not os.access(core, os.X_OK):
        raise ProofError("The bundled Core must be executable")
    os.umask(0o077)
    stage("snapshot-host-routes")
    before = routes_snapshot()
    parsed = {"outbounds": [{"type": "vless", "tag": "policy-route-fixture",
                            "server": "198.51.100.1", "server_port": 443,
                            "uuid": "11111111-1111-4111-8111-111111111111"}]}
    stage("generate-synthetic-wireguard-identity")
    identity = new_identity(1)
    stage("render-synthetic-configuration")
    candidate = json.loads(render(parsed, endpoints_from_config(parsed)[0]["id"], 1, identity)["config"])
    # Keep the failing alpha.6-dev.1 control after the production renderer gains
    # the explicit-default and independent DNS fixes. These are synthetic data.
    baseline = copy.deepcopy(candidate)
    baseline["route"].pop("default_interface", None)
    baseline["route"].pop("default_domain_resolver", None)
    baseline.pop("dns", None)
    for key in ("inet4_bind_address", "inet6_bind_address"):
        baseline["outbounds"][0].pop(key, None)
    candidate["route"]["default_interface"] = "lo"
    candidate["outbounds"][0]["inet4_bind_address"] = "0.0.0.0"
    try:
        stage("create-private-fixture-directory")
        with tempfile.TemporaryDirectory(prefix="hiddify-policy-route-", dir="/tmp") as temp:
            directory = Path(temp)
            control = observe(directory, core, baseline, name="main-default-control", policy_only=False)
            broken = observe(directory, core, baseline, name="policy-only-baseline", policy_only=True)
            fixed = observe(directory, core, candidate, name="policy-only-candidate", policy_only=True)
        stage("assert-comparison-results")
        for result in (control, broken, fixed):
            if not all(result[key] for key in ("process_live", "cap_net_raw_only", "tcp53101", "tcp53101_connect")):
                raise ProofError("A comparison case did not retain the bounded Core process and mixed listener")
        if not control["udp53001"]:
            raise ProofError("The main-default positive control did not retain its WG listener")
        if not broken["log"]["missing default interface"] or not broken["udp53001_absent_last_2s"]:
            raise ProofError("The policy-only production configuration did not reproduce the missing WG listener")
        # The monitor may log its initial missing main-table default even when
        # an explicit default interface keeps the endpoint alive. Socket state
        # is the gate; preserve that log classification as diagnostic evidence.
        if not fixed["udp53001"]:
            raise ProofError("The candidate did not retain WG without a main-table default")
    finally:
        if sys.exc_info()[0] is None:
            stage("verify-host-routes-unchanged")
        if routes_snapshot() != before:
            raise ProofError("Host routes or policy rules changed during the isolated reproduction")
    print("PASS: policy-only production pauses WG while mixed remains live; explicit local default restores the WG listener", flush=True)
    print("LIMIT: listener startup only; outbound WAN selection, DNS, handshakes and LAN traffic require separate proof", flush=True)
    print("PASS: disposable namespaces removed; host routes and rules unchanged; no subscription or WAN used", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        report_failure(error)
        sys.exit(1)
