"""Configurable STUN and TURN ICE settings loaded from environment variables."""

from __future__ import annotations

import os
from typing import Any

DEFAULT_STUN_URLS = (
    "stun:stun.l.google.com:19302",
    "stun:stun.cloudflare.com:3478",
)


def _split_urls(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def get_ice_server_dicts() -> list[dict[str, Any]]:
    """Return ICE server definitions as plain dictionaries.

    Environment variables:
      - STUN_URLS: Comma-separated STUN URLs (defaults to public Google/Cloudflare STUN).
      - TURN_URLS: Optional comma-separated TURN/TURNS URLs.
      - TURN_USERNAME: Optional TURN username (required if TURN_URLS is set).
      - TURN_CREDENTIAL: Optional TURN credential/password (required if TURN_URLS is set).
    """
    stun_urls = _split_urls(os.environ.get("STUN_URLS")) or list(DEFAULT_STUN_URLS)
    servers: list[dict[str, Any]] = [{"urls": stun_urls}]

    turn_urls = _split_urls(os.environ.get("TURN_URLS"))
    turn_username = os.environ.get("TURN_USERNAME", "").strip()
    turn_credential = os.environ.get("TURN_CREDENTIAL", "").strip()

    if turn_urls:
        turn_entry: dict[str, Any] = {"urls": turn_urls}
        if turn_username:
            turn_entry["username"] = turn_username
        if turn_credential:
            turn_entry["credential"] = turn_credential
        servers.append(turn_entry)

    return servers


def build_aiortc_config() -> Any:
    """Build an aiortc.RTCConfiguration from environment ICE settings."""
    from aiortc import RTCConfiguration, RTCIceServer

    ice_servers: list[RTCIceServer] = []
    for entry in get_ice_server_dicts():
        ice_servers.append(
            RTCIceServer(
                urls=entry["urls"],
                username=entry.get("username"),
                credential=entry.get("credential"),
            )
        )
    return RTCConfiguration(iceServers=ice_servers)
