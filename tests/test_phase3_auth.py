"""Automated security tests for Phase 3 & 3.4 (QR+PIN pairing, Ed25519 host auth, tokens)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import auth_manager
import signaling_server
import webrtc_agent


def _build_client_pair_request(
    qr_payload: dict,
    pin: str,
    device_id: str = "dev_android_01",
    device_name: str = "Pixel 8",
) -> tuple[dict, bytes, bytes, bytes]:
    client_priv = ec.generate_private_key(ec.SECP256R1())
    client_pub_bytes = client_priv.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    client_pub_b64 = auth_manager._b64_encode(client_pub_bytes)

    host_pub_bytes = auth_manager._b64_decode(qr_payload["host_pubkey"])
    host_pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), host_pub_bytes)

    shared_secret = client_priv.exchange(ec.ECDH(), host_pub_key)
    k_auth, k_wrap = auth_manager._derive_pairing_keys(shared_secret, qr_payload["pairing_id"], pin)
    transcript = auth_manager._build_transcript(
        qr_payload["pairing_id"],
        qr_payload["room_id"],
        qr_payload["host_pubkey"],
        client_pub_b64,
        device_id,
        device_name,
    )
    proof = hmac.new(k_auth, b"client:" + transcript, hashlib.sha256).digest()
    req = {
        "type": "pair_request",
        "room_id": qr_payload["room_id"],
        "pairing_id": qr_payload["pairing_id"],
        "client_pubkey": client_pub_b64,
        "device_id": device_id,
        "device_name": device_name,
        "proof": auth_manager._b64_encode(proof),
    }
    return req, k_auth, k_wrap, transcript


class _FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.closed = False

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = True


async def _join_legit_host(
    hub: signaling_server.SignalingHub,
    ws: _FakeWebSocket,
    store: auth_manager.DeviceStore,
    pairing_active: bool = False,
) -> str:
    priv, pub_bytes, room_id = store.get_or_create_host_identity()
    challenge = await hub.issue_challenge(ws)
    sig = auth_manager.sign_host_challenge(priv, challenge, room_id)
    await hub._handle_join(
        ws,
        {
            "type": "join",
            "room_id": room_id,
            "role": "host",
            "mode": "pair" if pairing_active else "control",
            "host_pubkey": base64.b64encode(pub_bytes).decode("ascii"),
            "signature": sig,
            "authorized_token_hashes": store.active_token_hashes(),
            "pairing_active": pairing_active,
        },
    )
    return room_id


class TestPairingAndTokens(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store_path = Path(self._tmp.name) / "paired_devices.json"
        self.store = auth_manager.DeviceStore(self.store_path)
        _, _, self.room_id = self.store.get_or_create_host_identity()
        self.manager = auth_manager.PairingManager(self.store, room_id=self.room_id)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_successful_qr_pin_pairing_and_token_storage(self) -> None:
        session = self.manager.start_pairing()
        qr = session.to_qr_payload("wss://signaling.onrender.com")
        req, k_auth, k_wrap, transcript = _build_client_pair_request(qr, session.pin)

        resp, ok = self.manager.process_pair_request(req)
        self.assertTrue(ok)
        self.assertEqual(resp["type"], "pair_result")

        expected_host_proof = hmac.new(k_auth, b"host:" + transcript, hashlib.sha256).digest()
        self.assertTrue(hmac.compare_digest(auth_manager._b64_decode(resp["host_proof"]), expected_host_proof))

        decrypted = AESGCM(k_wrap).decrypt(
            auth_manager._b64_decode(resp["nonce"]),
            auth_manager._b64_decode(resp["encrypted_credential"]),
            qr["pairing_id"].encode("utf-8"),
        )
        bundle = json.loads(decrypted.decode("utf-8"))
        self.assertEqual(bundle["device_id"], "dev_android_01")
        self.assertTrue(self.store.verify_device_token(bundle["device_id"], bundle["device_token"]))

        raw_disk = self.store_path.read_text(encoding="utf-8")
        self.assertNotIn(bundle["device_token"], raw_disk)
        self.assertIn(auth_manager.hash_token(bundle["device_token"]), raw_disk)

        reloaded = auth_manager.DeviceStore(self.store_path)
        self.assertTrue(reloaded.verify_device_token(bundle["device_id"], bundle["device_token"]))

    def test_incorrect_pin_rejected(self) -> None:
        session = self.manager.start_pairing()
        wrong_pin = "000000" if session.pin != "000000" else "999999"
        qr = session.to_qr_payload("wss://signaling.onrender.com")
        req, _, _, _ = _build_client_pair_request(qr, wrong_pin)

        resp, ok = self.manager.process_pair_request(req)
        self.assertFalse(ok)
        self.assertEqual(resp, {"type": "pair_error", "message": "Invalid PIN"})
        self.assertEqual(self.store.list_devices(), [])

    def test_expired_pairing_session_rejected(self) -> None:
        session = self.manager.start_pairing(ttl_seconds=60)
        qr = session.to_qr_payload("wss://signaling.onrender.com")
        req, _, _, _ = _build_client_pair_request(qr, session.pin)

        resp, ok = self.manager.process_pair_request(req, now=session.expires_at + 5)
        self.assertFalse(ok)
        self.assertIn("expired", resp["message"].lower())

    def test_pin_bruteforce_locks_session(self) -> None:
        session = self.manager.start_pairing()
        wrong_pin = "000000" if session.pin != "000000" else "999999"
        qr = session.to_qr_payload("wss://signaling.onrender.com")

        for _ in range(auth_manager.MAX_PIN_ATTEMPTS):
            req, _, _, _ = _build_client_pair_request(qr, wrong_pin)
            resp, ok = self.manager.process_pair_request(req)
            self.assertFalse(ok)

        self.assertTrue(session.locked)
        good_req, _, _, _ = _build_client_pair_request(qr, session.pin)
        resp, ok = self.manager.process_pair_request(good_req)
        self.assertFalse(ok)
        self.assertIn("locked", resp["message"].lower())

    def test_replay_attempt_rejected(self) -> None:
        session = self.manager.start_pairing()
        qr = session.to_qr_payload("wss://signaling.onrender.com")
        req, _, _, _ = _build_client_pair_request(qr, session.pin)

        _, ok1 = self.manager.process_pair_request(req)
        self.assertTrue(ok1)

        resp2, ok2 = self.manager.process_pair_request(req)
        self.assertFalse(ok2)
        self.assertIn("already used", resp2["message"].lower())

    def test_invalid_revoked_expired_and_removed_tokens(self) -> None:
        self.store.add_device("dev_1", "Phone 1", "token-secret-1-abcdef")
        self.store.add_device("dev_2", "Phone 2", "token-secret-2-abcdef")

        self.assertFalse(self.store.verify_device_token("dev_1", "wrong-token"))
        self.assertFalse(self.store.verify_device_token("unknown", "token-secret-1-abcdef"))

        self.assertTrue(self.store.revoke_device("dev_1"))
        self.assertFalse(self.store.verify_device_token("dev_1", "token-secret-1-abcdef"))
        self.assertTrue(self.store.verify_device_token("dev_2", "token-secret-2-abcdef"))

        self.store._devices["dev_2"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        self.assertFalse(self.store.verify_device_token("dev_2", "token-secret-2-abcdef"))

        removed = self.store.remove_all_devices()
        self.assertEqual(removed, 2)
        self.assertEqual(self.store.list_devices(), [])

    def test_duplicate_device_id_rejected(self) -> None:
        self.store.add_device("dev_dup", "Phone A", "token-secret-a-123456")
        with self.assertRaises(ValueError):
            self.store.add_device("dev_dup", "Phone B", "token-secret-b-123456")

        session = self.manager.start_pairing()
        qr = session.to_qr_payload("wss://signaling.onrender.com")
        req, _, _, _ = _build_client_pair_request(qr, session.pin, device_id="dev_dup", device_name="Phone B")
        resp, ok = self.manager.process_pair_request(req)
        self.assertFalse(ok)
        self.assertIn("already registered", resp["message"].lower())

    def test_ed25519_host_identity_persists_and_recovers_safely(self) -> None:
        _, pub1, room1 = self.store.get_or_create_host_identity()
        reloaded = auth_manager.DeviceStore(self.store_path)
        _, pub2, room2 = reloaded.get_or_create_host_identity()
        self.assertEqual(pub1, pub2)
        self.assertEqual(room1, room2)
        self.assertEqual(len(room1), 32)

        # Corrupted key is safely replaced without losing paired devices.
        reloaded.add_device("dev_keep", "Keep Phone", "keep-token-123456")
        reloaded._host_private_key_b64 = "not-valid-base64!!!"
        reloaded.save()

        recovered = auth_manager.DeviceStore(self.store_path)
        _, pub3, room3 = recovered.get_or_create_host_identity()
        self.assertNotEqual(pub1, pub3)
        self.assertEqual(len(room3), 32)
        self.assertTrue(recovered.verify_device_token("dev_keep", "keep-token-123456"))


class TestPhase3SignalingAndAgentAuth(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = auth_manager.DeviceStore(Path(self._tmp.name) / "devices.json")
        self.token = "authorized-device-token-123456"
        self.store.add_device("dev_auth_1", "Pixel 8", self.token)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_unauthorized_signaling_requests_rejected(self) -> None:
        hub = signaling_server.SignalingHub()
        host_ws = _FakeWebSocket()
        bad_client_ws = _FakeWebSocket()
        pair_client_ws = _FakeWebSocket()

        room_id = await _join_legit_host(hub, host_ws, self.store, pairing_active=False)

        await hub._handle_join(
            bad_client_ws,
            {
                "type": "join",
                "room_id": room_id,
                "role": "client",
                "mode": "control",
                "device_id": "dev_auth_1",
                "auth_token": "invalid-token-000000",
            },
        )
        self.assertEqual(bad_client_ws.sent[-1], {"type": "error", "message": "Unauthorized device"})

        await hub._handle_join(
            pair_client_ws,
            {"type": "join", "room_id": room_id, "role": "client", "mode": "pair"},
        )
        self.assertEqual(pair_client_ws.sent[-1], {"type": "error", "message": "Pairing mode is not active"})

    async def test_authorized_reconnection_and_live_revocation(self) -> None:
        hub = signaling_server.SignalingHub()
        host_ws = _FakeWebSocket()
        client_ws = _FakeWebSocket()

        room_id = await _join_legit_host(hub, host_ws, self.store, pairing_active=False)
        await hub._handle_join(
            client_ws,
            {
                "type": "join",
                "room_id": room_id,
                "role": "client",
                "mode": "control",
                "device_id": "dev_auth_1",
                "auth_token": self.token,
            },
        )
        self.assertEqual(client_ws.sent[-1]["type"], "joined")

        await hub._handle_update_auth(
            host_ws,
            {
                "type": "update_auth",
                "room_id": room_id,
                "authorized_token_hashes": [],
                "pairing_active": False,
            },
        )
        self.assertTrue(client_ws.closed)
        self.assertEqual(client_ws.sent[-1], {"type": "error", "message": "Device access revoked"})

    async def test_agent_datachannel_requires_auth_before_commands(self) -> None:
        agent = webrtc_agent.WebRTCAgent("wss://example.onrender.com", store=self.store)
        channel = MagicMock()
        channel.readyState = "open"
        auth_state = {"authenticated": False, "device_id": None}

        with patch("webrtc_agent.execute_command") as mock_exec:
            await agent.handle_datachannel_message(channel, json.dumps({"cmd": "CLICK"}), auth_state)
            mock_exec.assert_not_called()
            self.assertEqual(
                json.loads(channel.send.call_args[0][0]),
                {"success": False, "message": "Authentication required"},
            )

        channel.send.reset_mock()
        await agent.handle_datachannel_message(
            channel,
            json.dumps({"type": "auth", "device_id": "dev_auth_1", "device_token": self.token}),
            auth_state,
        )
        self.assertTrue(auth_state["authenticated"])
        self.assertEqual(json.loads(channel.send.call_args[0][0])["status"], "connected")

        channel.send.reset_mock()
        with patch("webrtc_agent.execute_command", return_value=({"success": True, "command": "CLICK"}, 200)) as mock_exec:
            await agent.handle_datachannel_message(channel, json.dumps({"cmd": "CLICK"}), auth_state)
            mock_exec.assert_called_once()


class TestPhase34SelfCertifyingHostAuth(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = auth_manager.DeviceStore(Path(self._tmp.name) / "host1.json")
        self.priv, self.pub_bytes, self.room_id = self.store.get_or_create_host_identity()
        self.pub_b64 = base64.b64encode(self.pub_bytes).decode("ascii")
        self.token = "authorized-device-token-123456"
        self.store.add_device("dev_auth_1", "Pixel 8", self.token)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_legitimate_host_authenticates_via_agent_challenge_handler(self) -> None:
        hub = signaling_server.SignalingHub()
        host_ws = _FakeWebSocket()
        agent = webrtc_agent.WebRTCAgent("wss://example.onrender.com", store=self.store)
        agent.ws = host_ws

        challenge = await hub.issue_challenge(host_ws)
        await agent.handle_signaling_message(json.dumps({"type": "challenge", "challenge": challenge}))
        join_msg = host_ws.sent[-1]
        self.assertEqual(join_msg["type"], "join")
        self.assertEqual(join_msg["room_id"], self.room_id)

        await hub._handle_join(host_ws, join_msg)
        self.assertEqual(host_ws.sent[-1]["type"], "joined")

    async def test_attacker_guessing_room_or_using_different_pubkey_rejected(self) -> None:
        hub = signaling_server.SignalingHub()
        attacker_ws = _FakeWebSocket()
        attacker_priv = ed25519.Ed25519PrivateKey.generate()
        attacker_pub = attacker_priv.public_key().public_bytes(
            serialization.Encoding.Raw,
            serialization.PublicFormat.Raw,
        )

        # 1. Attacker guesses victim's room_id and signs with attacker's own key
        c1 = await hub.issue_challenge(attacker_ws)
        sig1 = auth_manager.sign_host_challenge(attacker_priv, c1, self.room_id)
        await hub._handle_join(
            attacker_ws,
            {
                "type": "join",
                "room_id": self.room_id,
                "role": "host",
                "host_pubkey": base64.b64encode(attacker_pub).decode("ascii"),
                "signature": sig1,
                "authorized_token_hashes": [],
                "pairing_active": True,
            },
        )
        self.assertEqual(attacker_ws.sent[-1], {"type": "error", "message": "Unauthorized host"})
        self.assertNotIn(self.room_id, hub.rooms)

        # 2. Attacker supplies victim's pubkey but signs with attacker's private key -> invalid signature
        c2 = await hub.issue_challenge(attacker_ws)
        sig2 = auth_manager.sign_host_challenge(attacker_priv, c2, self.room_id)
        await hub._handle_join(
            attacker_ws,
            {
                "type": "join",
                "room_id": self.room_id,
                "role": "host",
                "host_pubkey": self.pub_b64,
                "signature": sig2,
                "authorized_token_hashes": [],
                "pairing_active": True,
            },
        )
        self.assertEqual(attacker_ws.sent[-1], {"type": "error", "message": "Unauthorized host"})

    async def test_replayed_expired_and_cross_connection_challenges_rejected(self) -> None:
        hub = signaling_server.SignalingHub()

        # Replayed challenge on same connection
        ws1 = _FakeWebSocket()
        c1 = await hub.issue_challenge(ws1)
        sig1 = auth_manager.sign_host_challenge(self.priv, c1, self.room_id)
        join_msg = {
            "type": "join",
            "room_id": self.room_id,
            "role": "host",
            "host_pubkey": self.pub_b64,
            "signature": sig1,
            "authorized_token_hashes": [],
            "pairing_active": False,
        }
        await hub._handle_join(ws1, join_msg)
        self.assertEqual(ws1.sent[-1]["type"], "joined")

        # Replay same signed join
        await hub._handle_join(ws1, join_msg)
        self.assertEqual(ws1.sent[-1], {"type": "error", "message": "Challenge already used"})

        # Expired challenge
        ws2 = _FakeWebSocket()
        now = time.monotonic()
        c2 = await hub.issue_challenge(ws2, now=now)
        sig2 = auth_manager.sign_host_challenge(self.priv, c2, self.room_id)
        await hub._handle_join(
            ws2,
            {**join_msg, "signature": sig2},
            now=now + signaling_server.CHALLENGE_TTL_SECONDS + 1.0,
        )
        self.assertEqual(ws2.sent[-1], {"type": "error", "message": "Challenge expired"})

        # Challenge from another WebSocket connection
        ws3 = _FakeWebSocket()
        ws4 = _FakeWebSocket()
        c3 = await hub.issue_challenge(ws3)
        await hub.issue_challenge(ws4)
        sig_from_ws3 = auth_manager.sign_host_challenge(self.priv, c3, self.room_id)
        await hub._handle_join(ws4, {**join_msg, "signature": sig_from_ws3})
        self.assertEqual(ws4.sent[-1], {"type": "error", "message": "Unauthorized host"})

    async def test_concurrent_host_claims_and_reconnect_after_empty_room(self) -> None:
        hub = signaling_server.SignalingHub()
        legit_ws = _FakeWebSocket()
        attacker_ws = _FakeWebSocket()
        attacker_priv = ed25519.Ed25519PrivateKey.generate()
        attacker_pub = attacker_priv.public_key().public_bytes(
            serialization.Encoding.Raw,
            serialization.PublicFormat.Raw,
        )

        c_legit = await hub.issue_challenge(legit_ws)
        c_att = await hub.issue_challenge(attacker_ws)

        await asyncio.gather(
            hub._handle_join(
                legit_ws,
                {
                    "type": "join",
                    "room_id": self.room_id,
                    "role": "host",
                    "host_pubkey": self.pub_b64,
                    "signature": auth_manager.sign_host_challenge(self.priv, c_legit, self.room_id),
                    "authorized_token_hashes": [],
                    "pairing_active": False,
                },
            ),
            hub._handle_join(
                attacker_ws,
                {
                    "type": "join",
                    "room_id": self.room_id,
                    "role": "host",
                    "host_pubkey": base64.b64encode(attacker_pub).decode("ascii"),
                    "signature": auth_manager.sign_host_challenge(attacker_priv, c_att, self.room_id),
                    "authorized_token_hashes": [],
                    "pairing_active": True,
                },
            ),
        )
        self.assertIs(hub.rooms[self.room_id]["host"], legit_ws)

        # Host disconnects -> room becomes completely empty
        await hub._remove_peer(legit_ws, notify_other=True)
        self.assertEqual(hub.rooms, {})

        # Legitimate host reconnects after empty room
        legit_ws2 = _FakeWebSocket()
        await _join_legit_host(hub, legit_ws2, self.store, pairing_active=False)
        self.assertIs(hub.rooms[self.room_id]["host"], legit_ws2)

    async def test_two_independent_windows_installations(self) -> None:
        hub = signaling_server.SignalingHub()
        store2 = auth_manager.DeviceStore(Path(self._tmp.name) / "host2.json")
        ws1 = _FakeWebSocket()
        ws2 = _FakeWebSocket()

        room1 = await _join_legit_host(hub, ws1, self.store)
        room2 = await _join_legit_host(hub, ws2, store2)

        self.assertNotEqual(room1, room2)
        self.assertIs(hub.rooms[room1]["host"], ws1)
        self.assertIs(hub.rooms[room2]["host"], ws2)

    async def test_pairing_connection_flood_protection(self) -> None:
        hub = signaling_server.SignalingHub()
        legit_host = _FakeWebSocket()
        room_id = await _join_legit_host(hub, legit_host, self.store, pairing_active=True)

        for _ in range(signaling_server.MAX_PAIR_JOINS_PER_WINDOW):
            ws = _FakeWebSocket()
            await hub._handle_join(ws, {"type": "join", "room_id": room_id, "role": "client", "mode": "pair"})
            self.assertEqual(ws.sent[-1]["type"], "joined")

        flood_ws = _FakeWebSocket()
        await hub._handle_join(flood_ws, {"type": "join", "room_id": room_id, "role": "client", "mode": "pair"})
        self.assertEqual(flood_ws.sent[-1], {"type": "error", "message": "Pairing rate limit exceeded"})

    async def test_expired_and_revoked_tokens_rejected_during_active_datachannel(self) -> None:
        agent = webrtc_agent.WebRTCAgent("wss://example.onrender.com", store=self.store)
        fake_pc = AsyncMock()
        agent.pc = fake_pc
        channel = MagicMock()
        channel.readyState = "open"
        auth_state = {"authenticated": False, "device_id": None}

        await agent.handle_datachannel_message(
            channel,
            json.dumps({"type": "auth", "device_id": "dev_auth_1", "device_token": self.token}),
            auth_state,
        )
        self.assertTrue(auth_state["authenticated"])

        # Token expires mid-session
        self.store._devices["dev_auth_1"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        self.store.save()

        channel.send.reset_mock()
        with patch("webrtc_agent.execute_command") as mock_exec:
            await agent.handle_datachannel_message(channel, json.dumps({"cmd": "CLICK"}), auth_state)
            mock_exec.assert_not_called()
            self.assertEqual(
                json.loads(channel.send.call_args[0][0]),
                {"type": "auth_error", "message": "Device revoked or expired"},
            )
            self.assertFalse(auth_state["authenticated"])
            fake_pc.close.assert_awaited_once()

    async def test_expired_device_offer_rejected(self) -> None:
        self.store._devices["dev_auth_1"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        self.store.save()

        agent = webrtc_agent.WebRTCAgent("wss://example.onrender.com", store=self.store)
        agent.ws = AsyncMock()
        offer = json.dumps(
            {
                "type": "offer",
                "room_id": agent.room_id,
                "device_id": "dev_auth_1",
                "sdp": {"type": "offer", "sdp": "v=0"},
            }
        )
        await agent.handle_signaling_message(offer)
        self.assertIsNone(agent.pc)
        agent.ws.send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
