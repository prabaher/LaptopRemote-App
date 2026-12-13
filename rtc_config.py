"""Configurable STUN and TURN ICE settings with time-limited TURN REST credentials."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_STUN_URLS = (
    "stun:stun.l.google.com:19302",
    "stun:stun.cloudflare.com:3478",
)

DEFAULT_TURN_TTL_SECONDS = 3600
MIN_TURN_TTL_SECONDS = 60
MAX_TURN_TTL_SECONDS = 86400

_ICE_URL_RE = re.compile(r"^(?:stuns?|turns?):[^\s]+$", re.IGNORECASE)


def is_valid_ice_url(url: Any) -> bool:
    """Return True if url is a syntactically valid stun:/stuns:/turn:/turns: URI."""
    if not isinstance(url, str):
        return False
    stripped = url.strip()
    if not stripped or not _ICE_URL_RE.match(stripped):
        return False
    scheme_sep = stripped.find(":")
    remainder = stripped[scheme_sep + 1 :]
    return bool(remainder and not remainder.startswith("?"))


def _split_urls(raw: str | None) -> list[str]:
    if not raw:
        return []
    valid: list[str] = []
    for item in raw.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        if is_valid_ice_url(candidate):
            valid.append(candidate)
        else:
            logger.warning("Ignoring malformed ICE URL entry")
    return valid


def _parse_turn_ttl(raw: str | None) -> int:
    if not raw:
        return DEFAULT_TURN_TTL_SECONDS
    try:
        parsed = int(raw.strip())
    except ValueError:
        return DEFAULT_TURN_TTL_SECONDS
    return max(MIN_TURN_TTL_SECONDS, min(MAX_TURN_TTL_SECONDS, parsed))


def build_turn_rest_credentials(
    static_secret: str,
    ttl_seconds: int = DEFAULT_TURN_TTL_SECONDS,
    label: str = "peer",
    now_ts: int | None = None,
) -> tuple[str, str]:
    """Generate time-limited coturn/REST API HMAC-SHA1 TURN credentials.

    The static_secret must remain server-side and is never returned or logged.
    """
    ttl = max(MIN_TURN_TTL_SECONDS, min(MAX_TURN_TTL_SECONDS, int(ttl_seconds)))
    base_ts = int(time.time()) if now_ts is None else int(now_ts)
    expiry = base_ts + ttl
    safe_label = re.sub(r"[^A-Za-z0-9_-]", "", label)[:16] or "peer"
    username = f"{expiry}:{safe_label}-{secrets.token_hex(4)}"
    digest = hmac.new(
        static_secret.encode("utf-8"),
        username.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    credential = base64.b64encode(digest).decode("ascii")
    return username, credential


def get_ice_server_dicts(
    role_label: str = "peer",
    now_ts: int | None = None,
) -> list[dict[str, Any]]:
    """Return ICE server definitions as plain dictionaries from environment variables.

    Environment variables:
      - STUN_URLS: Comma-separated STUN URLs (defaults to public Google/Cloudflare STUN).
      - TURN_URLS: Optional comma-separated TURN/TURNS URLs (UDP, TCP, TLS).
      - TURN_STATIC_SECRET: Server-side secret for time-limited TURN REST credentials.
      - TURN_TTL_SECONDS: Optional TTL for TURN REST credentials (default 3600s).
      - TURN_USERNAME / TURN_CREDENTIAL: Fallback static TURN credentials if
        TURN_STATIC_SECRET is not configured.
    """
    stun_urls = _split_urls(os.environ.get("STUN_URLS")) or list(DEFAULT_STUN_URLS)
    servers: list[dict[str, Any]] = [{"urls": stun_urls}]

    turn_urls = _split_urls(os.environ.get("TURN_URLS"))
    if not turn_urls:
        return servers

    static_secret = os.environ.get("TURN_STATIC_SECRET", "").strip()
    if static_secret:
        ttl = _parse_turn_ttl(os.environ.get("TURN_TTL_SECONDS"))
        username, credential = build_turn_rest_credentials(
            static_secret=static_secret,
            ttl_seconds=ttl,
            label=role_label,
            now_ts=now_ts,
        )
        servers.append({"urls": turn_urls, "username": username, "credential": credential})
        return servers

    turn_username = os.environ.get("TURN_USERNAME", "").strip()
    turn_credential = os.environ.get("TURN_CREDENTIAL", "").strip()
    turn_entry: dict[str, Any] = {"urls": turn_urls}
    if turn_username:
        turn_entry["username"] = turn_username
    if turn_credential:
        turn_entry["credential"] = turn_credential
    servers.append(turn_entry)
    return servers


def sanitize_ice_servers(raw_servers: Any) -> list[dict[str, Any]]:
    """Validate an untrusted ice_servers list received over signaling."""
    if not isinstance(raw_servers, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for entry in raw_servers:
        if not isinstance(entry, dict):
            continue
        raw_urls = entry.get("urls")
        if isinstance(raw_urls, str):
            urls = [raw_urls.strip()] if is_valid_ice_url(raw_urls) else []
        elif isinstance(raw_urls, list):
            urls = [u.strip() for u in raw_urls if is_valid_ice_url(u)]
        else:
            continue
        if not urls:
            continue
        sanitized: dict[str, Any] = {"urls": urls}
        username = entry.get("username")
        credential = entry.get("credential")
        if isinstance(username, str) and username.strip():
            sanitized["username"] = username.strip()
        if isinstance(credential, str) and credential.strip():
            sanitized["credential"] = credential.strip()
        cleaned.append(sanitized)
    return cleaned


def build_aiortc_config(signaling_ice_servers: Any = None) -> Any:
    """Build an aiortc.RTCConfiguration.

    Local TURN_URLS environment overrides take precedence for development;
    otherwise authenticated signaling-provided ice_servers are used when valid.
    """
    from aiortc import RTCConfiguration, RTCIceServer

    local_turn_override = bool(_split_urls(os.environ.get("TURN_URLS")))
    if local_turn_override:
        selected = get_ice_server_dicts(role_label="host-local")
    else:
        sanitized = sanitize_ice_servers(signaling_ice_servers)
        selected = sanitized if sanitized else get_ice_server_dicts(role_label="host")

    ice_servers: list[RTCIceServer] = []
    for entry in selected:
        ice_servers.append(
            RTCIceServer(
                urls=entry["urls"],
                username=entry.get("username"),
                credential=entry.get("credential"),
            )
        )
    return RTCConfiguration(iceServers=ice_servers)
