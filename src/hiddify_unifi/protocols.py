"""Protocol boundary for the bundled pure-Go Hiddify Core, not a name promise.

The pinned Core registers these ordinary proxy outbounds without optional
external executables. QUIC is compiled in; Naive/cronet is not. ShadowTLS is
only useful here as the transport of an explicitly linked Shadowsocks proxy.
Remote endpoint types require separate lifecycle handling and stay visible as
unsupported candidates. Individual server options still need a real probe.
"""
from __future__ import annotations

PROXY_TYPES = frozenset({
    "vless", "vmess", "trojan", "shadowsocks", "hysteria", "hysteria2",
    "tuic", "mieru", "http", "socks", "ssh", "anytls", "snell",
})

# Only fixed public values leave a parsed config. Never use a tag, address,
# arbitrary nested string or the presence of xray_fragment as a transport.
TRANSPORT_TYPES = frozenset({
    "tcp", "udp", "http", "ws", "quic", "grpc", "httpupgrade", "xhttp",
    "raw", "kcp", "mkcp", "xdrive", "shadowtls", "default", "unknown",
})
SECURITY_TYPES = frozenset({"none", "tls", "reality", "unknown"})

UNSAFE_DIALER_FIELDS = frozenset({
    "bind_interface", "routing_mark", "inet4_bind_address", "inet6_bind_address",
    "netns", "protect_path", "network_strategy", "network_type", "fallback_network_type",
    "domain_resolver",
})
LOCAL_FILE_FIELDS = frozenset({"private_key_path", "certificate_path", "key_path"})


def _nested_field(value, names):
    if isinstance(value, dict):
        return any((key in names and child not in (None, "", [], {}))
                   or _nested_field(child, names) for key, child in value.items())
    if isinstance(value, list):
        return any(_nested_field(child, names) for child in value)
    return False


def configuration_reason(entry, outbounds, *, source="outbounds"):
    """Return a stable public reason, without including addresses or secrets."""
    if source != "outbounds":
        return "unsupported-endpoint"
    protocol = entry.get("type")
    if protocol not in PROXY_TYPES:
        return ("core-not-included" if protocol == "naive" else
                "transport-only" if protocol == "shadowtls" else "unsupported-protocol")
    if _nested_field(entry, UNSAFE_DIALER_FIELDS | LOCAL_FILE_FIELDS):
        return "unsupported-configuration"
    without_detour = {key: value for key, value in entry.items() if key != "detour"}
    if _nested_field(without_detour, {"detour"}):
        return "unsupported-chain"
    detour = entry.get("detour")
    if not detour:
        return ""
    # The Manager's ShadowTLS preset is exactly one Shadowsocks payload over
    # one ShadowTLS transport. Never copy a selector, direct fallback, another
    # proxy chain, an ambiguous tag, or a nested detour from a subscription.
    if protocol != "shadowsocks" or not isinstance(detour, str):
        return "unsupported-chain"
    linked = [item for item in outbounds if isinstance(item, dict) and item.get("tag") == detour]
    if (len(linked) != 1 or linked[0] is entry or linked[0].get("type") != "shadowtls"
            or _nested_field(linked[0], {"detour"} | UNSAFE_DIALER_FIELDS | LOCAL_FILE_FIELDS)):
        return "unsupported-chain"
    return ""


def metadata_reason(entry):
    """Older saved inventories need no rewrite to reject unavailable protocols."""
    protocol = entry.get("protocol")
    if entry.get("source", "outbounds") != "outbounds":
        return "unsupported-endpoint"
    if protocol not in PROXY_TYPES:
        return ("core-not-included" if protocol == "naive" else
                "transport-only" if protocol == "shadowtls" else "unsupported-protocol")
    reason = entry.get("reason", "")
    return reason if reason in {"unsupported-configuration", "unsupported-chain"} else ""


def public_connection_metadata(entry):
    """Keep only validated metadata enums, including for older saved records."""
    if not isinstance(entry, dict):
        return {"transport": "unknown", "security": "unknown"}
    transport, security = entry.get("transport"), entry.get("security")
    return {
        "transport": transport if isinstance(transport, str) and transport in TRANSPORT_TYPES else "unknown",
        "security": security if isinstance(security, str) and security in SECURITY_TYPES else "unknown",
    }


def connection_metadata(entry, outbounds=()):
    """Read transport and outer TLS from the actual selected Core options.

    VLESS, VMess and Trojan use TCP without a V2Ray transport. For protocols
    whose own transport differs, absence is labelled ``default``. This field
    does not claim that a server supports UDP or that a live probe succeeded.
    """
    if not isinstance(entry, dict):
        return public_connection_metadata(None)
    protocol = entry.get("type")
    transport = entry.get("transport")
    if transport is None:
        kind = "tcp" if protocol in {"vless", "vmess", "trojan"} else "default"
    elif isinstance(transport, dict):
        kind = transport.get("type")
    else:
        kind = "unknown"
    tls_entry = entry
    if (protocol == "shadowsocks" and entry.get("detour")
            and not configuration_reason(entry, outbounds)):
        tls_entry = next(item for item in outbounds
                         if isinstance(item, dict) and item.get("tag") == entry["detour"])
        kind = "shadowtls"
    tls = tls_entry.get("tls")
    if tls is None:
        security = "none"
    elif not isinstance(tls, dict):
        security = "unknown"
    elif tls.get("enabled") is True:
        reality = tls.get("reality")
        security = "reality" if isinstance(reality, dict) and reality.get("enabled") is True else "tls"
    elif tls.get("enabled") is None or tls.get("enabled") is False:
        security = "none"
    else:
        security = "unknown"
    return public_connection_metadata({"transport": kind, "security": security})
