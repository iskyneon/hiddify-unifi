"""Live functional test of the actual on-gateway Core control logic on ARM64 CI.

Uses the private subscription from Actions Secret and a disposable runner.
Never logs subscription URLs, remote hostnames, keys, Core stderr or raw config.
"""
from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
from types import SimpleNamespace

from hiddify_unifi.client_runtime import TestClient, ClientError
from hiddify_unifi.live_test import subscription_from_environment


class LocalService:
    def __init__(self, binary: str):
        self.binary = binary
        self.proc = None
        self.config = None
    def __call__(self, *argv, timeout=18):
        if argv[:3] == ("systemctl", "is-active", "--quiet"):
            return SimpleNamespace(returncode=0 if self.proc and self.proc.poll() is None else 3)
        if argv[:2] == ("systemctl", "reset-failed"):
            return SimpleNamespace(returncode=0)
        if argv[:2] == ("systemctl", "show"):
            running = bool(self.proc and self.proc.poll() is None)
            state = "active" if running else "inactive"
            return SimpleNamespace(returncode=0, stdout=(
                "ActiveState=" + state + "\nResult=success\nExecMainStatus=0\n"
            ).encode())
        if argv[:2] == ("systemctl", "start"):
            self.proc = subprocess.Popen(
                [self.binary, "srun", "-c", str(self.config)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True,
            )
            return SimpleNamespace(returncode=0)
        if argv[:2] == ("systemctl", "stop"):
            self.close()
            return SimpleNamespace(returncode=0)
        if argv[:2] == ("systemctl", "disable"):
            return SimpleNamespace(returncode=0)
        raise AssertionError("Unexpected local service command")
    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=4)


def main():
    core = os.environ.get("HIDDIFY_CORE_BIN", "")
    if not core or not os.path.isfile(core):
        raise SystemExit("Verified ARM64 Core is unavailable")
    url = subscription_from_environment()
    with tempfile.TemporaryDirectory(prefix="hiddify-test-client-") as root:
        runner = LocalService(core)
        controller = TestClient(root, core=core, runner=runner)
        runner.config = controller.config
        try:
            item = controller.add("real-test", url)
            print("PASS: real subscription imported and parsed privately")
            endpoints = controller.endpoints("real-test")
            if not endpoints:
                raise RuntimeError("No compatible endpoints in live subscription")
            print("PASS: endpoint selection populated from real subscription")
            for endpoint in endpoints[:8]:
                if endpoint["protocol"] != "vless":
                    continue
                try:
                    state = controller.start("real-test", endpoint["id"])
                    if state["state"] != "connected":
                        raise RuntimeError("Core local proxy never started")
                    print("PASS: Core started with exactly one endpoint on loopback")
                    outcome = controller.test()
                    if not outcome["ok"]:
                        raise RuntimeError("HTTPS 204 failed through selected real proxy")
                    print("PASS: real HTTPS 204 through managed Hiddify Core")
                    result = controller.stop()
                    if result["state"] != "stopped":
                        raise RuntimeError("Core did not stop")
                    print("PASS: Core stopped on request")
                    return
                except (ClientError, RuntimeError):
                    runner.close()
                    continue
            raise RuntimeError("None of the sampled real endpoints passed the managed-client test")
        finally:
            runner.close()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Never leak secret strings from library errors into public CI logs.
        raise SystemExit("Functional real-subscription client smoke test failed (details hidden)")
