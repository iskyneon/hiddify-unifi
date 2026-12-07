"""Independent, reversible nginx location composer.

Preserves Amnezia UniFi's entire AWG-NATIVE block and vendor-generated
settings. Uses the SAME advisory lock as AWG maintain.py to avoid concurrent
updates. This does not touch portal JS/HTML or gateway networking.
"""
from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import re
import subprocess
import tempfile

NGINX = Path("/data/unifi-core/config/http/shared-runnable-network.conf")
TEMPLATE = Path("/opt/hiddify-unifi/deploy/hiddify-unifi-nginx.conf")
LOCK = Path("/run/awg-native-ui.lock")
BEGIN = "# HIDDIFY-NATIVE-BEGIN"
END = "# HIDDIFY-NATIVE-END"
MARKER_RE = re.compile(r"(?:\n)?# HIDDIFY-NATIVE-BEGIN\n.*?# HIDDIFY-NATIVE-END\n?", re.S)


class RouteError(ValueError):
    """Sanitized nginx integration error."""


def compose(content: str, template: str, remove: bool = False) -> str:
    """Return exact modified text, changing only Hiddify's own nginx block."""
    if (content.count(BEGIN) != content.count(END)
            or content.count(BEGIN) > 1):
        raise RouteError("Hiddify nginx route markers are corrupted or duplicated")
    if template.count(BEGIN) != 1 or template.count(END) != 1:
        raise RouteError("Invalid owned Hiddify nginx route template")
    fragment = MARKER_RE.search(template)
    if not fragment:
        raise RouteError("Missing complete Hiddify nginx route template")
    block = fragment.group(0).strip("\n") + "\n"
    if not all(token in block for token in (
            "include /usr/share/unifi-core/http/auth.conf;",
            "location /proxy/network/hiddify-native/api/",
            "location = /proxy/network/hiddify-native/ui",
            "unix:/run/hiddify-unifi-panel/admin.sock:")):
        raise RouteError("The Hiddify nginx route does not have the required authentication")
    original_awg = re.findall(r"# AWG-NATIVE-BEGIN.*?# AWG-NATIVE-END", content, re.S)
    if content.count(BEGIN):
        match = MARKER_RE.search(content)
        if not match:
            raise RouteError("Hiddify nginx route block is incomplete")
        result = content[:match.start()] + ("" if remove else "\n" + block) + content[match.end():]
    else:
        result = content if remove else content + "\n" + block
    if re.findall(r"# AWG-NATIVE-BEGIN.*?# AWG-NATIVE-END", result, re.S) != original_awg:
        raise RouteError("Existing Amnezia UniFi nginx configuration changed unexpectedly")
    return result


def _write(path: Path, content: str) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".hiddify-", dir=path.parent)
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _nginx_check() -> bool:
    try:
        return subprocess.run(["nginx", "-t"], timeout=15, check=False,
                              capture_output=True).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def reconcile(config: Path = NGINX, template: Path = TEMPLATE,
              *, remove: bool = False, dry_run: bool = False) -> dict:
    if config.is_symlink() or not config.is_file():
        raise RouteError("UniFi-generated nginx configuration is not available")
    if template.is_symlink() or not template.is_file():
        raise RouteError("Owned Hiddify nginx route template is unavailable")
    if not dry_run and os.geteuid() != 0:
        raise RouteError("Root privileges required for nginx configuration changes")
    if not dry_run and not remove and not _nginx_check():
        raise RouteError("Existing nginx configuration fails validation; no changes made")
    if dry_run:
        before = config.read_text(encoding="utf-8")
        after = compose(before, template.read_text(encoding="utf-8"), remove)
        return {"changed": False, "would_change": before != after,
                "read_only_panel": not remove}
    # Shared advisory lock prevents racing AWG's independent maintain service.
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = config.read_text(encoding="utf-8")
        after = compose(before, template.read_text(encoding="utf-8"), remove)
        if before == after:
            return {"changed": False, "read_only_panel": not remove}
        if dry_run:
            return {"changed": False, "would_change": True,
                    "read_only_panel": not remove}
        _write(config, after)
        if not _nginx_check():
            _write(config, before)
            raise RouteError("nginx rejected the Hiddify route; original configuration restored")
        try:
            subprocess.run(["systemctl", "reload", "nginx"], timeout=15,
                           check=True, capture_output=True)
        except (OSError, subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
            _write(config, before)
            subprocess.run(["systemctl", "reload", "nginx"], timeout=15,
                           check=False, capture_output=True)
            raise RouteError("nginx reload failed; original configuration restored") from exc
        return {"changed": True, "read_only_panel": not remove}


def main():
    parser = argparse.ArgumentParser(description="Maintain separate Hiddify nginx routes")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="Read-only route inspection")
    action.add_argument("--sync", action="store_true", help="Reconcile only our nginx block")
    action.add_argument("--remove", action="store_true", help="Remove only our nginx block")
    args = parser.parse_args()
    try:
        result = reconcile(remove=args.remove, dry_run=args.check)
        print(result)
    except (OSError, ValueError):
        raise SystemExit("Hiddify nginx reconciliation failed; check local system logs")


if __name__ == "__main__":
    main()
