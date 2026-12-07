import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from hiddify_unifi.https_probe import (DEFAULT_HEALTH_URL, ProbeError, probe_https,
                                     run_capture)


class HTTPSProbeTests(unittest.TestCase):
    def test_https_status_and_median_ttfb_do_not_depend_on_public_ip(self):
        samples = iter([b"ip=8.8.8.8\n__HIDDIFY_PROBE__=200,0.030\n",
                        b"ordinary response\n__HIDDIFY_PROBE__=204,0.010\n",
                        b"ip=not-an-address\n__HIDDIFY_PROBE__=200,0.020\n"])
        calls = []

        def runner(argv, **kwargs):
            calls.append((argv, kwargs))
            return subprocess.CompletedProcess(argv, 0, stdout=next(samples))

        with patch.dict(os.environ, {"HTTP_PROXY": "http://secret.invalid",
                                     "HTTPS_PROXY": "http://secret.invalid", "NO_PROXY": "*"}):
            result = probe_https(56001, samples=3, runner=runner, clock=lambda: 42)
        self.assertTrue(result["healthy"])
        self.assertEqual((result["success_count"], result["sample_count"], result["latency_ms"]), (3, 3, 20.0))
        self.assertEqual(result["public_ip"], "8.8.8.8")
        for argv, options in calls:
            self.assertEqual(argv[argv.index("--proxy") + 1], "socks5h://127.0.0.1:56001")
            self.assertEqual(argv[argv.index("--noproxy") + 1], "")
            self.assertEqual(argv[argv.index("--proto") + 1], "=https")
            self.assertNotIn("HTTPS_PROXY", options["env"])
            self.assertNotIn("NO_PROXY", options["env"])
        self.assertEqual(result["checked_at"], 42)

    def test_custom_204_discards_body_and_does_not_invent_public_ip(self):
        def runner(argv, **kwargs):
            self.assertEqual(argv[argv.index("--output") + 1], "/dev/null")
            return subprocess.CompletedProcess(argv, 0, stdout=b"\n__HIDDIFY_PROBE__=204,0.025\n")
        result = probe_https(56002, url="https://health.example/generate_204", runner=runner)
        self.assertTrue(result["healthy"])
        self.assertIsNone(result["public_ip"])

    def test_partial_failures_and_non_2xx_never_qualify_for_ranking(self):
        for status, code in ((302, 0), (500, 22), (200, 28), (200, 7)):
            with self.subTest(status=status, code=code):
                runner = lambda argv, **_: subprocess.CompletedProcess(
                    argv, code, stdout=("\n__HIDDIFY_PROBE__=" + str(status) + ",0.020\n").encode())
                self.assertFalse(probe_https(56001, runner=runner)["healthy"])
        replies = iter([(0, b"\n__HIDDIFY_PROBE__=200,0.010\n"),
                        (22, b"\n__HIDDIFY_PROBE__=500,0.020\n"),
                        (0, b"\n__HIDDIFY_PROBE__=200,0.030\n")])
        def runner(argv, **kwargs):
            code, output = next(replies)
            return subprocess.CompletedProcess(argv, code, stdout=output)
        result = probe_https(56001, samples=3, runner=runner)
        self.assertFalse(result["healthy"])
        self.assertEqual(result["success_count"], 2)
        self.assertEqual(result["latency_ms"], 20.0)

    def test_private_diagnostics_are_not_returned(self):
        runner = lambda argv, **_: subprocess.CompletedProcess(argv, 1, stdout=b"secret-url-and-key")
        result = probe_https(56001, runner=runner)
        self.assertFalse(result["healthy"])
        self.assertNotIn("secret", str(result))
        for value in ("nan", "inf", "-1", "99"):
            result = probe_https(56001, runner=lambda argv, **_: subprocess.CompletedProcess(
                argv, 0, stdout=("\n__HIDDIFY_PROBE__=200," + value + "\n").encode()))
            self.assertFalse(result["healthy"])

    def test_validation_prevents_unprotected_or_invalid_requests(self):
        for changes in ({"port": True}, {"port": 80}, {"url": "http://health.example/"},
                        {"url": "https://user:password@health.example/"}, {"url": DEFAULT_HEALTH_URL + "\n"},
                        {"timeout": float("inf")}, {"samples": 0}):
            with self.subTest(changes=list(changes)):
                with self.assertRaises(ProbeError):
                    probe_https(**{"port": 56001, **changes}, runner=lambda *_a, **_k: self.fail("No process expected"))

    def test_cancellation_reaps_the_actual_child_process(self):
        process = None
        cancelled = threading.Event()
        def popen(*args, **kwargs):
            nonlocal process
            process = subprocess.Popen(*args, **kwargs)
            cancelled.set()
            return process
        result = run_capture([sys.executable, "-c", "import time; time.sleep(60)"],
                             timeout=5, cancelled=cancelled.is_set, popen=popen)
        self.assertEqual(result["error_code"], "cancelled")
        self.assertIsNotNone(process.poll())

    def test_timeout_and_output_bound_reap_child_without_leaking_output(self):
        started = time.monotonic()
        result = run_capture([sys.executable, "-c", "import time; time.sleep(60)"], timeout=.15)
        self.assertEqual(result["error_code"], "timeout")
        self.assertLess(time.monotonic() - started, 3)
        result = run_capture([sys.executable, "-c", "print('private' * 10000)"],
                             timeout=2, maximum=100)
        self.assertEqual(result["error_code"], "response-too-large")
        self.assertEqual(result["stdout"], b"")


if __name__ == "__main__":
    unittest.main()
