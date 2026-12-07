#!/usr/bin/env python3
"""Keep the shared native policy controller identical in both shipped UIs.

UniFi embeds native-panel.js as one webpack module, so it cannot load a
separate module through the standalone page's script tags. The two assets
contain a generated copy of the same controller; edit policies-core.js and
run this command. CI and the package builder use --check.
"""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BEGIN = "// HIDDIFY_POLICIES_CORE_BEGIN"
END = "// HIDDIFY_POLICIES_CORE_END"


def sync(*, check: bool = False) -> None:
    core = (ROOT / "web/policies-core.js").read_text(encoding="utf-8").rstrip("\n")
    if not core or BEGIN in core or END in core:
        raise ValueError("Invalid shared policy controller source")
    replacement = BEGIN + "\n" + core + "\n" + END
    stale = []
    for name in ("native-panel.js", "app.js"):
        path = ROOT / "web" / name
        original = path.read_text(encoding="utf-8")
        if original.count(BEGIN) != 1 or original.count(END) != 1:
            raise ValueError("Missing or duplicate policy controller markers: " + name)
        start, end = original.index(BEGIN), original.index(END) + len(END)
        if end <= start:
            raise ValueError("Reversed policy controller markers: " + name)
        updated = original[:start] + replacement + original[end:]
        if updated != original:
            stale.append(name)
            if not check:
                path.write_text(updated, encoding="utf-8")
    if check and stale:
        raise ValueError("Run python3 scripts/sync_policy_core.py to update: " + ", ".join(stale))
    print("Shared policy controller is identical in native and standalone panels")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Reject stale generated assets without changing files")
    args = parser.parse_args()
    try:
        sync(check=args.check)
    except (OSError, UnicodeError, ValueError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
