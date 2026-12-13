"""Windows WebRTC DataChannel agent for Laptop Remote.

Connects outbound to the WebSocket signaling server, supports QR + PIN pairing,
enforces device token authentication before WebRTC and DataChannel command
execution, and dispatches validated commands to command_executor.execute_command().
No audio, video, or screen tracks are used.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import logging
import os
import socket
from pathlib import Path
from typing import Any, Callable

import qrcode
import websockets
from aiortc import RTCPeerConnection, RTCSessionDescription
from aiortc.sdp import candidate_from_sdp

from auth_manager import DeviceStore, PairingManager, PairingSession, sign_host_challenge
from command_executor import (
    POWER_COMMANDS,
    execute_command,
    execute_power_operation,
    prepare_power_command,
)
from rtc_config import build_aiortc_config, sanitize_ice_servers

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("webrtc_agent")

MAX_DATACHANNEL_MESSAGE_BYTES = 16 * 1024


def _parse_ice_candidate(candidate_payload: dict[str, Any]) -> Any:
    """Convert a browser RTCIceCandidateInit dict into an aiortc RTCIceCandidate."""
    raw = candidate_payload.get("candidate", "")
    if not raw:
        return None
    sdp_part = raw.split("candidate:", 1)[1] if raw.startswith("candidate:") else raw
    parsed = candidate_from_sdp(sdp_part)
    parsed.sdpMid = candidate_payload.get("sdpMid")
    parsed.sdpMLineIndex = candidate_payload.get("sdpMLineIndex")
    return parsed


def print_pairing_banner(session: PairingSession, signaling_url: str) -> None:
    """Display the pairing QR code and one-time PIN locally on the console only."""
    qr_json = json.dumps(session.to_qr_payload(signaling_url), separators=(",", ":"))
    qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_L, box_size=1, border=2)
    qr.add_data(qr_json)
    qr.make(fit=True)
    matrix = qr.get_matrix()

    print("\n" + "=" * 54)
    print("         LAPTOP REMOTE — PAIRING MODE")
    print("=" * 54)
    for y in range(0, len(matrix), 2):
        line = ""
        for x in range(len(matrix[0])):
            top = matrix[y][x]
            bottom = matrix[y + 1][x] if y + 1 < len(matrix) else False
            if top and bottom:
                line += "█"
            elif top:
                line += "▀"
            elif bottom:
                line += "▄"
            else:
                line += " "
        print(line)
    print("\nOne-Time PIN (enter on phone):", session.pin)
    print("Expires in 180 seconds. Never share this PIN or QR.")
    print("QR Payload JSON (for local web testing):")
    print(qr_json)
    print("=" * 54 + "\n")


class WebRTCAgent:
    """Manages signaling, pairing, device auth, and the active RTCPeerConnection."""

    def __init__(
        self,
        signaling_url: str,
        room_id: str | None = None,
        store: DeviceStore | None = None,
        enable_pairing: bool = False,
        on_status: Callable[[str, str], None] | None = None,
    ) -> None:
        self.signaling_url = signaling_url
        self.store = store if store is not None else DeviceStore()
        self._host_private_key, self._host_pubkey_bytes, derived_room_id = self.store.get_or_create_host_identity()
        if room_id is not None and room_id != derived_room_id:
            raise ValueError("room_id does not match host Ed25519 identity")
        self.room_id = derived_room_id
        self._host_pubkey_b64 = base64.b64encode(self._host_pubkey_bytes).decode("ascii")
        self.pairing_manager = PairingManager(self.store, room_id=self.room_id)
        self.pc: RTCPeerConnection | None = None
        self.active_device_id: str | None = None
        self.ws: Any = None
        self._stop_event = asyncio.Event()
        self._auth_lock = asyncio.Lock()
        self._on_status = on_status
        self._signaling_ice_servers: list[dict[str, Any]] = []

        if enable_pairing:
            session = self.pairing_manager.start_pairing()
            print_pairing_banner(session, signaling_url)

    def _emit_status(self, state: str, detail: str = "") -> None:
        if self._on_status is not None:
            try:
                self._on_status(state, detail)
            except Exception:
                pass

    def is_pairing_active(self) -> bool:
        session = self.pairing_manager.current_session
        return session is not None and session.is_active()

    async def close_peer_connection(self) -> None:
        self.active_device_id = None
        if self.pc is not None:
            pc = self.pc
            self.pc = None
            await pc.close()

    async def sync_auth_with_signaling(self) -> None:
        if self.ws is None:
            return
        await self.ws.send(
            json.dumps(
                {
                    "type": "update_auth",
                    "room_id": self.room_id,
                    "authorized_token_hashes": self.store.active_token_hashes(),
                    "pairing_active": self.is_pairing_active(),
                }
            )
        )

    async def revoke_device_live(self, device_id: str) -> bool:
        revoked = self.store.revoke_device(device_id)
        if revoked:
            if self.active_device_id == device_id:
                await self.close_peer_connection()
            await self.sync_auth_with_signaling()
        return revoked

    async def remove_all_devices_live(self) -> int:
        count = self.store.remove_all_devices()
        await self.close_peer_connection()
        await self.sync_auth_with_signaling()
        return count

    async def start_pairing_live(self) -> PairingSession:
        session = self.pairing_manager.start_pairing()
        await self.sync_auth_with_signaling()
        return session

    async def handle_datachannel_message(
        self,
        channel: Any,
        raw_message: Any,
        auth_state: dict[str, Any],
    ) -> None:
        """Authenticate the DataChannel and execute validated commands."""
        if not isinstance(raw_message, str):
            self._send_channel_json(channel, {"success": False, "message": "Invalid message format"})
            return
        if len(raw_message.encode("utf-8")) > MAX_DATACHANNEL_MESSAGE_BYTES:
            self._send_channel_json(channel, {"success": False, "message": "Payload too large"})
            return

        try:
            data = json.loads(raw_message)
        except (TypeError, ValueError):
            self._send_channel_json(channel, {"success": False, "message": "Invalid JSON payload"})
            return

        if not isinstance(data, dict):
            self._send_channel_json(channel, {"success": False, "message": "Invalid command payload"})
            return

        async with self._auth_lock:
            if data.get("type") == "auth":
                device_id = data.get("device_id", "")
                device_token = data.get("device_token", "")
                self.store.load()
                if (
                    isinstance(device_id, str)
                    and isinstance(device_token, str)
                    and self.store.verify_device_token(device_id, device_token)
                ):
                    auth_state["authenticated"] = True
                    auth_state["device_id"] = device_id
                    self.active_device_id = device_id
                    self._send_channel_json(
                        channel,
                        {
                            "type": "status",
                            "status": "connected",
                            "hostname": socket.gethostname(),
                        },
                    )
                    self._emit_status("connected", f"Controlled by {device_id}")
                else:
                    auth_state["authenticated"] = False
                    self._send_channel_json(channel, {"type": "auth_error", "message": "Unauthorized device"})
                return

            if not auth_state.get("authenticated"):
                self._send_channel_json(channel, {"success": False, "message": "Authentication required"})
                return

            # Re-check both revocation and expiration before every command execution.
            self.store.load()
            device_id = auth_state.get("device_id") or ""
            if not self.store.is_device_authorized(device_id):
                auth_state["authenticated"] = False
                self._send_channel_json(channel, {"type": "auth_error", "message": "Device revoked or expired"})
                await self.close_peer_connection()
                return

            if data.get("type") == "ping":
                self._send_channel_json(channel, {"type": "pong"})
                return

            cmd = data.get("cmd")
            if isinstance(cmd, str) and cmd in POWER_COMMANDS:
                ok, ack_payload, _status_code = prepare_power_command(cmd)
                if "req_id" in data:
                    ack_payload = {**ack_payload, "req_id": data["req_id"]}
                self._send_channel_json(channel, ack_payload)
                if not ok:
                    logger.warning("Power action %s rejected for device %s", cmd, device_id)
                    return
                logger.info("Power action %s acknowledged for device %s", cmd, device_id)
                loop = asyncio.get_running_loop()

                async def _run_power_after_flush() -> None:
                    await asyncio.sleep(0.05)
                    await loop.run_in_executor(None, execute_power_operation, cmd)

                asyncio.create_task(_run_power_after_flush())
                return

            loop = asyncio.get_running_loop()
            result, _status_code = await loop.run_in_executor(None, execute_command, data)
            if "req_id" in data:
                result = {**result, "req_id": data["req_id"]}
            self._send_channel_json(channel, result)

    @staticmethod
    def _send_channel_json(channel: Any, payload: dict[str, Any]) -> None:
        if getattr(channel, "readyState", None) == "open":
            channel.send(json.dumps(payload))

    @staticmethod
    def _summarize_sdp_candidates(sdp_text: str) -> dict[str, int]:
        counts = {"host": 0, "srflx": 0, "relay": 0}
        for line in sdp_text.splitlines():
            if line.startswith("a=candidate:"):
                parts = line.split()
                if "typ" in parts:
                    idx = parts.index("typ")
                    if idx + 1 < len(parts) and parts[idx + 1] in counts:
                        counts[parts[idx + 1]] += 1
        return counts

    @staticmethod
    def _extract_candidate_type(candidate_str: str) -> str:
        parts = candidate_str.split()
        if "typ" in parts:
            idx = parts.index("typ")
            if idx + 1 < len(parts):
                return parts[idx + 1]
        return "unknown"

    @staticmethod
    async def _log_selected_ice_pair(pc: RTCPeerConnection) -> None:
        try:
            stats = await pc.getStats()
            pair_stat = None
            local_type = "unknown"
            remote_type = "unknown"
            for stat in stats.values():
                if getattr(stat, "type", None) == "candidate-pair" and getattr(stat, "state", None) == "succeeded":
                    if getattr(stat, "nominated", False) or pair_stat is None:
                        pair_stat = stat
            if pair_stat is not None:
                local_stat = stats.get(getattr(pair_stat, "localCandidateId", ""))
                remote_stat = stats.get(getattr(pair_stat, "remoteCandidateId", ""))
                if local_stat is not None:
                    local_type = getattr(local_stat, "candidateType", "unknown")
                if remote_stat is not None:
                    remote_type = getattr(remote_stat, "candidateType", "unknown")
                logger.info("Selected ICE candidate pair: local=%s remote=%s", local_type, remote_type)
        except Exception:
            pass

    def _create_peer_connection(self) -> RTCPeerConnection:
        pc = RTCPeerConnection(configuration=build_aiortc_config(self._signaling_ice_servers))

        @pc.on("datachannel")
        def on_datachannel(channel: Any) -> None:
            logger.info("DataChannel opened: %s", channel.label)
            auth_state: dict[str, Any] = {"authenticated": False, "device_id": None}

            @channel.on("message")
            def on_message(message: Any) -> None:
                asyncio.create_task(self.handle_datachannel_message(channel, message, auth_state))

        @pc.on("icegatheringstatechange")
        def on_icegatheringstatechange() -> None:
            logger.info("ICE gathering state: %s", pc.iceGatheringState)

        @pc.on("iceconnectionstatechange")
        def on_iceconnectionstatechange() -> None:
            state = pc.iceConnectionState
            logger.info("ICE connection state: %s", state)
            if state in ("failed", "disconnected"):
                logger.warning("ICE connection transitioned to %s", state)

        @pc.on("connectionstatechange")
        async def on_connectionstatechange() -> None:
            state = pc.connectionState
            logger.info("WebRTC connection state: %s", state)
            if state == "connected":
                await self._log_selected_ice_pair(pc)
            if state in ("failed", "closed"):
                if self.pc is pc:
                    await self.close_peer_connection()

        return pc

    async def handle_signaling_message(self, raw_message: str) -> None:
        """Process a single signaling message from the signaling server."""
        try:
            msg = json.loads(raw_message)
        except (TypeError, ValueError):
            logger.warning("Ignoring invalid JSON from signaling server")
            return

        if not isinstance(msg, dict):
            return

        msg_type = msg.get("type")

        if msg_type == "challenge":
            challenge = msg.get("challenge")
            if isinstance(challenge, str) and challenge and self.ws is not None:
                signature = sign_host_challenge(self._host_private_key, challenge, self.room_id)
                await self.ws.send(
                    json.dumps(
                        {
                            "type": "join",
                            "room_id": self.room_id,
                            "role": "host",
                            "host_pubkey": self._host_pubkey_b64,
                            "signature": signature,
                            "authorized_token_hashes": self.store.active_token_hashes(),
                            "pairing_active": self.is_pairing_active(),
                        }
                    )
                )
            return

        if msg_type == "pair_request":
            response_payload, succeeded = self.pairing_manager.process_pair_request(msg)
            if self.ws is not None:
                await self.ws.send(json.dumps({**response_payload, "room_id": self.room_id}))
                if succeeded:
                    logger.info("New device paired in room=%s", self.room_id)
                    await self.sync_auth_with_signaling()
            return

        if msg_type == "offer":
            sdp = msg.get("sdp")
            if not isinstance(sdp, dict) or not isinstance(sdp.get("sdp"), str) or not isinstance(sdp.get("type"), str):
                logger.warning("Ignoring malformed offer")
                return

            device_id = msg.get("device_id")
            self.store.load()
            if not isinstance(device_id, str) or not self.store.is_device_authorized(device_id):
                logger.warning("Rejected offer from unauthorized or expired device")
                return

            await self.close_peer_connection()
            self.active_device_id = device_id
            self.pc = self._create_peer_connection()

            offer = RTCSessionDescription(sdp=sdp["sdp"], type=sdp["type"])
            await self.pc.setRemoteDescription(offer)
            answer = await self.pc.createAnswer()
            await self.pc.setLocalDescription(answer)

            if self.ws is not None:
                await self.ws.send(
                    json.dumps(
                        {
                            "type": "answer",
                            "room_id": self.room_id,
                            "sdp": {
                                "type": self.pc.localDescription.type,
                                "sdp": self.pc.localDescription.sdp,
                            },
                        }
                    )
                )
            cand_counts = self._summarize_sdp_candidates(self.pc.localDescription.sdp)
            logger.info(
                "Sent SDP answer for room=%s (candidates host=%d srflx=%d relay=%d)",
                self.room_id,
                cand_counts["host"],
                cand_counts["srflx"],
                cand_counts["relay"],
            )
            has_turn = any(
                any(u.lower().startswith(("turn:", "turns:")) for u in s.get("urls", []))
                for s in self._signaling_ice_servers
            )
            if has_turn and cand_counts["relay"] == 0:
                logger.warning("TURN configured but 0 relay candidates gathered; check TURN credentials or reachability")

        elif msg_type == "ice_candidate":
            if self.pc is None:
                return
            candidate_data = msg.get("candidate")
            if not isinstance(candidate_data, dict):
                return
            try:
                cand_type = self._extract_candidate_type(str(candidate_data.get("candidate", "")))
                candidate = _parse_ice_candidate(candidate_data)
                if candidate is not None:
                    await self.pc.addIceCandidate(candidate)
                    logger.info("Added remote ICE candidate type=%s", cand_type)
            except Exception:
                logger.warning("Failed to add incoming ICE candidate")

        elif msg_type == "peer_left":
            logger.info("Client left room=%s; closing peer connection", self.room_id)
            await self.close_peer_connection()
            self._emit_status("waiting", "Waiting for paired device")

        elif msg_type == "joined":
            self._signaling_ice_servers = sanitize_ice_servers(msg.get("ice_servers"))
            has_turn = any(
                any(u.lower().startswith(("turn:", "turns:")) for u in s.get("urls", []))
                for s in self._signaling_ice_servers
            )
            logger.info(
                "Signaling event: %s (room=%s, ice_servers=%d, turn=%s)",
                msg_type,
                self.room_id,
                len(self._signaling_ice_servers),
                has_turn,
            )
            self._emit_status("waiting", "Waiting for paired device")

        elif msg_type == "peer_joined":
            logger.info("Signaling event: %s (room=%s)", msg_type, self.room_id)

        elif msg_type == "error":
            logger.warning("Signaling server error: %s", msg.get("message"))

    async def run_forever(self) -> None:
        """Maintain signaling connection and reconnect with exponential backoff."""
        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                self._emit_status("connecting", "Connecting to signaling...")
                logger.info("Connecting to signaling server...")
                async with websockets.connect(
                    self.signaling_url,
                    ping_interval=25,
                    ping_timeout=20,
                ) as ws:
                    self.ws = ws
                    backoff = 1.0
                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        await self.handle_signaling_message(raw)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                if not self._stop_event.is_set():
                    self._emit_status("reconnecting", f"Reconnecting in {int(backoff)}s...")
                logger.warning("Signaling connection lost (%s); reconnecting in %.1fs", type(exc).__name__, backoff)
            finally:
                self.ws = None
                await self.close_peer_connection()

            if not self._stop_event.is_set():
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)

        self._emit_status("stopped", "Remote access stopped")

    def stop(self) -> None:
        self._stop_event.set()
        if self.ws is not None:
            try:
                asyncio.create_task(self.ws.close())
            except RuntimeError:
                pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Laptop Remote Windows WebRTC Agent")
    parser.add_argument("--pair", action="store_true", help="Start in QR + PIN pairing mode")
    parser.add_argument("--list-devices", action="store_true", help="List paired devices and exit")
    parser.add_argument("--revoke", metavar="DEVICE_ID", help="Revoke a paired device by ID and exit")
    parser.add_argument("--remove-all-devices", action="store_true", help="Remove all paired devices and exit")
    parser.add_argument("--store-path", type=Path, default=None, help="Override paired_devices.json path")
    args = parser.parse_args()

    store = DeviceStore(args.store_path)

    if args.list_devices:
        devices = store.list_devices()
        if not devices:
            print("No paired devices.")
        else:
            for dev in devices:
                status = "REVOKED" if dev["revoked"] else "ACTIVE"
                print(f"{dev['device_id']} | {dev['device_name']} | paired={dev['paired_at']} | {status}")
        return

    if args.revoke:
        if store.revoke_device(args.revoke):
            print(f"Revoked device: {args.revoke}")
        else:
            print(f"Device not found: {args.revoke}")
        return

    if args.remove_all_devices:
        removed = store.remove_all_devices()
        print(f"Removed {removed} paired device(s).")
        return

    signaling_url = os.environ.get("SIGNALING_URL", "").strip()
    if not signaling_url:
        raise SystemExit("SIGNALING_URL environment variable is required.")

    agent = WebRTCAgent(
        signaling_url=signaling_url,
        store=store,
        enable_pairing=args.pair,
    )
    logger.info("Host self-certifying room_id=%s", agent.room_id)
    try:
        asyncio.run(agent.run_forever())
    except KeyboardInterrupt:
        agent.stop()
        logger.info("WebRTC agent stopped.")


if __name__ == "__main__":
    main()
