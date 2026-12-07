"""Bounded HTTPS checks through an explicit loopback SOCKS proxy.

The HTTP response and Core/curl diagnostics are never returned. A successful
HTTPS 2xx response establishes health independently of optional public-IP data.
"""
from __future__ import annotations

import ipaddress
import math
import os
from pathlib import Path
import signal
import statistics
import subprocess
import time
from urllib.parse import urlsplit

DEFAULT_HEALTH_URL = "https://1.1.1.1/cdn-cgi/trace"
MARKER = b"\n__HIDDIFY_PROBE__="
MAX_BODY = 65536


class ProbeError(ValueError):
    """Safe validation error; never include a URL or subprocess output."""


def clean_environment(directory: Path | None = None) -> dict:
    value = {"PATH": os.environ.get("PATH", "/usr/sbin:/usr/bin:/sbin:/bin"),
             "LANG": "C", "LC_ALL": "C"}
    if directory is not None:
        value.update(HOME=str(directory), TMPDIR=str(directory))
    return value


def stop_process(process) -> None:
    """Stop only a process/session created by this module or the scanner."""
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except (OSError, AttributeError):
        try:
            process.terminate()
        except OSError:
            pass
    try:
        process.wait(timeout=1)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        try:
            process.kill()
        except OSError:
            pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        # Core/curl receive a hard kill; a reaper may finish asynchronously.
        pass


def run_capture(argv, *, timeout, cancelled=None, maximum=MAX_BODY + 1024,
                cwd=None, popen=None) -> dict:
    """Capture bounded private output while polling cancellation."""
    process = None
    deadline = time.monotonic() + timeout
    try:
        if cancelled and cancelled():
            return {"returncode": None, "stdout": b"", "error_code": "cancelled"}
        process = (popen or subprocess.Popen)(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, cwd=cwd,
            env=clean_environment(Path(cwd) if cwd is not None else None),
            start_new_session=True,
        )
        while True:
            if cancelled and cancelled():
                return {"returncode": None, "stdout": b"", "error_code": "cancelled"}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"returncode": None, "stdout": b"", "error_code": "timeout"}
            try:
                output, _ = process.communicate(timeout=min(.1, remaining))
                if len(output) > maximum:
                    return {"returncode": process.returncode, "stdout": b"", "error_code": "response-too-large"}
                return {"returncode": process.returncode, "stdout": output, "error_code": None}
            except subprocess.TimeoutExpired as error:
                if error.output is not None and len(error.output) > maximum:
                    return {"returncode": None, "stdout": b"", "error_code": "response-too-large"}
    except (OSError, subprocess.SubprocessError):
        return {"returncode": None, "stdout": b"", "error_code": "process-unavailable"}
    finally:
        stop_process(process)
        if process is not None:
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()


def _validate(port, url, timeout, samples):
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ProbeError("Invalid local HTTPS probe port")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not .1 <= timeout <= 30:
        raise ProbeError("Invalid HTTPS probe timeout")
    if type(samples) is not int or not 1 <= samples <= 5:
        raise ProbeError("Invalid HTTPS probe sample count")
    try:
        if not isinstance(url, str) or not 1 <= len(url) <= 2048 or any(ord(char) < 33 for char in url):
            raise ValueError()
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.fragment or "\\" in url):
            raise ValueError()
        if parts.port is not None and not 1 <= parts.port <= 65535:
            raise ValueError()
    except (ValueError, TypeError):
        raise ProbeError("Use a valid HTTPS health-check URL") from None


def probe_https(port: int, *, url=DEFAULT_HEALTH_URL, timeout=8, samples=1,
                cancelled=None, runner=None, on_sample=None, clock=None) -> dict:
    """Measure median successful TTFB; all requested samples must pass.

    The optional runner preserves the existing runtime test seam. Production
    calls use cancellable child processes; no ambient proxy/no-proxy settings
    can bypass the explicitly selected local SOCKS endpoint.
    """
    _validate(port, url, timeout, samples)
    now = clock or time.time
    values, addresses, errors = [], [], []
    attempted = 0

    def summary():
        return {"healthy": len(values) == samples and attempted == samples,
                "success_count": len(values), "sample_count": attempted,
                "requested_samples": samples,
                "latency_ms": round(statistics.median(values), 1) if values else None,
                "public_ip": addresses[-1] if addresses else None,
                "checked_at": now(),
                "error_code": errors[-1] if errors else None}

    for _ in range(samples):
        if cancelled and cancelled():
            errors.append("cancelled")
            break
        attempted += 1
        argv = ["curl", "--silent", "--fail", "--proto", "=https",
                "--connect-timeout", str(min(3, timeout)), "--max-time", str(timeout),
                "--max-filesize", str(MAX_BODY),
                "--proxy", "socks5h://127.0.0.1:" + str(port), "--noproxy", "",
                "--write-out", "\n__HIDDIFY_PROBE__=%{http_code},%{time_starttransfer}\n"]
        if url != DEFAULT_HEALTH_URL:
            argv.extend(["--output", "/dev/null"])
        argv.append(url)
        if runner is None:
            result = run_capture(argv, timeout=timeout + .5, cancelled=cancelled)
        else:
            try:
                completed = runner(argv, capture_output=True, timeout=timeout + .5,
                                   check=False, env=clean_environment())
                output = completed.stdout.encode() if isinstance(completed.stdout, str) else completed.stdout
                result = {"returncode": completed.returncode, "stdout": output,
                          "error_code": "response-too-large" if len(output) > MAX_BODY + 1024 else None}
            except (OSError, subprocess.SubprocessError):
                result = {"returncode": None, "stdout": b"", "error_code": "process-unavailable"}
        error = result["error_code"]
        body = result["stdout"]
        if error is None:
            try:
                content, marker = body.rsplit(MARKER, 1)
                status, timing = marker.strip().decode("ascii").split(",")
                latency = float(timing) * 1000
                # Curl's size guard may intentionally stop a large 2xx body.
                # The verified HTTPS status and first-byte timing still count.
                if result["returncode"] not in (0, 63):
                    error = "timeout" if result["returncode"] == 28 else "https-failed"
                elif not status.isdigit() or not 200 <= int(status) < 300:
                    error = "http-status"
                elif not math.isfinite(latency) or not 0 <= latency <= (timeout + 1) * 1000:
                    error = "invalid-timing"
                else:
                    values.append(latency)
                    if url == DEFAULT_HEALTH_URL:
                        try:
                            address = next(line[3:] for line in content.decode("utf-8").splitlines()
                                           if line.startswith("ip="))
                            parsed = ipaddress.ip_address(address)
                            if parsed.is_global:
                                addresses.append(str(parsed))
                        except (ValueError, StopIteration, UnicodeError):
                            pass  # Public-IP parsing never decides health.
            except (ValueError, UnicodeError, AttributeError, TypeError):
                error = "invalid-response"
        if error:
            errors.append(error)
        if on_sample:
            on_sample(summary())
        if error == "cancelled":
            break
    return summary()
