import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import auth_manager
import command_executor
from webrtc_agent import WebRTCAgent


class DummyChannel:
    def __init__(self) -> None:
        self.readyState = "open"
        self.sent: list[dict] = []

    def send(self, data: str) -> None:
        self.sent.append(json.loads(data))


class TestPowerCommands(unittest.TestCase):
    def setUp(self) -> None:
        command_executor.reset_power_state()

    def tearDown(self) -> None:
        command_executor.reset_power_state()

    def test_sleep_allowlisted_and_mocked(self) -> None:
        with patch.object(sys, "platform", "win32"), patch.object(
            command_executor, "_trigger_windows_sleep", return_value=True
        ) as mock_sleep:
            resp, code = command_executor.execute_command({"cmd": "SLEEP"})
        self.assertEqual(code, 200)
        self.assertTrue(resp["success"])
        self.assertEqual(resp["command"], "SLEEP")
        mock_sleep.assert_called_once_with()

    def test_shutdown_uses_fixed_args_and_no_shell(self) -> None:
        with patch.object(sys, "platform", "win32"), patch.object(
            command_executor.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
        ) as mock_run:
            resp, code = command_executor.execute_command(
                {"cmd": "SHUTDOWN", "args": "/a", "delay": 999, "exe": "cmd.exe"}
            )
        self.assertEqual(code, 200)
        self.assertTrue(resp["success"])
        mock_run.assert_called_once()
        args, kwargs = mock_run.call_args
        self.assertEqual(args[0], ["shutdown", "/s", "/t", "2"])
        self.assertFalse(kwargs.get("shell", False))

    def test_restart_uses_fixed_args_and_no_shell(self) -> None:
        with patch.object(sys, "platform", "win32"), patch.object(
            command_executor.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
        ) as mock_run:
            resp, code = command_executor.execute_command({"cmd": "RESTART"})
        self.assertEqual(code, 200)
        self.assertTrue(resp["success"])
        args, kwargs = mock_run.call_args
        self.assertEqual(args[0], ["shutdown", "/r", "/t", "2"])
        self.assertFalse(kwargs.get("shell", False))

    def test_unknown_and_arbitrary_power_commands_rejected(self) -> None:
        for bad_cmd in ("HIBERNATE", "POWEROFF", "shutdown /s", "SLEEP; calc.exe"):
            resp, code = command_executor.execute_command({"cmd": bad_cmd})
            self.assertEqual(code, 400)
            self.assertFalse(resp["success"])
            self.assertEqual(resp["message"], "Unknown command")

    def test_duplicate_in_flight_request_rejected(self) -> None:
        with patch.object(sys, "platform", "win32"):
            ok, _, code = command_executor.prepare_power_command("SLEEP")
            self.assertTrue(ok)
            self.assertEqual(code, 200)

            ok2, resp2, code2 = command_executor.prepare_power_command("SHUTDOWN")
            self.assertFalse(ok2)
            self.assertEqual(code2, 429)
            self.assertFalse(resp2["success"])

    def test_rate_limiting_cooldown_enforced(self) -> None:
        with patch.object(sys, "platform", "win32"), patch.object(
            command_executor, "_trigger_windows_sleep", return_value=True
        ):
            resp1, code1 = command_executor.execute_command({"cmd": "SLEEP"})
            self.assertEqual(code1, 200)
            self.assertTrue(resp1["success"])

            resp2, code2 = command_executor.execute_command({"cmd": "RESTART"})
            self.assertEqual(code2, 429)
            self.assertFalse(resp2["success"])

    def test_windows_api_failure_handled_safely(self) -> None:
        with patch.object(sys, "platform", "win32"), patch.object(
            command_executor, "_trigger_windows_sleep", return_value=False
        ):
            resp, code = command_executor.execute_command({"cmd": "SLEEP"})
        self.assertEqual(code, 500)
        self.assertFalse(resp["success"])

        command_executor.reset_power_state()
        with patch.object(sys, "platform", "win32"), patch.object(
            command_executor.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=5, stdout="", stderr="Access is denied"),
        ):
            resp2, code2 = command_executor.execute_command({"cmd": "SHUTDOWN"})
        self.assertEqual(code2, 500)
        self.assertFalse(resp2["success"])
        self.assertNotIn("Access is denied", resp2["message"])

    def test_unsupported_platform_rejected(self) -> None:
        with patch.object(sys, "platform", "linux"):
            resp, code = command_executor.execute_command({"cmd": "SLEEP"})
        self.assertEqual(code, 501)
        self.assertFalse(resp["success"])


class TestWebRTCPowerAuthorization(unittest.TestCase):
    def setUp(self) -> None:
        command_executor.reset_power_state()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = auth_manager.DeviceStore(Path(self.tmp.name) / "paired.json")
        self.agent = WebRTCAgent(
            signaling_url="ws://127.0.0.1:8765",
            store=self.store,
        )

    def tearDown(self) -> None:
        command_executor.reset_power_state()
        self.tmp.cleanup()

    def test_unauthenticated_power_command_rejected(self) -> None:
        ch = DummyChannel()
        auth_state = {"authenticated": False, "device_id": None}
        with patch("webrtc_agent.execute_power_operation") as mock_power:
            asyncio.run(
                self.agent.handle_datachannel_message(
                    ch, json.dumps({"cmd": "SHUTDOWN", "req_id": 1}), auth_state
                )
            )
        mock_power.assert_not_called()
        self.assertEqual(ch.sent[-1]["success"], False)
        self.assertEqual(ch.sent[-1]["message"], "Authentication required")

    def test_invalid_datachannel_message_rejected(self) -> None:
        ch = DummyChannel()
        auth_state = {"authenticated": True, "device_id": "dev-1"}
        with patch.object(self.store, "is_device_authorized", return_value=True), patch(
            "webrtc_agent.execute_power_operation"
        ) as mock_power:
            asyncio.run(self.agent.handle_datachannel_message(ch, "{bad json", auth_state))
        mock_power.assert_not_called()
        self.assertEqual(ch.sent[-1]["success"], False)

    def test_authenticated_power_command_acknowledges_before_execution(self) -> None:
        ch = DummyChannel()
        auth_state = {"authenticated": True, "device_id": "dev-1"}
        events: list[str] = []

        def fake_send(channel, payload):
            events.append("ack_sent")
            DummyChannel.send(channel, json.dumps(payload))

        def fake_exec(cmd):
            events.append(f"exec:{cmd}")
            return {"success": True, "command": cmd}, 200

        async def _run():
            with patch.object(sys, "platform", "win32"), patch.object(
                self.store, "is_device_authorized", return_value=True
            ), patch.object(self.agent, "_send_channel_json", side_effect=fake_send), patch(
                "webrtc_agent.execute_power_operation", side_effect=fake_exec
            ):
                await self.agent.handle_datachannel_message(
                    ch, json.dumps({"cmd": "RESTART", "req_id": 42}), auth_state
                )
                await asyncio.sleep(0.1)

        asyncio.run(_run())
        self.assertEqual(events, ["ack_sent", "exec:RESTART"])
        self.assertEqual(ch.sent[-1]["success"], True)
        self.assertEqual(ch.sent[-1]["status"], "acknowledged")
        self.assertEqual(ch.sent[-1]["req_id"], 42)


if __name__ == "__main__":
    unittest.main()
