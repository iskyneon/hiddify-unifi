"""Read-only gateway diagnostics and private subscription administration."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from . import __version__
from .subscriptions import SubscriptionError, SubscriptionStore
from .namespace import Namespace, NamespaceError
from .native import query_native_clients, NativeInventoryError
from .engine import EngineConfigError, stage_engine_config, slot_spec
from .routing import RouteGuard, RouteGuardError
from .bridge import BridgeError, stage_bridge
from .binding import BindingError, check_binding
from .client_runtime import ClientError
from .connections import ConnectionError


def doctor(core: str) -> dict:
    components = {tool: shutil.which(tool) is not None
                  for tool in ("ip", "wg", "systemctl", "ubios-udapi-client")}
    core_path = shutil.which(core) if "/" not in core else (core if Path(core).is_file() else None)
    core_version = None
    if core_path:
        try:
            result = subprocess.run([core, "version"], capture_output=True, text=True, timeout=8)
            if result.returncode == 0:
                core_version = result.stdout.splitlines()[0][:160]
        except (OSError, subprocess.TimeoutExpired, IndexError):
            pass
    return {
        "project_version": __version__,
        "arch": platform.machine(),
        "platform": platform.system(),
        "core_present": bool(core_path),
        "core_version": core_version,
        "commands": components,
        "amnezia_unifi_installed": Path("/data/awg-native").exists(),
        "changes_made": False,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hiddify-unifi",
                                     description="Experimental UniFi subscription control plane (no VPN installation)")
    parser.add_argument("--home", default=os.environ.get("HIDDIFY_UNIFI_HOME", "/data/hiddify-native"))
    parser.add_argument("--core", default=os.environ.get("HIDDIFY_UNIFI_CORE", "/data/hiddify-native/bin/hiddify-core"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Read-only gateway checks")
    subscription = sub.add_parser("subscription", help="Manage local subscription data")
    actions = subscription.add_subparsers(dest="action", required=True)
    add = actions.add_parser("add", help="Fetch and validate a subscription before storing it")
    add.add_argument("alias")
    url_args = add.add_mutually_exclusive_group(required=True)
    url_args.add_argument("--url-file", help="Path containing HTTPS URL (recommended)")
    url_args.add_argument("--url", help="HTTPS URL; WARNING: visible in shell history and process list")
    refresh = actions.add_parser("refresh", help="Refresh atomically, retaining last good data on failure")
    refresh.add_argument("alias")
    show = actions.add_parser("show", help="Show endpoints, but not secrets or URL")
    show.add_argument("alias")
    remove = actions.add_parser("remove", help="Delete saved subscription")
    remove.add_argument("alias")
    actions.add_parser("list", help="List subscriptions without URLs or credentials")
    engine = sub.add_parser("engine", help="Stage private single-endpoint TUN config; does not launch VPN")
    ep = engine.add_subparsers(dest="action", required=True)
    spec = ep.add_parser("slot", help="Show reserved interface names/addresses")
    spec.add_argument("slot", type=int, choices=range(1, 5))
    render = ep.add_parser("render", help="Validate and stage configuration offline")
    render.add_argument("alias")
    render.add_argument("endpoint_id")
    render.add_argument("slot", type=int, choices=range(1, 5))
    render.add_argument("--replace", action="store_true")
    native = sub.add_parser("native", help="Read-only UniFi VPN client inventory")
    native_actions = native.add_subparsers(dest="action", required=True)
    native_actions.add_parser("inspect")
    bind = native_actions.add_parser("verify", help="Compare native UniFi cryptographic identity, read-only")
    bind.add_argument("slot", type=int, choices=range(1, 5))
    bridge = sub.add_parser("bridge", help="Stage local UniFi WireGuard client config offline")
    ba = bridge.add_subparsers(dest="action", required=True)
    bs = ba.add_parser("render")
    bs.add_argument("slot", type=int, choices=range(1, 5))
    bs.add_argument("--replace", action="store_true")
    guard = sub.add_parser("guard", help="Namespace-only fail-closed ingress policy")
    ga = guard.add_subparsers(dest="action", required=True)
    for action in ("plan", "status", "arm"):
        item = ga.add_parser(action)
        item.add_argument("slot", type=int, choices=range(1, 5))
        if action == "arm":
            item.add_argument("--confirm-experimental", action="store_true")
    network = sub.add_parser("namespace", help="Isolated namespace prototype; no VPN route")
    ns = network.add_subparsers(dest="action", required=True)
    ns.add_parser("plan", help="Print changes without applying them")
    ns.add_parser("status", help="Read-only route inspection")
    prepare = ns.add_parser("prepare", help="Create a blocked namespace only")
    prepare.add_argument("--confirm-experimental", action="store_true")
    remove_ns = ns.add_parser("remove", help="Remove own empty namespace")
    remove_ns.add_argument("--confirm-experimental", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "doctor":
            result = doctor(args.core)
        elif args.command == "engine":
            if args.action == "slot":
                result = slot_spec(args.slot)
            else:
                result = stage_engine_config(args.home, args.alias, args.endpoint_id,
                                             args.slot, args.core, replace=args.replace)
        elif args.command == "native":
            if args.action == "verify":
                result = check_binding(args.home, args.slot)
            else:
                result = query_native_clients()
        elif args.command == "bridge":
            result = stage_bridge(args.home, args.slot, replace=args.replace)
        elif args.command == "guard":
            guard = RouteGuard(args.home)
            if args.action == "plan":
                result = guard.plan(args.slot)
            elif args.action == "status":
                result = guard.status(args.slot)
            else:
                result = guard.arm(args.slot, confirm=args.confirm_experimental)
        elif args.command == "namespace":
            ns = Namespace(args.home)
            if args.action == "plan":
                result = ns.plan()
            elif args.action == "status":
                result = ns.status()
            elif args.action == "prepare":
                result = ns.prepare(confirm=args.confirm_experimental)
            else:
                result = ns.remove(confirm=args.confirm_experimental)
        else:
            store = SubscriptionStore(args.home, core_binary=args.core)
            if args.action == "add":
                if args.url_file:
                    url = (sys.stdin.read() if args.url_file == "-" else
                           Path(args.url_file).read_text(encoding="utf-8")).strip()
                else:
                    print("Warning: --url exposes the subscription in shell history", file=sys.stderr)
                    url = args.url
                from .client_runtime import _lock
                with _lock(Path(args.home)):
                    result = store.add(args.alias, url)
            elif args.action == "refresh":
                from .client_runtime import _lock
                with _lock(Path(args.home)):
                    result = store.refresh(args.alias)
            elif args.action == "show":
                result = store.show(args.alias)
            elif args.action == "list":
                result = store.list()
            elif args.action == "remove":
                from .client_runtime import TestClient
                from .subscriptions import record_revision
                TestClient(args.home, core=args.core).delete_subscription(args.alias, record_revision(store.show(args.alias)))
                result = {"removed": args.alias}
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (SubscriptionError, NamespaceError, NativeInventoryError, EngineConfigError, RouteGuardError, BridgeError, BindingError, ClientError, ConnectionError, OSError) as exc:
        # Never print an upstream exception chain or the secret URL.
        if isinstance(exc, (SubscriptionError, NamespaceError, NativeInventoryError, EngineConfigError, RouteGuardError, BridgeError, BindingError, ClientError, ConnectionError)):
            print("Error: " + str(exc), file=sys.stderr)
        else:
            print("Error: Unable to access local configuration", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
