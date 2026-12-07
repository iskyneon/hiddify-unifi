"""Opt-in live subscription smoke tests for GitHub Actions.

This is NOT a UniFi installer. Downloads one private subscription from an
environment variable, starts one local-only SOCKS5 proxy at a time and makes
one bounded HTTPS request through each chosen remote proxy. Never logs tokens,
server addresses, share links, endpoint tags or raw core diagnostics.
"""
from __future__ import annotations

import argparse
import collections
import copy
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit, urlunsplit

from .engine import EngineConfigError, config_bytes, render_core_config
from .subscriptions import (
    SubscriptionError, check_url, download_subscription,
    endpoints_from_config, parse_config_with_core,
)

TEST_URL = "https://cp.cloudflare.com/generate_204"
MAX_NODES = 6


class LiveTestError(ValueError):
    """Sanitized, user-safe live test error."""


def subscription_from_environment(env: dict | None = None) -> str:
    """Strip client-side fragment (#334), never put tokens on the command line."""
    variables = env if env is not None else os.environ
    raw = variables.get("HIDDIFY_SUBSCRIPTION_URL", "")
    if not raw:
        raise LiveTestError("Configure the HIDDIFY_SUBSCRIPTION_URL GitHub Actions secret")
    try:
        split = urlsplit(raw)
        clean = urlunsplit((split.scheme, split.netloc, split.path, split.query, ""))
        return check_url(clean)
    except (ValueError, SubscriptionError) as exc:
        raise LiveTestError("Subscription URL is not valid HTTPS") from exc


def transport_description(config: dict) -> str:
    outbound = config["outbounds"][0]
    transport = outbound.get("transport")
    kind = transport.get("type", "tcp") if isinstance(transport, dict) else "tcp"
    if not isinstance(kind, str) or not kind.isascii() or not kind.isalnum():
        kind = "other"
    tls = outbound.get("tls")
    reality = tls.get("reality", {}) if isinstance(tls, dict) else {}
    reality_enabled = isinstance(reality, dict) and reality.get("enabled") is True
    return kind + ("+reality" if reality_enabled else "")


def select_candidates(parsed: dict, max_nodes: int = MAX_NODES) -> list[tuple[dict, str]]:
    """Prefer one of each transport before sampling additional nodes."""
    if type(max_nodes) is not int or not 1 <= max_nodes <= MAX_NODES:
        raise LiveTestError("Invalid live test node limit")
    diverse, rest = [], []
    signatures = set()
    for endpoint in endpoints_from_config(parsed):
        try:
            config = render_core_config(parsed, endpoint["id"], 1)
        except EngineConfigError:
            continue
        description = transport_description(config)
        signature = (endpoint["protocol"], description)
        candidate = (config, description)
        if signature not in signatures:
            diverse.append(candidate)
            signatures.add(signature)
        else:
            rest.append(candidate)
    if not diverse and not rest:
        raise LiveTestError("No compatible single-hop endpoints found")
    return (diverse + rest)[:max_nodes]


def local_proxy_config(tun_config: dict, port: int) -> dict:
    """Replace TUN inbound with loopback-only SOCKS/HTTP proxy; do not alter host routes."""
    if type(port) is not int or not 1024 <= port <= 65535:
        raise LiveTestError("Invalid local test port")
    if len(tun_config.get("outbounds", [])) != 1:
        raise LiveTestError("One remote outbound is required")
    result = copy.deepcopy(tun_config)
    result["inbounds"] = [{
        "type": "mixed", "tag": "live-smoke-in",
        "listen": "127.0.0.1", "listen_port": port,
    }]
    result.pop("dns", None)
    result.pop("experimental", None)
    result["route"] = {"final": result["outbounds"][0]["tag"]}
    return result


def _free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _wait_for_local_listener(proc: subprocess.Popen, port: int, timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def probe_one(core: str, config: dict, timeout: int = 12) -> bool:
    """Use CURL through SOCKS5h (no direct fallback), with no credentials in logs."""
    if type(timeout) is not int or not 3 <= timeout <= 20:
        raise LiveTestError("Timeout must be between 3 and 20 seconds")
    port = _free_local_port()
    safe = local_proxy_config(config, port)
    with tempfile.TemporaryDirectory(prefix="hiddify-live-") as directory:
        root = Path(directory)
        path = root / "core.json"
        path.write_bytes(config_bytes(safe))
        path.chmod(0o600)
        # Core logs might include remote hostnames or credentials: keep them
        # private and discard, never print or attach as an Actions artifact.
        with (root / "core.log").open("wb") as stream:
            try:
                proc = subprocess.Popen(
                    [core, "srun", "-c", str(path)],
                    stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except OSError:
                return False
            try:
                if not _wait_for_local_listener(proc, port):
                    return False
                command = [
                    "curl", "--silent", "--show-error", "--noproxy", "",
                    "--proxy", f"socks5h://127.0.0.1:{port}",
                    "--connect-timeout", "5", "--max-time", str(timeout),
                    "--output", os.devnull, "--write-out", "%{http_code}",
                    "--retry", "0", TEST_URL,
                ]
                try:
                    result = subprocess.run(
                        command, capture_output=True, timeout=timeout + 4, check=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    return False
                return result.returncode == 0 and result.stdout.strip() == b"204"
            finally:
                # The direct child is the Core, not a sudo/netns wrapper.
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                        proc.wait(timeout=3)
                    except (OSError, subprocess.TimeoutExpired):
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except OSError:
                            pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)


def run_live(core: str, max_nodes: int, timeout: int) -> int:
    url = subscription_from_environment()
    raw = download_subscription(url)
    parsed = parse_config_with_core(raw, core)
    inventory = endpoints_from_config(parsed)
    counts = collections.Counter(entry["protocol"] for entry in inventory)
    # Protocol names are fixed by parser; never print user-supplied tags.
    print("Subscription accepted by Hiddify Core", flush=True)
    print("Endpoints:", len(inventory), "Protocols:", ", ".join(
        f"{name}={count}" for name, count in sorted(counts.items())
        if name in {"vless", "vmess", "trojan", "shadowsocks", "hysteria2", "tuic"}
    ), flush=True)
    candidates = select_candidates(parsed, max_nodes)
    succeeded = 0
    for i, (tun, transport) in enumerate(candidates, 1):
        protocol = tun["outbounds"][0]["type"]
        print(f"Node {i}/{len(candidates)} {protocol}/{transport}: ", end="", flush=True)
        try:
            ok = probe_one(core, tun, timeout=timeout)
        except Exception:
            # Do not log exceptions from Core: they can include secret config.
            ok = False
        print("PASS (HTTPS 204 through SOCKS5h)" if ok else "FAIL (no verified HTTPS 204)", flush=True)
        succeeded += bool(ok)
    print(f"RESULT {succeeded}/{len(candidates)} nodes verified over HTTPS", flush=True)
    print("No changes to UniFi, host routes, kernel WireGuard or PBR.", flush=True)
    # Partial failures are reported prominently but do not hide working nodes.
    return 0 if succeeded else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Live, secret-safe Hiddify proxy smoke test")
    parser.add_argument("--core", required=True, help="Local Hiddify Core executable")
    parser.add_argument("--max-nodes", type=int, default=5)
    parser.add_argument("--timeout", type=int, default=12)
    args = parser.parse_args()
    try:
        return run_live(args.core, args.max_nodes, args.timeout)
    except (LiveTestError, SubscriptionError, EngineConfigError) as exc:
        # Only sanitized messages (not underlying exceptions) are shown.
        print("Live test could not proceed:", str(exc), file=sys.stderr)
        return 2
    except Exception:
        print("Live test could not proceed due to an internal test error", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
