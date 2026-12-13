"""Automated unit tests for Phase 2 (ICE config, signaling server, WebRTC agent)."""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


def _ensure_mock_dependencies() -> None:
    if "pyautogui" not in sys.modules:
        fake_gui = types.ModuleType("pyautogui")
        fake_gui.FAILSAFE = True
        fake_gui.FailSafeException = type("FailSafeException", (Exception,), {})
        for fn in ("click", "doubleClick", "rightClick", "moveRel", "scroll", "press", "hotkey"):
            setattr(fake_gui, fn, MagicMock())
        sys.modules["pyautogui"] = fake_gui

    try:
        import websockets  # noqa: F401
    except ImportError:
        fake_ws = types.ModuleType("websockets")
        fake_ws.ConnectionClosed = type("ConnectionClosed", (Exception,), {})
        fake_ws.connect = MagicMock()
        fake_ws.serve = MagicMock()
        fake_ws_server = types.ModuleType("websockets.server")
        fake_ws_server.WebSocketServerProtocol = object
        sys.modules["websockets"] = fake_ws
        sys.modules["websockets.server"] = fake_ws_server

    if "aiortc" not in sys.modules:
        fake_aiortc = types.ModuleType("aiortc")

        class _FakeRTCConfiguration:
            def __init__(self, iceServers=None) -> None:
                self.iceServers = iceServers or []

        class _FakeRTCIceServer:
            def __init__(self, urls=None, username=None, credential=None) -> None:
                self.urls = urls
                self.username = username
                self.credential = credential

        class _FakeRTCSessionDescription:
            def __init__(self, sdp: str, type: str) -> None:
                self.sdp = sdp
                self.type = type

        class _FakeRTCPeerConnection:
            def __init__(self, configuration=None) -> None:
                self.configuration = configuration
                self.connectionState = "new"
                self.localDescription = None
                self.remoteDescription = None
                self._handlers: dict[str, list] = {}

            def on(self, event: str):
                def decorator(fn):
                    self._handlers.setdefault(event, []).append(fn)
                    return fn

                return decorator

            async def setRemoteDescription(self, desc) -> None:
                self.remoteDescription = desc

            async def createAnswer(self):
                return _FakeRTCSessionDescription(sdp="v=0\r\nanswer", type="answer")

            async def setLocalDescription(self, desc) -> None:
                self.localDescription = desc

            async def addIceCandidate(self, candidate) -> None:
                self.last_candidate = candidate

            async def close(self) -> None:
                self.connectionState = "closed"

        fake_aiortc.RTCConfiguration = _FakeRTCConfiguration
        fake_aiortc.RTCIceServer = _FakeRTCIceServer
        fake_aiortc.RTCSessionDescription = _FakeRTCSessionDescription
        fake_aiortc.RTCPeerConnection = _FakeRTCPeerConnection

        fake_sdp = types.ModuleType("aiortc.sdp")
        fake_sdp.candidate_from_sdp = MagicMock(return_value=types.SimpleNamespace(sdpMid=None, sdpMLineIndex=None))

        sys.modules["aiortc"] = fake_aiortc
        sys.modules["aiortc.sdp"] = fake_sdp


_ensure_mock_dependencies()

import auth_manager  # noqa: E402
import rtc_config  # noqa: E402
import signaling_server  # noqa: E402
import webrtc_agent  # noqa: E402


class _FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.closed = False

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = True


class TestRTCConfig(unittest.TestCase):
    def test_default_stun_without_turn(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            servers = rtc_config.get_ice_server_dicts()
            self.assertEqual(len(servers), 1)
            self.assertEqual(servers[0]["urls"], list(rtc_config.DEFAULT_STUN_URLS))

    def test_custom_stun_and_turn_from_env(self) -> None:
        env = {
            "STUN_URLS": "stun:stun.example.org:3478",
            "TURN_URLS": "turn:turn.example.org:3478,turns:turn.example.org:5349",
            "TURN_USERNAME": "alice",
            "TURN_CREDENTIAL": "secret-cred",
        }
        with patch.dict(os.environ, env, clear=True):
            servers = rtc_config.get_ice_server_dicts()
            self.assertEqual(len(servers), 2)
            self.assertEqual(servers[0]["urls"], ["stun:stun.example.org:3478"])
            self.assertEqual(
                servers[1],
                {
                    "urls": ["turn:turn.example.org:3478", "turns:turn.example.org:5349"],
                    "username": "alice",
                    "credential": "secret-cred",
                },
            )


class TestSignalingValidation(unittest.TestCase):
    def test_valid_messages(self) -> None:
        valid_room = "a" * 32
        valid_payloads = [
            {"type": "ping"},
            {"type": "request_challenge"},
            {
                "type": "join",
                "room_id": valid_room,
                "role": "host",
                "host_pubkey": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                "signature": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==",
                "authorized_token_hashes": [],
                "pairing_active": False,
            },
            {"type": "offer", "room_id": "room-1234", "sdp": {"type": "offer", "sdp": "v=0"}},
            {"type": "answer", "room_id": "room-1234", "sdp": {"type": "answer", "sdp": "v=0"}},
            {
                "type": "ice_candidate",
                "room_id": "room-1234",
                "candidate": {"candidate": "candidate:1 1 UDP 1 1.2.3.4 5000 typ host"},
            },
            {"type": "leave", "room_id": "room-1234"},
        ]
        for payload in valid_payloads:
            parsed, err = signaling_server.validate_signaling_message(json.dumps(payload))
            self.assertIsNone(err)
            self.assertIsNotNone(parsed)

    def test_invalid_messages_rejected(self) -> None:
        invalid_raw = [
            b"binary",
            "{not json",
            "[]",
            json.dumps({"type": "control", "cmd": "CLICK", "room_id": "room-1234"}),
            json.dumps({"type": "join", "room_id": "bad", "role": "host"}),
            json.dumps({"type": "join", "room_id": "room-1234", "role": "admin"}),
            json.dumps({"type": "offer", "room_id": "room-1234", "sdp": "raw-string"}),
            json.dumps({"type": "ice_candidate", "room_id": "room-1234", "candidate": {}}),
            "x" * (signaling_server.MAX_MESSAGE_BYTES + 10),
        ]
        for raw in invalid_raw:
            parsed, err = signaling_server.validate_signaling_message(raw)
            self.assertIsNone(parsed)
            self.assertIsNotNone(err)

    def test_health_check_endpoint(self) -> None:
        resp = signaling_server._health_check("/health", None)
        self.assertIsNotNone(resp)
        self.assertEqual(resp[0], 200)
        self.assertEqual(resp[2], b'{"status":"ok"}')
        self.assertIsNone(signaling_server._health_check("/ws", None))

        mock_conn = MagicMock()
        mock_req = types.SimpleNamespace(path="/health?check=1")
        signaling_server._health_check(mock_conn, mock_req)
        mock_conn.respond.assert_called_once()
        self.assertEqual(mock_conn.respond.call_args[0][0], 200)

    def test_live_health_http_and_websocket_challenge(self) -> None:
        import asyncio
        import urllib.request
        import websockets

        async def _run() -> None:
            hub = signaling_server.SignalingHub()
            async with websockets.serve(
                hub.handle_connection,
                "127.0.0.1",
                0,
                process_request=signaling_server._health_check,
            ) as server:
                port = server.sockets[0].getsockname()[1]
                body = await asyncio.to_thread(
                    lambda: urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3).read().decode("utf-8")
                )
                self.assertIn('"status":"ok"', body)

                async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                    raw = await asyncio.wait_for(ws.recv(), timeout=3)
                    msg = json.loads(raw)
                    self.assertEqual(msg["type"], "challenge")
                    self.assertTrue(msg["challenge"])

        asyncio.run(_run())


class TestSignalingHub(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = auth_manager.DeviceStore(Path(self._tmp.name) / "devices.json")
        self.priv, self.pub_bytes, self.room_id = self.store.get_or_create_host_identity()
        self.pub_b64 = base64.b64encode(self.pub_bytes).decode("ascii")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_join_forward_and_disconnect(self) -> None:
        hub = signaling_server.SignalingHub()
        host_ws = _FakeWebSocket()
        client_ws = _FakeWebSocket()
        token = "valid-test-token-123456"
        token_hash = signaling_server._hash_token(token)

        challenge = await hub.issue_challenge(host_ws)
        sig = auth_manager.sign_host_challenge(self.priv, challenge, self.room_id)
        await hub._handle_join(
            host_ws,
            {
                "type": "join",
                "room_id": self.room_id,
                "role": "host",
                "mode": "control",
                "host_pubkey": self.pub_b64,
                "signature": sig,
                "authorized_token_hashes": [token_hash],
                "pairing_active": False,
            },
        )
        self.assertEqual(host_ws.sent[-1]["type"], "joined")
        self.assertEqual(host_ws.sent[-1]["room_id"], self.room_id)
        self.assertEqual(host_ws.sent[-1]["role"], "host")
        self.assertEqual(host_ws.sent[-1]["peer_present"], False)
        self.assertIn("ice_servers", host_ws.sent[-1])

        await hub._handle_join(
            client_ws,
            {
                "type": "join",
                "room_id": self.room_id,
                "role": "client",
                "mode": "control",
                "device_id": "dev_test_01",
                "auth_token": token,
            },
        )
        self.assertEqual(client_ws.sent[-1]["type"], "joined")
        self.assertEqual(client_ws.sent[-1]["room_id"], self.room_id)
        self.assertEqual(client_ws.sent[-1]["role"], "client")
        self.assertEqual(client_ws.sent[-1]["peer_present"], True)
        self.assertIn("ice_servers", client_ws.sent[-1])
        self.assertEqual(host_ws.sent[-1], {"type": "peer_joined", "room_id": self.room_id, "role": "client", "mode": "control"})

        offer_msg = {"type": "offer", "room_id": self.room_id, "sdp": {"type": "offer", "sdp": "v=0"}}
        await hub._forward_to_peer(client_ws, offer_msg)
        self.assertEqual(host_ws.sent[-1], offer_msg)

        await hub._remove_peer(client_ws, notify_other=True)
        self.assertEqual(host_ws.sent[-1], {"type": "peer_left", "room_id": self.room_id, "role": "client"})

        await hub._remove_peer(host_ws, notify_other=True)
        self.assertEqual(hub.rooms, {})

    async def test_forward_without_join_returns_error(self) -> None:
        hub = signaling_server.SignalingHub()
        stranger = _FakeWebSocket()
        await hub._forward_to_peer(stranger, {"type": "offer", "room_id": "room-1234", "sdp": {"type": "offer", "sdp": "v=0"}})
        self.assertEqual(stranger.sent[-1]["type"], "error")


class TestWebRTCAgent(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.store = auth_manager.DeviceStore(Path(self._tmp_dir.name) / "devices.json")
        self.store.add_device("dev_test_01", "Test Phone", "valid-test-token-123456")

    def tearDown(self) -> None:
        self._tmp_dir.cleanup()

    async def test_offer_creates_answer(self) -> None:
        agent = webrtc_agent.WebRTCAgent("wss://example.onrender.com", store=self.store)
        fake_ws = AsyncMock()
        agent.ws = fake_ws

        offer = json.dumps(
            {
                "type": "offer",
                "room_id": agent.room_id,
                "device_id": "dev_test_01",
                "sdp": {"type": "offer", "sdp": "v=0\r\noffer"},
            }
        )
        await agent.handle_signaling_message(offer)

        self.assertIsNotNone(agent.pc)
        fake_ws.send.assert_awaited_once()
        sent_payload = json.loads(fake_ws.send.call_args[0][0])
        self.assertEqual(sent_payload["type"], "answer")
        self.assertEqual(sent_payload["room_id"], agent.room_id)
        self.assertEqual(sent_payload["sdp"]["type"], "answer")

    async def test_peer_left_closes_peer_connection(self) -> None:
        agent = webrtc_agent.WebRTCAgent("wss://example.onrender.com", store=self.store)
        fake_pc = AsyncMock()
        agent.pc = fake_pc

        await agent.handle_signaling_message(json.dumps({"type": "peer_left", "room_id": agent.room_id}))
        fake_pc.close.assert_awaited_once()
        self.assertIsNone(agent.pc)

    async def test_datachannel_executes_valid_command_and_rejects_invalid(self) -> None:
        agent = webrtc_agent.WebRTCAgent("wss://example.onrender.com", store=self.store)
        channel = MagicMock()
        channel.readyState = "open"
        auth_state = {"authenticated": True, "device_id": "dev_test_01"}

        with patch("webrtc_agent.execute_command", return_value=({"success": True, "command": "CLICK"}, 200)) as mock_exec:
            await agent.handle_datachannel_message(channel, json.dumps({"cmd": "CLICK", "req_id": 7}), auth_state)
            mock_exec.assert_called_once_with({"cmd": "CLICK", "req_id": 7})
            sent = json.loads(channel.send.call_args[0][0])
            self.assertEqual(sent, {"success": True, "command": "CLICK", "req_id": 7})

        channel.send.reset_mock()
        await agent.handle_datachannel_message(channel, "{bad json", auth_state)
        sent_err = json.loads(channel.send.call_args[0][0])
        self.assertFalse(sent_err["success"])

        channel.send.reset_mock()
        await agent.handle_datachannel_message(channel, json.dumps({"type": "ping"}), auth_state)
        self.assertEqual(json.loads(channel.send.call_args[0][0]), {"type": "pong"})


if __name__ == "__main__":
    unittest.main()
