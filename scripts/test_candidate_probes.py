#!/usr/bin/env python3
"""Disposable ARM64 proof of production candidate HTTPS measurement.

Runs without root or network configuration changes. Private subscription
material, endpoint labels, addresses, configs and Core output are never logged.
Only the exact bundled Core, real HTTPS probes and private scratch files are
used; the product's managed VPN files are preserved byte for byte.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

from hiddify_unifi.candidates import CandidateScanner
from hiddify_unifi.endpoint import render_proxy
from hiddify_unifi.engine import PROXY_TYPES, render_core_config
from hiddify_unifi.https_probe import clean_environment, stop_process
from hiddify_unifi.live_test import subscription_from_environment, transport_description
from hiddify_unifi.subscriptions import (SubscriptionStore, atomic_write,
                                        endpoints_from_config, parse_config_with_core)

PINNED_SOURCE = "e2975bc3daf6a7571623637deebd9beb54fcfaba"
PINNED_BINARY = "99e0e9b1be0e2be95f62fe221d2c57802ffc79f2fb4eb393ac43deebf12a828f"


class ProofError(Exception):
    """Only a static, nonsecret stage label may be passed to this exception."""


def require(condition, stage):
    if not condition:
        raise ProofError(stage)


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for value in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(value)
    return result.hexdigest()


def snapshot(folder):
    return {str(path.relative_to(folder)): (digest(path), stat.S_IMODE(path.stat().st_mode))
            for path in folder.rglob("*") if path.is_file()}


def pass_check(message):
    print("PASS: " + message, flush=True)


class TrackedChildren:
    """Observe real subprocesses without replacing their packet measurements."""

    def __init__(self, root):
        self.root = root
        self.original = subprocess.Popen
        self.children = []
        self.cores = []
        self.maximum = 0
        self.lock = threading.Lock()
        self.cancel = None
        self.cancelled_cores = []

    def start(self, args, **kwargs):
        require(isinstance(args, list) and args, "unexpected-command")
        core = args[0] == str(self.root / "bin/hiddify-core")
        require(core or args[0] == "curl", "unexpected-command")
        require(kwargs.get("start_new_session") is True, "missing-child-session")
        environment = kwargs.get("env", {})
        require("HIDDIFY_SUBSCRIPTION_URL" not in environment
                and not any("proxy" in key.lower() for key in environment), "unsafe-child-environment")
        running_core = core and len(args) > 1 and args[1] == "srun"
        if running_core:
            require(len(args) == 4 and args[2] == "-c", "unexpected-core-command")
            path = Path(args[3])
            require(path.is_relative_to(self.root / "runtime/candidate-probes")
                    and stat.S_IMODE(path.stat().st_mode) == 0o600
                    and stat.S_IMODE(path.parent.stat().st_mode) == 0o700,
                    "unsafe-temporary-config")
            config = json.loads(path.read_bytes())
            inbounds, outbounds = config.get("inbounds", []), config.get("outbounds", [])
            require("endpoints" not in config and len(inbounds) == 1
                    and inbounds[0].get("type") == "mixed"
                    and inbounds[0].get("listen") == "127.0.0.1"
                    and len(outbounds) == 1 and outbounds[0].get("type") in PROXY_TYPES
                    and config.get("route", {}).get("final") == outbounds[0].get("tag"),
                    "candidate-isolation")
            require(config["route"].get("default_interface") == "lo"
                    and outbounds[0].get("inet4_bind_address") == "0.0.0.0"
                    and config.get("dns", {}).get("final") == "system-dns",
                    "production-dns-egress-policy")
        with self.lock:
            process = self.original(args, **kwargs)
            self.children.append(process)
            if core:
                self.cores.append(process)
                self.maximum = max(self.maximum, sum(child.poll() is None for child in self.cores))
            if running_core and self.cancel is not None:
                self.cancelled_cores.append(process)
                self.cancel.set()  # Cancel only after an actual Core has started.
        return process

    def assert_reaped(self):
        require(all(child.poll() is not None for child in self.children), "child-not-reaped")
        require(self.maximum <= 2, "global-candidate-budget")
        require(not list((self.root / "runtime/candidate-probes").glob("probe-*")),
                "private-config-not-cleaned")

    def close(self):
        for child in reversed(self.children):
            stop_process(child)


def save_synthetic(root, alias, parsed, metadata=None):
    payload = json.dumps(parsed).encode()
    store = SubscriptionStore(root, fetcher=lambda _: payload,
                              parser=lambda _: metadata or endpoints_from_config(parsed))
    return store.add(alias, "https://example.com/disposable-ci-fixture")


def healthy_metric(row):
    return (row.get("healthy") is True and row.get("success_count") == 3
            and row.get("sample_count") == 3 and row.get("requested_samples") == 3
            and type(row.get("latency_ms")) in (int, float)
            and math.isfinite(row["latency_ms"]) and row["latency_ms"] > 0)


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("HIDDIFY_DISPOSABLE_CI") == "1"
            and platform.machine() in {"aarch64", "arm64"}, "disposable-arm64-required")
    require(os.geteuid() != 0, "unprivileged-runner-required")
    os.umask(0o077)

    def interrupted(*_):
        raise ProofError("interrupted")
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)

    source = Path(os.environ["GITHUB_WORKSPACE"]) / "src/bin/hiddify-core"
    version = json.loads((source.parent / "versions.json").read_bytes())["components"]["hiddify-core"]
    require(version.get("source_commit") == PINNED_SOURCE
            and version.get("binary_sha256") == PINNED_BINARY
            and digest(source) == PINNED_BINARY, "exact-bundled-core-required")
    url = subscription_from_environment()
    os.environ.pop("HIDDIFY_SUBSCRIPTION_URL", None)

    with tempfile.TemporaryDirectory(prefix="hiddify-candidates-", dir="/tmp") as directory:
        root = Path(directory)
        (root / "bin").mkdir(mode=0o700)
        core = root / "bin/hiddify-core"
        shutil.copyfile(source, core)
        core.chmod(0o700)
        for name in ("identity.json", "native-client.conf", "core.json", "connection.json"):
            atomic_write(root / "managed/1" / name, ("managed sentinel: " + name).encode())
        managed_before = snapshot(root / "managed")
        parsed = {}

        def parse_subscription(content):
            parsed.update(parse_config_with_core(content, str(core)))
            return endpoints_from_config(parsed)

        store = SubscriptionStore(root, core_binary=str(core), parser=parse_subscription)
        record = store.add("private-ci", url)
        del url
        subscription_before = digest(store.config_path("private-ci"))
        pools = {"ws": [], "xhttp": []}
        for entry in record["endpoints"]:
            try:
                kind = transport_description(render_core_config(parsed, entry["id"], 1)).split("+", 1)[0]
                render_proxy(parsed, entry["id"], 56001)
            except ValueError:
                continue
            if kind in pools and len(pools[kind]) < 4:
                pools[kind].append(entry["id"])
        require(all(pools.values()), "ws-xhttp-candidates-required")

        # A working direct control makes the dead-proxy assertion meaningful:
        # the same HTTPS service remains reachable without a selected proxy.
        direct = subprocess.run(
            ["curl", "--silent", "--fail", "--proto", "=https", "--noproxy", "*",
             "--proxy", "", "--connect-timeout", "3", "--max-time", "8",
             "--output", "/dev/null", "--write-out", "%{http_code}",
             "https://1.1.1.1/cdn-cgi/trace"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=9,
            env=clean_environment(), check=False,
        )
        require(direct.returncode == 0 and direct.stdout == b"200", "direct-control-unavailable")
        tracker = TrackedChildren(root)
        scanner = CandidateScanner(root)
        healthy_ids = []
        try:
            with patch("subprocess.Popen", tracker.start):
                for kind in ("ws", "xhttp"):
                    result = scanner.scan("private-ci", pools[kind], samples=3, time_budget=80)
                    require(not result["cancelled"] and not result["error_code"]
                            and any(healthy_metric(row) for row in result["ranked"]),
                            kind + "-https-measurement")
                    healthy_ids.append(result["ranked"][0]["endpoint_id"])
                    require(result["ranked"] == sorted(result["ranked"],
                            key=lambda row: (row["latency_ms"], row["endpoint_id"])), "metric-ranking")
                    tracker.assert_reaped()
                    pass_check(kind.upper() + " candidates measured three real HTTPS samples through isolated SOCKS")

                # The held non-listening port cannot be claimed by another
                # process. A dead selected proxy must never fall back to WAN.
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as closed:
                    closed.bind(("127.0.0.1", 0))
                    dead = {"outbounds": [{"type": "vless", "tag": "Disposable dead candidate",
                            "server": "127.0.0.1", "server_port": closed.getsockname()[1],
                            "uuid": "11111111-1111-4111-8111-111111111111"}]}
                    dead_record = save_synthetic(root, "dead-ci", dead)
                    dead_id = dead_record["endpoints"][0]["id"]
                    result = scanner.scan("dead-ci", [dead_id], samples=3, time_budget=35)
                    require(not result["ranked"] and len(result["results"]) == 1
                            and result["results"][0]["success_count"] == 0
                            and result["results"][0]["sample_count"] == 3,
                            "dead-proxy-used-direct-fallback")
                direct_id = "d" * 16
                save_synthetic(root, "direct-ci", {"outbounds": [{"type": "direct", "tag": "Direct"}]},
                               [{"id": direct_id, "name": "Direct", "protocol": "direct"}])
                result = scanner.scan("direct-ci", [direct_id], samples=3, time_budget=20)
                require(not result["ranked"] and result["results"][0]["error_code"] == "unsupported-protocol",
                        "nonproxy-candidate-accepted")
                tracker.assert_reaped()
                pass_check("dead proxy and direct outbound rejected while direct HTTPS control succeeds")

                cancelled = threading.Event()
                tracker.cancel = cancelled
                result = scanner.scan("private-ci", [healthy_ids[0]], samples=3,
                                      cancelled=cancelled.is_set, time_budget=30)
                tracker.cancel = None
                require(tracker.cancelled_cores and result["cancelled"] and not result["ranked"],
                        "real-core-cancellation")
                tracker.assert_reaped()
                pass_check("cancelling an actual candidate Core reaps it and removes private temporary files")
        finally:
            tracker.close()
        require(snapshot(root / "managed") == managed_before, "managed-vpn-files-changed")
        require(digest(store.config_path("private-ci")) == subscription_before,
                "saved-subscription-changed")
        require(tracker.maximum <= 2, "global-candidate-budget")
        pass_check("at most two Core children; no managed identity, native config, or subscription changes")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ProofError as error:
        print("FAIL: candidate proof stage " + str(error), file=sys.stderr)
        raise SystemExit(1) from None
    except Exception:
        # Never expose upstream parser errors, argv, endpoint names or URLs.
        print("FAIL: candidate proof preparation or private subprocess failure", file=sys.stderr)
        raise SystemExit(1) from None
