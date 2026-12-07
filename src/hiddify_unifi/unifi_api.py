"""Restricted, local-only UniFi Network API adapter.

Use ONLY with an already authenticated UniFi admin identity from a trusted
local panel. Never accept X-UserId / X-UserRole from anonymous HTTP requests,
CLI flags, subscription data or other untrusted sources.

This adapter has deliberately NO generic URL/path request surface.
"""
from __future__ import annotations

import http.client
import json
import re
import secrets


NETWORK_PATH = "/api/s/default/rest/networkconf"
ROUTE_PATH = "/v2/api/site/default/trafficroutes"
# Network 10 uses Mongo ObjectIds; Network 11 also returns UUIDs. Keep
# identifiers strict because verified IDs are also used in DELETE paths.
_OBJECT_ID = re.compile(
    r"(?:[a-fA-F0-9]{24}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})\Z"
)
_ADMIN_ROLES = frozenset({"owner", "super_admin", "admin"})
MAX_RESPONSE = 4 * 1024 * 1024


class UniFiAPIError(ValueError):
    """Sanitized API error: responses may contain configuration secrets."""


class UniFiRejectedError(UniFiAPIError):
    """An explicit rejection, distinguishable from a lost write response.

    Callers still reconcile native identity before cleaning up local state.
    A timeout, server error or malformed response never carries this flag.
    """

    request_rejected = True


def valid_object_id(value: object) -> bool:
    """Accept only the two UniFi identifier formats, without normalizing IDs."""
    return isinstance(value, str) and _OBJECT_ID.fullmatch(value) is not None


def object_id(value: object) -> str:
    if not valid_object_id(value):
        raise UniFiAPIError("Invalid UniFi object identifier")
    return value


def extract_list(value: object, source: str) -> list:
    """UniFi v1 returns {data:[...]}; v2 often returns a bare list."""
    if isinstance(value, dict):
        meta = value.get("meta")
        if meta is not None and not isinstance(meta, dict):
            raise UniFiAPIError("Unexpected UniFi response metadata")
        if isinstance(meta, dict) and meta.get("rc") == "error":
            raise UniFiAPIError("UniFi rejected the read")
        value = value.get("data")
    if not isinstance(value, list) or len(value) > 5000 or any(
            not isinstance(item, dict) for item in value):
        raise UniFiAPIError("Unexpected UniFi " + source + " response")
    return value


def extract_created(value: object, source: str) -> dict:
    if isinstance(value, dict) and "data" in value:
        meta = value.get("meta")
        if meta is not None and not isinstance(meta, dict):
            raise UniFiAPIError("Unexpected UniFi response metadata")
        if isinstance(meta, dict) and meta.get("rc") == "error":
            raise UniFiAPIError("UniFi rejected the operation")
        value = value["data"]
    if isinstance(value, list):
        if len(value) != 1:
            raise UniFiAPIError("Unexpected UniFi " + source + " creation response")
        value = value[0]
    if not isinstance(value, dict):
        raise UniFiAPIError("Unexpected UniFi " + source + " creation response")
    object_id(value.get("_id"))
    return value


def validate_disabled_payload(resource: str, payload: dict) -> None:
    """Second line of defense: even adapter misuse cannot enable traffic."""
    if not isinstance(payload, dict) or payload.get("enabled") is not False:
        raise UniFiAPIError("UniFi pilot requires a disabled configuration")
    if resource == "networks":
        filename = payload.get("wireguard_client_configuration_filename")
        config = payload.get("wireguard_client_configuration_file")
        if (payload.get("purpose") != "vpn-client"
                or payload.get("vpn_type") != "wireguard-client"
                or payload.get("wireguard_client_mode") != "file"
                or not isinstance(filename, str)
                or not re.fullmatch(r"hiddify-unifi-[1-4]\.conf", filename)
                or not isinstance(config, str) or not 1 <= len(config) <= 65536):
            raise UniFiAPIError("Only disabled owned native WireGuard clients may be created")
    elif resource == "routes":
        marker = payload.get("description")
        targets = payload.get("target_devices")
        if (not isinstance(marker, str)
                or not re.fullmatch(r"hiddify-unifi-s[1-4]-pbr", marker)
                or payload.get("kill_switch_enabled") is not True
                or payload.get("matching_target") != "INTERNET"
                or not isinstance(targets, list) or len(targets) != 1):
            raise UniFiAPIError("Only disabled, kill-switched targeted PBR may be created")
        try:
            object_id(payload.get("network_id"))
        except UniFiAPIError as exc:
            raise UniFiAPIError("Invalid native VPN target identifier") from exc
        target = targets[0]
        if not isinstance(target, dict) or target.get("type") not in ("NETWORK", "CLIENT"):
            raise UniFiAPIError("PBR requires exactly one explicit LAN or client")
        if target["type"] == "NETWORK":
            object_id(target.get("network_id"))
        elif (not isinstance(target.get("client_mac"), str)
              or not re.fullmatch(r"[a-fA-F0-9]{2}(:[a-fA-F0-9]{2}){5}",
                                  target["client_mac"])):
            raise UniFiAPIError("Invalid explicit PBR client")
    else:
        raise UniFiAPIError("Unsupported local UniFi pilot resource")


class LocalUniFiAPI:
    """Local network backend adapter. Caller must supply a VERIFIED admin identity.

    The default constructor has no account; it refuses use until the caller
    proves the actual browser session on the host's trusted panel.
    """

    def __init__(self, owner: dict):
        if not isinstance(owner, dict):
            raise UniFiAPIError("Verified UniFi administrator identity required")
        user_id, role = owner.get("id"), owner.get("role")
        if (not isinstance(user_id, str)
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", user_id)
                or role not in _ADMIN_ROLES):
            raise UniFiAPIError("Verified UniFi administrator identity required")
        self.__owner_id, self.__role = user_id, role
        self.read_timeout = 30

    def _request(self, method: str, resource: str, body: dict | None = None,
                 identifier: str | None = None) -> object:
        allowed = {
            ("GET", "networks"), ("GET", "routes"),
            ("POST", "networks"), ("POST", "routes"),
            ("PUT", "networks"),
            ("DELETE", "networks"), ("DELETE", "routes"),
        }
        if (method, resource) not in allowed:
            raise UniFiAPIError("Unsupported UniFi API operation")
        base = NETWORK_PATH if resource == "networks" else ROUTE_PATH
        if identifier is not None:
            if method not in ("DELETE", "PUT"):
                raise UniFiAPIError("Unexpected UniFi API identifier")
            path = base + "/" + object_id(identifier)
        else:
            if method in ("DELETE", "PUT"):
                raise UniFiAPIError("Update or delete requires verified object identity")
            path = base
        if (method in ("POST", "PUT")) != (body is not None) or (
                body is not None and not isinstance(body, dict)):
            raise UniFiAPIError("Invalid UniFi request payload")
        csrf = secrets.token_hex(24)
        headers = {
            "Content-Type": "application/json",
            "X-UserId": self.__owner_id,
            "X-UserRole": self.__role,
            "X-Expected-Csrf-Token": csrf,
            "X-Provided-Csrf-Token": csrf,
        }
        client = http.client.HTTPConnection("127.0.0.1", 8081,
                                            timeout=self.read_timeout if method == "GET" else 30)
        try:
            client.request(method, path, None if body is None else json.dumps(body),
                           headers)
            response = client.getresponse()
            raw = response.read(MAX_RESPONSE + 1)
            if response.status in (400, 401, 403, 404, 409, 422):
                raise UniFiRejectedError("UniFi rejected the request (HTTP " + str(response.status) + ")")
            if response.status >= 300 or len(raw) > MAX_RESPONSE:
                raise UniFiAPIError("UniFi rejected the request; check local console")
            if not raw:
                if method == "DELETE":
                    return {}
                raise UniFiAPIError("UniFi returned an empty response")
            try:
                parsed = json.loads(raw)
            except ValueError as exc:
                raise UniFiAPIError("UniFi returned malformed JSON") from exc
            if (isinstance(parsed, dict) and isinstance(parsed.get("meta"), dict)
                    and parsed["meta"].get("rc") == "error"):
                raise UniFiAPIError("UniFi rejected the operation")
            return parsed
        except (OSError, http.client.HTTPException) as exc:
            raise UniFiAPIError("Could not reach local UniFi Network backend") from exc
        finally:
            client.close()

    def networks(self) -> list[dict]:
        return extract_list(self._request("GET", "networks"), "network")

    def routes(self) -> list[dict]:
        return extract_list(self._request("GET", "routes"), "traffic route")

    def create_network(self, payload: dict) -> dict:
        validate_disabled_payload("networks", payload)
        return extract_created(self._request("POST", "networks", payload), "network")

    def create_route(self, payload: dict) -> dict:
        validate_disabled_payload("routes", payload)
        return extract_created(self._request("POST", "routes", payload), "traffic route")

    def create_managed_network(self, payload: dict) -> dict:
        """Create a connection after its manager has saved its exact WG identity.

        Kept separate from the legacy disabled-only pilot API. This method has
        no policy, route, WAN, or arbitrary configuration update surface.
        """
        if not isinstance(payload, dict) or type(payload.get("enabled")) is not bool:
            raise UniFiRejectedError("A native connection needs an explicit enabled state")
        allowed = {"name", "enabled", "purpose", "vpn_type", "wireguard_client_mode",
                   "wireguard_client_configuration_file",
                   "wireguard_client_configuration_filename", "interface_mtu_enabled",
                   "interface_mtu", "mss_clamp", "mss_clamp_ipv6"}
        if set(payload) - allowed:
            raise UniFiRejectedError("Unexpected managed VPN configuration fields")
        name = payload.get("name")
        if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 64
                or any(ord(char) < 32 or ord(char) == 127 for char in name)):
            raise UniFiRejectedError("Enter a valid VPN connection name")
        try:
            validate_disabled_payload("networks", {**payload, "enabled": False})
        except UniFiAPIError as error:
            raise UniFiRejectedError(str(error)) from error
        if (payload.get("interface_mtu_enabled") is not True
                or payload.get("interface_mtu") != 1280
                or payload.get("mss_clamp") != "auto"
                or payload.get("mss_clamp_ipv6") != "auto"):
            raise UniFiRejectedError("Managed VPN requires its supported MTU settings")
        return extract_created(self._request("POST", "networks", payload), "network")

    def update_managed_network(self, identifier: str, name: str, enabled: bool) -> dict:
        """Change only the display name and enabled flag of a verified profile.

        The connection manager must verify ownership from the complete local
        WireGuard identity immediately before calling this method.
        """
        identifier = object_id(identifier)
        if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 64
                or any(ord(char) < 32 or ord(char) == 127 for char in name)
                or type(enabled) is not bool):
            raise UniFiAPIError("Invalid managed VPN settings")
        return extract_created(self._request(
            "PUT", "networks", {"_id": identifier, "name": name, "enabled": enabled},
            identifier=identifier), "network")

    def delete_network(self, identifier: str) -> None:
        self._request("DELETE", "networks", identifier=object_id(identifier))

    def delete_route(self, identifier: str) -> None:
        self._request("DELETE", "routes", identifier=object_id(identifier))

