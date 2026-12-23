"""Private, atomic subscription storage with validation by the upstream Hiddify CLI.

A subscription is not an active VPN connection. All secrets remain on disk with
0600 permissions. This module does not change networking or UniFi configuration.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .protocols import configuration_reason, connection_metadata

MAX_DOWNLOAD = 1024 * 1024
MAX_PARSE = 4 * 1024 * 1024
ALIAS_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}\Z")
# Manager's root and /auto routes select the client format from UA. Explicit
# /sub, /sub64 and /all.txt routes keep their share-link format regardless of UA.
# Generic "Hiddify..." receives share links; HiddifyNext receives the complete
# Core JSON (including protocols not expressible in that share-link subset).
# This is the bundled Core compatibility version, not our product version.
SUBSCRIPTION_USER_AGENT = "HiddifyNext/6.0.0 (Hiddify-UniFi; Linux arm64)"
NON_ENDPOINT_TYPES = frozenset({
    "direct", "block", "dns", "selector", "urltest", "fallback",
    "loadbalance", "logical", "reject", "reject-drop",
})


class SubscriptionError(ValueError):
    """Expected, user-safe error with no secret URL in its message."""


def check_alias(alias: str) -> str:
    if not isinstance(alias, str) or not ALIAS_PATTERN.fullmatch(alias):
        raise SubscriptionError("Alias must be 1-48 ASCII letters, digits, _ or -, starting with a letter or digit")
    return alias


def check_name(name: str) -> str:
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise SubscriptionError("Subscription name must contain 1-80 characters")
    return name.strip()


def record_revision(record: dict) -> str:
    """Existing registries acquire a deterministic revision without a rewrite."""
    token = record.get("revision")
    if isinstance(token, str) and re.fullmatch(r"[a-f0-9]{32}", token):
        return token
    original = {key: value for key, value in record.items() if key != "alias"}
    return hashlib.sha256(json.dumps(original, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def public_subscription(record: dict) -> dict:
    return {"alias": record["alias"], "name": record.get("name", record["alias"]),
            "count": record["count"], "updated_utc": record["updated_utc"],
            "updated": record["updated_utc"], "revision": record_revision(record)}


def check_url(url: str) -> str:
    if not isinstance(url, str) or not 1 <= len(url) <= 4096:
        raise SubscriptionError("Subscription URL has an invalid length")
    # urlsplit silently removes some control characters: check first.
    if any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise SubscriptionError("Subscription URL contains whitespace or control characters")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise SubscriptionError("Malformed subscription URL") from exc
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.fragment or port == 0):
        raise SubscriptionError("Use an HTTPS subscription URL without credentials or fragment")
    host = parts.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise SubscriptionError("Local subscription hosts are not allowed")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise SubscriptionError("Private and reserved IP subscriptions are not allowed")
    return url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SubscriptionError("Subscription redirects are not permitted")


def download_subscription(url: str) -> bytes:
    check_url(url)
    req = Request(url, headers={"User-Agent": SUBSCRIPTION_USER_AGENT,
                               "Accept": "application/json, text/plain;q=0.9"})
    try:
        with build_opener(NoRedirect()).open(req, timeout=15) as response:
            if response.status != 200:
                raise SubscriptionError("Subscription server returned an unsuccessful status")
            content = response.read(MAX_DOWNLOAD + 1)
    except SubscriptionError:
        raise
    except (OSError, URLError) as exc:
        raise SubscriptionError("Subscription download failed") from exc
    if not content or len(content) > MAX_DOWNLOAD:
        raise SubscriptionError("Subscription is empty or exceeds 1 MiB")
    return content


def endpoints_from_config(config: object) -> list[dict]:
    if not isinstance(config, dict) or not any(isinstance(config.get(key), list)
                                             for key in ("outbounds", "endpoints")):
        raise SubscriptionError("Core did not return a valid outbound configuration")
    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise SubscriptionError("Core did not return a valid outbound configuration")
    endpoints = []
    used = set()
    entries = [(entry, "outbounds") for entry in outbounds]
    if isinstance(config.get("endpoints"), list):
        entries.extend((entry, "endpoints") for entry in config["endpoints"])
    for entry, source in entries:
        if not isinstance(entry, dict):
            continue
        protocol = entry.get("type")
        tag = entry.get("tag")
        if (not isinstance(protocol, str) or not isinstance(tag, str)
                or protocol in NON_ENDPOINT_TYPES or not tag or len(tag) > 160
                or any(ord(char) < 32 or ord(char) == 127 for char in tag)):
            continue
        identity = hashlib.sha256((protocol + "\0" + tag).encode("utf-8")).hexdigest()[:16]
        if identity in used:
            continue
        used.add(identity)
        reason = configuration_reason(entry, outbounds, source=source)
        metadata = {"id": identity, "name": tag, "protocol": protocol,
                    **connection_metadata(entry, outbounds)}
        if source != "outbounds":
            metadata["source"] = source
        if reason:
            metadata["reason"] = reason
        endpoints.append(metadata)
    if not endpoints:
        raise SubscriptionError("No compatible proxy endpoints were found")
    return endpoints


def parse_config_with_core(content: bytes, core_binary: str) -> dict:
    """Parse input without writing its secrets to stdout or command arguments."""
    if not content or len(content) > MAX_PARSE:
        raise SubscriptionError("Subscription is empty or too large")
    # A local temporary file avoids passing subscription credentials in argv.
    with tempfile.TemporaryDirectory(prefix="hiddify-unifi-") as directory:
        path = Path(directory) / "subscription.txt"
        path.write_bytes(content)
        path.chmod(0o600)
        try:
            result = subprocess.run(
                [core_binary, "parse", str(path)], capture_output=True, timeout=45, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SubscriptionError("Hiddify Core parser unavailable or timed out") from exc
    if result.returncode:
        # Never surface upstream stderr: it can include server URLs or credentials.
        raise SubscriptionError("Hiddify Core rejected the subscription")
    if len(result.stdout) > MAX_PARSE:
        raise SubscriptionError("Parsed configuration exceeds 4 MiB")
    # Upstream CLI prints a diagnostic prefix for structured input. It is
    # not part of the JSON, and its parse command strips non-outbound fields.
    output = result.stdout.lstrip()
    for prefix in (b"Convert using singbox\n", b"Convert using clash\n",
                   b"Convert using xray json\n"):
        if output.startswith(prefix):
            output = output[len(prefix):]
            break
    try:
        config = json.loads(output)
    except (UnicodeError, ValueError) as exc:
        raise SubscriptionError("Hiddify Core returned invalid JSON") from exc
    if not isinstance(config, dict):
        raise SubscriptionError("Hiddify Core returned an invalid configuration")
    return config


def parse_with_core(content: bytes, core_binary: str) -> list[dict[str, str]]:
    if len(content) > MAX_DOWNLOAD:
        raise SubscriptionError("Subscription is too large")
    return endpoints_from_config(parse_config_with_core(content, core_binary))


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        # fsync the directory as well as the file: the renamed entry is the
        # commit point, and must survive an abrupt reboot.
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class SubscriptionStore:
    """Writers hold .client-control.lock; the registry is the atomic commit point.

    New URL/content pairs use a private generation suffix. A failed replacement
    cannot leave the old registry pointing at new, unverified subscription data.
    Legacy alias.sub/alias.url files remain readable and migrate on refresh.
    """

    def __init__(self, root: Path | str, core_binary: str = "hiddify-core",
                 fetcher=None, parser=None):
        self.root = Path(root) / "subscriptions"
        self.core_binary = core_binary
        self.fetcher = fetcher or download_subscription
        self.parser = parser or (lambda data: parse_with_core(data, self.core_binary))

    def _index(self) -> dict:
        path = self.root / "index.json"
        if not path.exists():
            return {"schema": 1, "items": {}}
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if (not isinstance(value, dict) or value.get("schema") != 1
                    or not isinstance(value.get("items"), dict)):
                raise ValueError()
            return value
        except (OSError, ValueError) as exc:
            raise SubscriptionError("Subscription registry is invalid") from exc

    def _files(self, alias: str, record: dict | None = None) -> tuple[Path, Path]:
        check_alias(alias)
        generation = (record or {}).get("storage_revision")
        if generation is not None and (not isinstance(generation, str) or not re.fullmatch(r"[a-f0-9]{32}", generation)):
            raise SubscriptionError("Subscription storage reference is invalid")
        stem = alias + ("." + generation if generation else "")
        return self.root / (stem + ".url"), self.root / (stem + ".sub")

    def list(self) -> list[dict]:
        return [{"alias": name, **details}
                for name, details in sorted(self._index()["items"].items())]

    def show(self, alias: str) -> dict:
        check_alias(alias)
        item = self._index()["items"].get(alias)
        if item is None:
            raise SubscriptionError("Unknown subscription")
        return {"alias": alias, **item}

    def _prepare(self, url: str) -> tuple[bytes, list[dict[str, str]]]:
        payload = self.fetcher(check_url(url))
        if not isinstance(payload, bytes) or not payload or len(payload) > MAX_DOWNLOAD:
            raise SubscriptionError("Subscription payload is invalid or too large")
        endpoints = self.parser(payload)
        if not isinstance(endpoints, list) or not endpoints:
            raise SubscriptionError("No usable endpoints found")
        return payload, endpoints

    def _commit(self, alias: str, url: str, payload: bytes,
                endpoints: list[dict[str, str]], index: dict, name: str | None = None) -> dict:
        previous = index["items"].get(alias, {})
        generation = uuid.uuid4().hex
        record = {
            "sha256": hashlib.sha256(payload).hexdigest(),
            "updated_utc": datetime.now(timezone.utc).isoformat(),
            "endpoints": endpoints,
            "count": len(endpoints),
            "name": check_name(name if name is not None else previous.get("name", alias)),
            "revision": generation, "storage_revision": generation,
        }
        url_path, payload_path = self._files(alias, record)
        index["items"][alias] = record
        try:
            atomic_write(url_path, url.encode("utf-8"))
            atomic_write(payload_path, payload)
            atomic_write(self.root / "index.json", (json.dumps(index, ensure_ascii=False, indent=2) + "\n").encode())
        except Exception:
            # Atomic replacement may have committed before a subsequent file
            # metadata operation failed. Never delete the generation that the
            # live registry references, or guess when that readback is unknown.
            try:
                saved = self._index()["items"].get(alias)
                referenced = saved is not None and saved.get("storage_revision") == generation
            except Exception:
                referenced = None
            if referenced is False:
                for path in (url_path, payload_path):
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass
            raise
        self._cleanup(alias, record)
        return {"alias": alias, **record}

    def _cleanup(self, alias: str, keep: dict | None = None):
        retained = set(self._files(alias, keep)) if keep else set()
        pattern = re.compile(re.escape(alias) + r"(?:\.[a-f0-9]{32})?\.(?:url|sub)\Z")
        for path in self.root.iterdir():
            if pattern.fullmatch(path.name) and path not in retained:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass  # The committed snapshot is already complete.

    def add(self, alias: str, url: str, name: str | None = None) -> dict:
        check_alias(alias)
        index = self._index()
        if alias in index["items"]:
            raise SubscriptionError("Alias already exists")
        payload, endpoints = self._prepare(url)
        return self._commit(alias, url, payload, endpoints, index, name)

    def refresh(self, alias: str) -> dict:
        check_alias(alias)
        index = self._index()
        if alias not in index["items"]:
            raise SubscriptionError("Unknown subscription")
        url_path, _ = self._files(alias, index["items"][alias])
        try:
            url = url_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise SubscriptionError("Stored subscription URL is unavailable") from exc
        payload, endpoints = self._prepare(url)
        return self._commit(alias, url, payload, endpoints, index)

    def update(self, alias: str, name: str, url: str = "", *, expected_revision: str) -> dict:
        check_alias(alias)
        name = check_name(name)
        index = self._index()
        current = index["items"].get(alias)
        if current is None:
            raise SubscriptionError("Unknown subscription")
        if expected_revision != record_revision(current):
            raise SubscriptionError("Subscription changed in another session; reopen it before saving")
        if not isinstance(url, str):
            raise SubscriptionError("Use a valid HTTPS subscription URL")
        if url:
            payload, endpoints = self._prepare(url)
            return self._commit(alias, url, payload, endpoints, index, name)
        current.update(name=name, revision=uuid.uuid4().hex)
        atomic_write(self.root / "index.json", (json.dumps(index, ensure_ascii=False, indent=2) + "\n").encode())
        return {"alias": alias, **current}

    def remove(self, alias: str, *, expected_revision: str | None = None) -> None:
        check_alias(alias)
        index = self._index()
        if alias not in index["items"]:
            raise SubscriptionError("Unknown subscription")
        if expected_revision is not None and expected_revision != record_revision(index["items"][alias]):
            raise SubscriptionError("Subscription changed in another session; reopen it before deleting")
        del index["items"][alias]
        atomic_write(self.root / "index.json", (json.dumps(index, indent=2) + "\n").encode())
        self._cleanup(alias)

    def config_path(self, alias: str) -> Path:
        record = self.show(alias)
        path = self._files(alias, record)[1]
        if not path.is_file():
            raise SubscriptionError("Stored subscription content is missing")
        return path
