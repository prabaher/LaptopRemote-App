import asyncio
import base64
import hashlib
import hmac
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import auth_manager
import rtc_config
from signaling_server import SignalingHub
from webrtc_agent import WebRTCAgent


class DummyWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))

    async def close(self, code: int = 1000, reason: str = "") -> None:
        pass


class TestTurnRestAndIceConfig(unittest.TestCase):
    def test_turn_rest_credentials_time_limited_and_secret_not_exposed(self) -> None:
        env = {
            "STUN_URLS": "stun:stun.example.com:3478",
            "TURN_URLS": (
                "turn:turn.example.com:3478?transport=udp,"
                "turn:turn.example.com:3478?transport=tcp,"
                "turns:turn.example.com:5349?transport=tcp"
            ),
            "TURN_STATIC_SECRET": "super-secret-render-key",
            "TURN_TTL_SECONDS": "1200",
        }
        with patch.dict(os.environ, env, clear=True):
            servers = rtc_config.get_ice_server_dicts(role_label="client", now_ts=1700000000)

        self.assertEqual(len(servers), 2)
        self.assertEqual(servers[0]["urls"], ["stun:stun.example.com:3478"])
        turn = servers[1]
        self.assertEqual(len(turn["urls"]), 3)
        self.assertTrue(turn["username"].startswith("1700001200:client-"))
        expected_cred = base64.b64encode(
            hmac.new(
                b"super-secret-render-key",
                turn["username"].encode("utf-8"),
                hashlib.sha1,
            ).digest()
        ).decode("ascii")
        self.assertEqual(turn["credential"], expected_cred)
        self.assertNotIn("super-secret-render-key", json.dumps(servers))

    def test_ttl_clamped_and_malformed_urls_ignored(self) -> None:
        env = {
            "STUN_URLS": "http://not-stun, stun:stun.l.google.com:19302",
            "TURN_URLS": "ftp://bad, turn:relay.example.com:3478?transport=udp",
            "TURN_STATIC_SECRET": "sec",
            "TURN_TTL_SECONDS": "5",  # below MIN_TURN_TTL_SECONDS (60)
        }
        with patch.dict(os.environ, env, clear=True):
            servers = rtc_config.get_ice_server_dicts(now_ts=1000)

        self.assertEqual(servers[0]["urls"], ["stun:stun.l.google.com:19302"])
        self.assertEqual(servers[1]["urls"], ["turn:relay.example.com:3478?transport=udp"])
        self.assertTrue(servers[1]["username"].startswith("1060:"))

    def test_missing_turn_falls_back_to_default_stun(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            servers = rtc_config.get_ice_server_dicts()
        self.assertEqual(len(servers), 1)
        self.assertEqual(servers[0]["urls"], list(rtc_config.DEFAULT_STUN_URLS))

    def test_sanitize_ice_servers_and_precedence(self) -> None:
        sanitized = rtc_config.sanitize_ice_servers(
            [
                {"urls": ["http://evil.com", "turn:ok.example.com:3478"], "username": "u1", "credential": "c1"},
                {"urls": "bad-url"},
                "not-a-dict",
            ]
        )
        self.assertEqual(
            sanitized,
            [{"urls": ["turn:ok.example.com:3478"], "username": "u1", "credential": "c1"}],
        )

        # Without local TURN_URLS override, signaling-provided TURN is used
        with patch.dict(os.environ, {}, clear=True):
            cfg = rtc_config.build_aiortc_config(sanitized)
            self.assertEqual(cfg.iceServers[0].urls, ["turn:ok.example.com:3478"])

        # With local TURN_URLS override, local env wins over signaling
        with patch.dict(
            os.environ,
            {"TURN_URLS": "turn:local-dev.example.com:3478", "TURN_USERNAME": "dev", "TURN_CREDENTIAL": "devpw"},
            clear=True,
        ):
            cfg_local = rtc_config.build_aiortc_config(sanitized)
            self.assertEqual(cfg_local.iceServers[1].urls, ["turn:local-dev.example.com:3478"])


class TestSignalingIceAuthBoundaries(unittest.TestCase):
    def test_ice_servers_distributed_only_to_authenticated_control_peers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = auth_manager.DeviceStore(Path(tmp) / "paired.json")
            priv, pub_bytes, room_id = store.get_or_create_host_identity()
            pub_b64 = base64.b64encode(pub_bytes).decode("ascii")
            store.add_device("dev-1", "Phone", "valid-device-token-123456")

            hub = SignalingHub()
            host_ws = DummyWS()
            client_ws = DummyWS()
            pair_ws = DummyWS()

            env = {
                "TURN_URLS": "turns:turn.example.com:5349?transport=tcp",
                "TURN_STATIC_SECRET": "top-secret-hmac-key",
            }

            async def _run() -> None:
                with patch.dict(os.environ, env, clear=True):
                    ch_host = await hub.issue_challenge(host_ws)
                    sig = auth_manager.sign_host_challenge(priv, ch_host, room_id)
                    await hub._handle_join(
                        host_ws,
                        {
                            "type": "join",
                            "room_id": room_id,
                            "role": "host",
                            "host_pubkey": pub_b64,
                            "signature": sig,
                            "authorized_token_hashes": store.active_token_hashes(),
                            "pairing_active": True,
                        },
                    )
                    await hub._handle_join(
                        client_ws,
                        {
                            "type": "join",
                            "room_id": room_id,
                            "role": "client",
                            "mode": "control",
                            "device_id": "dev-1",
                            "auth_token": "valid-device-token-123456",
                        },
                    )
                    await hub._handle_join(
                        pair_ws,
                        {"type": "join", "room_id": room_id, "role": "client", "mode": "pair"},
                    )

            asyncio.run(_run())

            host_joined = next(m for m in host_ws.sent if m.get("type") == "joined")
            client_joined = next(m for m in client_ws.sent if m.get("type") == "joined")
            pair_joined = next(m for m in pair_ws.sent if m.get("type") == "joined")

            self.assertIn("ice_servers", host_joined)
            self.assertIn("ice_servers", client_joined)
            self.assertNotIn("ice_servers", pair_joined)
            self.assertNotIn("top-secret-hmac-key", json.dumps(host_joined))
            self.assertNotIn("top-secret-hmac-key", json.dumps(client_joined))


class TestWebRTCAgentDiagnostics(unittest.TestCase):
    def test_candidate_summary_and_joined_ice_capture(self) -> None:
        sdp = (
            "v=0\r\n"
            "a=candidate:1 1 udp 2122260223 192.168.1.10 50000 typ host\r\n"
            "a=candidate:2 1 udp 1686052607 203.0.113.5 50001 typ srflx raddr 192.168.1.10 rport 50000\r\n"
            "a=candidate:3 1 udp 41885439 198.51.100.2 50002 typ relay raddr 203.0.113.5 rport 50001\r\n"
        )
        counts = WebRTCAgent._summarize_sdp_candidates(sdp)
        self.assertEqual(counts, {"host": 1, "srflx": 1, "relay": 1})
        self.assertEqual(
            WebRTCAgent._extract_candidate_type("candidate:3 1 udp 41885439 198.51.100.2 50002 typ relay"),
            "relay",
        )

        with tempfile.TemporaryDirectory() as tmp:
            store = auth_manager.DeviceStore(Path(tmp) / "paired.json")
            agent = WebRTCAgent(signaling_url="wss://example.onrender.com", store=store)
            asyncio.run(
                agent.handle_signaling_message(
                    json.dumps(
                        {
                            "type": "joined",
                            "room_id": agent.room_id,
                            "role": "host",
                            "ice_servers": [
                                {"urls": ["turns:relay.example.com:5349"], "username": "u", "credential": "c"}
                            ],
                        }
                    )
                )
            )
            self.assertEqual(len(agent._signaling_ice_servers), 1)
            self.assertEqual(agent._signaling_ice_servers[0]["urls"], ["turns:relay.example.com:5349"])


if __name__ == "__main__":
    unittest.main()
