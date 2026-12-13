"""Minimal WebSocket signaling server for Laptop Remote (Render-compatible).

Forwards WebRTC connection setup messages (offer, answer, ice_candidate) and
ephemeral pairing handshakes only. Remote-control commands are never sent
through this server.

Authentication model:
  - Hosts authenticate using Ed25519 challenge-response and self-certifying
    room IDs: room_id == SHA256(host_pubkey_raw).hexdigest()[:32].
  - Challenges are bound to the WebSocket connection, short-lived (30s), and
    single-use.
  - Control clients must present a token whose SHA-256 hash is in the room's
    authorized_token_hashes set before joining or exchanging SDP/ICE messages.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import http
import json
import logging
import os
import re
import secrets
import time
from typing import Any

import websockets
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from websockets.server import WebSocketServerProtocol

from rtc_config import get_ice_server_dicts

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("signaling_server")

MAX_MESSAGE_BYTES = 32 * 1024
MAX_PAIR_REQUESTS_PER_CONN = 6
MAX_PAIR_JOINS_PER_WINDOW = 10
PAIR_JOIN_WINDOW_SECONDS = 60.0
CHALLENGE_TTL_SECONDS = 30.0

ROOM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
HOST_ROOM_ID_RE = re.compile(r"^[0-9a-f]{32}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
VALID_ROLES = frozenset({"host", "client"})
VALID_MODES = frozenset({"control", "pair"})
RELAY_TYPES = frozenset({"offer", "answer", "ice_candidate", "leave", "pair_request", "pair_result", "pair_error"})
ALL_MESSAGE_TYPES = frozenset({"join", "request_challenge", "update_auth", "ping", *RELAY_TYPES})


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _build_host_auth_message(challenge: str, room_id: str) -> bytes:
    return json.dumps(
        ["laptop-remote-host-auth-v1", challenge, room_id],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def _validate_hash_list(raw: Any) -> list[str] | None:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 100:
        return None
    cleaned: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not HEX64_RE.match(item):
            return None
        cleaned.append(item)
    return cleaned


def validate_signaling_message(raw_message: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Validate and normalize an incoming signaling JSON message."""
    if not isinstance(raw_message, str):
        return None, "Message must be a text frame"
    if len(raw_message.encode("utf-8")) > MAX_MESSAGE_BYTES:
        return None, "Message exceeds maximum size"

    try:
        data = json.loads(raw_message)
    except (TypeError, ValueError):
        return None, "Invalid JSON"

    if not isinstance(data, dict):
        return None, "Payload must be a JSON object"

    msg_type = data.get("type")
    if not isinstance(msg_type, str) or msg_type not in ALL_MESSAGE_TYPES:
        return None, "Unsupported message type"

    if msg_type in ("ping", "request_challenge"):
        return {"type": msg_type}, None

    room_id = data.get("room_id")
    if not isinstance(room_id, str) or not ROOM_ID_RE.match(room_id):
        return None, "Invalid room_id"

    if msg_type == "join":
        role = data.get("role")
        if not isinstance(role, str) or role not in VALID_ROLES:
            return None, "Invalid role"

        mode = data.get("mode", "control")
        if not isinstance(mode, str) or mode not in VALID_MODES:
            return None, "Invalid mode"

        normalized: dict[str, Any] = {
            "type": "join",
            "room_id": room_id,
            "role": role,
            "mode": mode,
        }

        if role == "host":
            if not HOST_ROOM_ID_RE.match(room_id):
                return None, "Host room_id must be a 32-char lowercase hex digest"
            host_pubkey = data.get("host_pubkey")
            signature = data.get("signature")
            if not isinstance(host_pubkey, str) or not host_pubkey or not isinstance(signature, str) or not signature:
                return None, "Missing host_pubkey or signature"
            hashes = _validate_hash_list(data.get("authorized_token_hashes"))
            if hashes is None:
                return None, "Invalid authorized_token_hashes"
            pairing_active = data.get("pairing_active", False)
            if not isinstance(pairing_active, bool):
                return None, "Invalid pairing_active flag"
            normalized["host_pubkey"] = host_pubkey
            normalized["signature"] = signature
            normalized["authorized_token_hashes"] = hashes
            normalized["pairing_active"] = pairing_active
        else:
            if mode == "control":
                device_id = data.get("device_id")
                auth_token = data.get("auth_token")
                if (
                    not isinstance(device_id, str)
                    or not (4 <= len(device_id) <= 64)
                    or not isinstance(auth_token, str)
                    or len(auth_token) < 16
                ):
                    return None, "Missing or invalid device credentials"
                normalized["device_id"] = device_id
                normalized["auth_token"] = auth_token

        return normalized, None

    if msg_type == "update_auth":
        hashes = _validate_hash_list(data.get("authorized_token_hashes"))
        if hashes is None:
            return None, "Invalid authorized_token_hashes"
        pairing_active = data.get("pairing_active", False)
        if not isinstance(pairing_active, bool):
            return None, "Invalid pairing_active flag"
        return {
            "type": "update_auth",
            "room_id": room_id,
            "authorized_token_hashes": hashes,
            "pairing_active": pairing_active,
        }, None

    if msg_type in ("offer", "answer"):
        sdp = data.get("sdp")
        if not isinstance(sdp, dict) or not isinstance(sdp.get("type"), str) or not isinstance(sdp.get("sdp"), str):
            return None, "Invalid SDP payload"
        out: dict[str, Any] = {
            "type": msg_type,
            "room_id": room_id,
            "sdp": {"type": sdp["type"], "sdp": sdp["sdp"]},
        }
        if isinstance(data.get("device_id"), str):
            out["device_id"] = data["device_id"]
        return out, None

    if msg_type == "ice_candidate":
        candidate = data.get("candidate")
        if not isinstance(candidate, dict) or not isinstance(candidate.get("candidate"), str):
            return None, "Invalid ICE candidate payload"
        return {"type": "ice_candidate", "room_id": room_id, "candidate": candidate}, None

    if msg_type == "pair_request":
        for field in ("pairing_id", "client_pubkey", "device_id", "proof"):
            if not isinstance(data.get(field), str) or not data[field]:
                return None, "Invalid pair_request payload"
        device_name = data.get("device_name", "Android Device")
        if not isinstance(device_name, str):
            return None, "Invalid device_name"
        return {
            "type": "pair_request",
            "room_id": room_id,
            "pairing_id": data["pairing_id"],
            "client_pubkey": data["client_pubkey"],
            "device_id": data["device_id"],
            "device_name": device_name[:64],
            "proof": data["proof"],
        }, None

    if msg_type == "pair_result":
        for field in ("pairing_id", "host_proof", "nonce", "encrypted_credential"):
            if not isinstance(data.get(field), str) or not data[field]:
                return None, "Invalid pair_result payload"
        return {
            "type": "pair_result",
            "room_id": room_id,
            "pairing_id": data["pairing_id"],
            "host_proof": data["host_proof"],
            "nonce": data["nonce"],
            "encrypted_credential": data["encrypted_credential"],
        }, None

    if msg_type == "pair_error":
        message = data.get("message", "Pairing failed")
        if not isinstance(message, str):
            message = "Pairing failed"
        return {"type": "pair_error", "room_id": room_id, "message": message[:128]}, None

    return {"type": "leave", "room_id": room_id}, None


class SignalingHub:
    """Tracks active rooms, enforces Ed25519 host & device auth, and forwards setup messages."""

    def __init__(self) -> None:
        self.rooms: dict[str, dict[str, WebSocketServerProtocol]] = {}
        self.room_auth: dict[str, dict[str, Any]] = {}
        self.ws_challenges: dict[WebSocketServerProtocol, dict[str, Any]] = {}
        self.pair_join_windows: dict[str, list[float]] = {}
        self.peer_meta: dict[WebSocketServerProtocol, dict[str, Any]] = {}

    async def issue_challenge(self, ws: WebSocketServerProtocol, now: float | None = None) -> str:
        """Issue and bind a fresh single-use challenge to this WebSocket connection."""
        current = time.monotonic() if now is None else now
        challenge = secrets.token_urlsafe(32)
        self.ws_challenges[ws] = {
            "challenge": challenge,
            "expires_at": current + CHALLENGE_TTL_SECONDS,
            "used": False,
        }
        await self._send_json(
            ws,
            {
                "type": "challenge",
                "challenge": challenge,
                "expires_in": int(CHALLENGE_TTL_SECONDS),
            },
        )
        return challenge

    async def handle_connection(self, ws: WebSocketServerProtocol) -> None:
        try:
            await self.issue_challenge(ws)
            async for raw in ws:
                msg, err = validate_signaling_message(raw)
                if err or msg is None:
                    await self._send_json(ws, {"type": "error", "message": err or "Invalid message"})
                    continue

                msg_type = msg["type"]
                if msg_type == "ping":
                    await self._send_json(ws, {"type": "pong"})
                elif msg_type == "request_challenge":
                    await self.issue_challenge(ws)
                elif msg_type == "join":
                    await self._handle_join(ws, msg)
                elif msg_type == "update_auth":
                    await self._handle_update_auth(ws, msg)
                elif msg_type == "leave":
                    await self._remove_peer(ws, notify_other=True)
                elif msg_type in RELAY_TYPES:
                    await self._forward_to_peer(ws, msg)
        except websockets.ConnectionClosed:
            pass
        finally:
            self.ws_challenges.pop(ws, None)
            await self._remove_peer(ws, notify_other=True)

    def _verify_host_join(
        self,
        ws: WebSocketServerProtocol,
        msg: dict[str, Any],
        now: float | None = None,
    ) -> str | None:
        """Verify Ed25519 challenge-response and self-certifying room_id.

        Returns None if valid, or an error string if invalid.
        """
        room_id = msg.get("room_id", "")
        if not isinstance(room_id, str) or not HOST_ROOM_ID_RE.match(room_id):
            return "Unauthorized host"

        challenge_rec = self.ws_challenges.get(ws)
        if challenge_rec is None:
            return "Missing host challenge"

        current = time.monotonic() if now is None else now
        if challenge_rec["used"]:
            return "Challenge already used"
        # Consume challenge immediately to prevent replay or concurrent race.
        challenge_rec["used"] = True

        if current > challenge_rec["expires_at"]:
            return "Challenge expired"

        pub_b64 = msg.get("host_pubkey", "")
        sig_b64 = msg.get("signature", "")
        if not isinstance(pub_b64, str) or not isinstance(sig_b64, str):
            return "Unauthorized host"

        try:
            pub_bytes = base64.b64decode(pub_b64.encode("ascii"), validate=True)
            sig_bytes = base64.b64decode(sig_b64.encode("ascii"), validate=True)
        except Exception:
            return "Unauthorized host"

        if len(pub_bytes) != 32 or len(sig_bytes) != 64:
            return "Unauthorized host"

        derived_room = hashlib.sha256(pub_bytes).hexdigest()[:32]
        if not hmac.compare_digest(derived_room, room_id):
            return "Unauthorized host"

        try:
            pub_key = Ed25519PublicKey.from_public_bytes(pub_bytes)
            pub_key.verify(sig_bytes, _build_host_auth_message(challenge_rec["challenge"], room_id))
        except (InvalidSignature, ValueError):
            return "Unauthorized host"

        return None

    async def _handle_join(self, ws: WebSocketServerProtocol, msg: dict[str, Any], now: float | None = None) -> None:
        room_id = msg["room_id"]
        role = msg["role"]
        mode = msg.get("mode", "control")

        if role == "host":
            auth_err = self._verify_host_join(ws, msg, now=now)
            if auth_err is not None:
                await self._send_json(ws, {"type": "error", "message": auth_err})
                return

        if ws in self.peer_meta:
            await self._remove_peer(ws, notify_other=True)

        room = self.rooms.setdefault(room_id, {})
        auth_state = self.room_auth.setdefault(
            room_id,
            {"authorized_hashes": set(), "pairing_active": False},
        )

        if role == "host":
            auth_state["authorized_hashes"] = set(msg.get("authorized_token_hashes", []))
            auth_state["pairing_active"] = bool(msg.get("pairing_active", False))
        else:
            if "host" not in room:
                await self._send_json(ws, {"type": "error", "message": "Host is offline"})
                return

            if mode == "pair":
                if not auth_state["pairing_active"]:
                    await self._send_json(ws, {"type": "error", "message": "Pairing mode is not active"})
                    return
                current = time.monotonic() if now is None else now
                window = [
                    ts for ts in self.pair_join_windows.get(room_id, [])
                    if (current - ts) < PAIR_JOIN_WINDOW_SECONDS
                ]
                if len(window) >= MAX_PAIR_JOINS_PER_WINDOW:
                    self.pair_join_windows[room_id] = window
                    await self._send_json(ws, {"type": "error", "message": "Pairing rate limit exceeded"})
                    return
                window.append(current)
                self.pair_join_windows[room_id] = window
            else:
                token = msg.get("auth_token", "")
                token_hash = _hash_token(token) if token else ""
                if token_hash not in auth_state["authorized_hashes"]:
                    await self._send_json(ws, {"type": "error", "message": "Unauthorized device"})
                    return

        existing = room.get(role)
        if existing is not None and existing is not ws:
            await self._send_json(existing, {"type": "error", "message": "Replaced by new connection"})
            await existing.close(code=4001, reason="Role replaced")

        room[role] = ws
        self.peer_meta[ws] = {
            "room_id": room_id,
            "role": role,
            "mode": mode,
            "device_id": msg.get("device_id"),
            "token_hash": _hash_token(msg["auth_token"]) if role == "client" and mode == "control" else None,
            "pair_attempts": 0,
        }
        logger.info("Peer joined room=%s role=%s mode=%s", room_id, role, mode)

        other_role = "client" if role == "host" else "host"
        other_ws = room.get(other_role)
        joined_payload: dict[str, Any] = {
            "type": "joined",
            "room_id": room_id,
            "role": role,
            "peer_present": other_ws is not None,
        }
        # Distribute ICE/TURN configuration only to authenticated control-mode peers.
        if role == "host" or mode == "control":
            joined_payload["ice_servers"] = get_ice_server_dicts(role_label=role)
        await self._send_json(ws, joined_payload)
        if other_ws is not None:
            await self._send_json(other_ws, {"type": "peer_joined", "room_id": room_id, "role": role, "mode": mode})

    async def _handle_update_auth(self, ws: WebSocketServerProtocol, msg: dict[str, Any]) -> None:
        meta = self.peer_meta.get(ws)
        room_id = msg["room_id"]
        if (
            meta is None
            or meta["role"] != "host"
            or meta["room_id"] != room_id
            or self.rooms.get(room_id, {}).get("host") is not ws
        ):
            await self._send_json(ws, {"type": "error", "message": "Unauthorized auth update"})
            return

        new_hashes = set(msg["authorized_token_hashes"])
        self.room_auth[room_id] = {
            "authorized_hashes": new_hashes,
            "pairing_active": msg["pairing_active"],
        }

        client_ws = self.rooms.get(room_id, {}).get("client")
        if client_ws is not None:
            client_meta = self.peer_meta.get(client_ws)
            if (
                client_meta
                and client_meta["mode"] == "control"
                and client_meta["token_hash"] not in new_hashes
            ):
                await self._send_json(client_ws, {"type": "error", "message": "Device access revoked"})
                await client_ws.close(code=4003, reason="Device revoked")
                await self._remove_peer(client_ws, notify_other=True)

    async def _forward_to_peer(self, ws: WebSocketServerProtocol, msg: dict[str, Any]) -> None:
        meta = self.peer_meta.get(ws)
        if meta is None or meta["room_id"] != msg["room_id"]:
            await self._send_json(ws, {"type": "error", "message": "Not joined to room"})
            return

        room_id = meta["room_id"]
        role = meta["role"]
        mode = meta["mode"]
        msg_type = msg["type"]

        if msg_type == "pair_request":
            if role != "client" or mode != "pair" or not self.room_auth.get(room_id, {}).get("pairing_active"):
                await self._send_json(ws, {"type": "error", "message": "Pairing is not permitted"})
                return
            meta["pair_attempts"] += 1
            if meta["pair_attempts"] > MAX_PAIR_REQUESTS_PER_CONN:
                await self._send_json(ws, {"type": "error", "message": "Pairing rate limit exceeded"})
                return
        elif msg_type in ("pair_result", "pair_error"):
            if role != "host":
                await self._send_json(ws, {"type": "error", "message": "Only host may send pairing results"})
                return
        elif msg_type in ("offer", "answer", "ice_candidate"):
            if role == "client" and mode != "control":
                await self._send_json(ws, {"type": "error", "message": "Authenticate before starting WebRTC"})
                return

        other_role = "client" if role == "host" else "host"
        other_ws = self.rooms.get(room_id, {}).get(other_role)
        if other_ws is None:
            await self._send_json(ws, {"type": "peer_unavailable", "room_id": room_id})
            return

        await self._send_json(other_ws, msg)

    async def _remove_peer(self, ws: WebSocketServerProtocol, notify_other: bool) -> None:
        meta = self.peer_meta.pop(ws, None)
        if meta is None:
            return
        room_id = meta["room_id"]
        role = meta["role"]
        room = self.rooms.get(room_id)
        if room and room.get(role) is ws:
            room.pop(role, None)
            logger.info("Peer left room=%s role=%s", room_id, role)
            if notify_other:
                other_role = "client" if role == "host" else "host"
                other_ws = room.get(other_role)
                if other_ws is not None:
                    await self._send_json(other_ws, {"type": "peer_left", "room_id": room_id, "role": role})
            if not room:
                self.rooms.pop(room_id, None)
                self.room_auth.pop(room_id, None)
                self.pair_join_windows.pop(room_id, None)

    @staticmethod
    async def _send_json(ws: WebSocketServerProtocol, payload: dict[str, Any]) -> None:
        try:
            await ws.send(json.dumps(payload))
        except websockets.ConnectionClosed:
            pass


def _health_check(arg1: Any, arg2: Any) -> Any:
    """Respond to HTTP health probes (e.g., Render) on the WebSocket port.

    Supports both websockets>=13 (ServerConnection, Request) and legacy 12.x (path, headers).
    """
    if isinstance(arg1, str):
        path = arg1.split("?", 1)[0]
        if path in ("/health", "/healthz"):
            return http.HTTPStatus.OK, [("Content-Type", "application/json")], b'{"status":"ok"}'
        return None

    req_path = getattr(arg2, "path", "").split("?", 1)[0]
    if req_path in ("/health", "/healthz"):
        return arg1.respond(http.HTTPStatus.OK, '{"status":"ok"}\n')
    return None


async def main() -> None:
    host = os.environ.get("SIGNALING_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8765"))
    hub = SignalingHub()

    logger.info("Starting Laptop Remote signaling server on %s:%s", host, port)
    async with websockets.serve(
        hub.handle_connection,
        host,
        port,
        max_size=MAX_MESSAGE_BYTES,
        process_request=_health_check,
        ping_interval=25,
        ping_timeout=20,
    ):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
