"""Automated unit tests for command_executor and Flask /control endpoint."""

from __future__ import annotations

import sys
import types
import unittest
from unittest.mock import MagicMock


class _FakeFailSafeException(Exception):
    pass


def _install_fake_pyautogui() -> MagicMock:
    fake_mod = types.ModuleType("pyautogui")
    fake_mod.FAILSAFE = False
    fake_mod.FailSafeException = _FakeFailSafeException
    fake_mod.click = MagicMock()
    fake_mod.doubleClick = MagicMock()
    fake_mod.rightClick = MagicMock()
    fake_mod.moveRel = MagicMock()
    fake_mod.scroll = MagicMock()
    fake_mod.press = MagicMock()
    fake_mod.hotkey = MagicMock()
    sys.modules["pyautogui"] = fake_mod
    return fake_mod  # type: ignore[return-value]


_mock_pyautogui = _install_fake_pyautogui()

import command_executor  # noqa: E402

try:
    import app as flask_app_module  # noqa: E402
except ImportError:  # pragma: no cover - allows running executor tests if Flask isn't installed
    flask_app_module = None


class TestCommandExecutor(unittest.TestCase):
    def setUp(self) -> None:
        for attr in ("click", "doubleClick", "rightClick", "moveRel", "scroll", "press", "hotkey"):
            getattr(_mock_pyautogui, attr).reset_mock(side_effect=True)

    def test_failsafe_restored_on_import(self) -> None:
        self.assertTrue(_mock_pyautogui.FAILSAFE)

    def test_valid_mouse_clicks(self) -> None:
        for cmd, method in (
            ("CLICK", "click"),
            ("DOUBLE_CLICK", "doubleClick"),
            ("RIGHT_CLICK", "rightClick"),
        ):
            res, code = command_executor.execute_command({"cmd": cmd})
            self.assertEqual(code, 200)
            self.assertEqual(res, {"success": True, "command": cmd})
            getattr(_mock_pyautogui, method).assert_called_once_with(_pause=False)

    def test_valid_directional_mouse_controls(self) -> None:
        expected = {
            "UP_m": (0, -30),
            "DOWN_m": (0, 30),
            "LEFT_m": (-30, 0),
            "RIGHT_m": (30, 0),
        }
        for cmd, (dx, dy) in expected.items():
            _mock_pyautogui.moveRel.reset_mock()
            res, code = command_executor.execute_command({"cmd": cmd})
            self.assertEqual(code, 200)
            self.assertTrue(res["success"])
            _mock_pyautogui.moveRel.assert_called_once_with(dx, dy, _pause=False)

    def test_media_and_volume_key_mappings(self) -> None:
        expected = {
            "VOLUP": "volumeup",
            "VOLDOWN": "volumedown",
            "PLAY": "playpause",
            "FORWARD": "nexttrack",
            "BACKWARD": "prevtrack",
        }
        for cmd, key in expected.items():
            _mock_pyautogui.press.reset_mock()
            res, code = command_executor.execute_command({"cmd": cmd})
            self.assertEqual(code, 200)
            self.assertTrue(res["success"])
            _mock_pyautogui.press.assert_called_once_with(key, _pause=False)

    def test_arrow_key_mappings(self) -> None:
        for cmd, key in (("UP", "up"), ("DOWN", "down"), ("LEFT", "left"), ("RIGHT", "right")):
            _mock_pyautogui.press.reset_mock()
            res, code = command_executor.execute_command({"cmd": cmd})
            self.assertEqual(code, 200)
            self.assertTrue(res["success"])
            _mock_pyautogui.press.assert_called_once_with(key, _pause=False)

    def test_windows_hotkeys(self) -> None:
        expected = {
            "MINIMIZE": ("win", "m"),
            "MAXIMIZE": ("win", "shift", "m"),
            "ALT_TAB": ("alt", "tab"),
        }
        for cmd, keys in expected.items():
            _mock_pyautogui.hotkey.reset_mock()
            res, code = command_executor.execute_command({"cmd": cmd})
            self.assertEqual(code, 200)
            self.assertTrue(res["success"])
            _mock_pyautogui.hotkey.assert_called_once_with(*keys, _pause=False)

    def test_mouse_move_valid_and_clamped(self) -> None:
        res, code = command_executor.execute_command({"cmd": "MOUSE_MOVE", "dx": 12.6, "dy": -4.2})
        self.assertEqual(code, 200)
        _mock_pyautogui.moveRel.assert_called_once_with(13, -4, _pause=False)

        _mock_pyautogui.moveRel.reset_mock()
        res, code = command_executor.execute_command({"cmd": "MOUSE_MOVE", "dx": 99999, "dy": -99999})
        self.assertEqual(code, 200)
        limit = int(command_executor.MAX_MOUSE_DELTA)
        _mock_pyautogui.moveRel.assert_called_once_with(limit, -limit, _pause=False)

    def test_mouse_move_missing_params_noop(self) -> None:
        res, code = command_executor.execute_command({"cmd": "MOUSE_MOVE"})
        self.assertEqual(code, 200)
        _mock_pyautogui.moveRel.assert_not_called()

    def test_scroll_valid_and_clamped(self) -> None:
        res, code = command_executor.execute_command({"cmd": "SCROLL", "amount": 2.5})
        self.assertEqual(code, 200)
        _mock_pyautogui.scroll.assert_called_once_with(50, _pause=False)

        _mock_pyautogui.scroll.reset_mock()
        res, code = command_executor.execute_command({"cmd": "SCROLL", "amount": 100000})
        self.assertEqual(code, 200)
        max_units = int(command_executor.MAX_SCROLL_AMOUNT * command_executor.SCROLL_MULTIPLIER)
        _mock_pyautogui.scroll.assert_called_once_with(max_units, _pause=False)

    def test_scroll_missing_param_noop(self) -> None:
        res, code = command_executor.execute_command({"cmd": "SCROLL"})
        self.assertEqual(code, 200)
        _mock_pyautogui.scroll.assert_not_called()

    def test_nan_and_infinity_rejected(self) -> None:
        bad_values = [float("nan"), float("inf"), float("-inf"), "nan", "inf", "-inf"]
        for val in bad_values:
            res, code = command_executor.execute_command({"cmd": "MOUSE_MOVE", "dx": val, "dy": 0})
            self.assertEqual(code, 400)
            self.assertFalse(res["success"])

            res, code = command_executor.execute_command({"cmd": "SCROLL", "amount": val})
            self.assertEqual(code, 400)
            self.assertFalse(res["success"])

        _mock_pyautogui.moveRel.assert_not_called()
        _mock_pyautogui.scroll.assert_not_called()

    def test_invalid_parameter_types_rejected(self) -> None:
        for bad in (True, False, "abc", [], {}):
            res, code = command_executor.execute_command({"cmd": "MOUSE_MOVE", "dx": bad, "dy": 1})
            self.assertEqual(code, 400)
            res, code = command_executor.execute_command({"cmd": "SCROLL", "amount": bad})
            self.assertEqual(code, 400)

    def test_invalid_and_unknown_commands_rejected(self) -> None:
        for payload in (
            None,
            [],
            "CLICK",
            {},
            {"cmd": ""},
            {"cmd": 123},
            {"cmd": "UNKNOWN_CMD"},
            {"cmd": "eval('1+1')"},
        ):
            res, code = command_executor.execute_command(payload)
            self.assertEqual(code, 400)
            self.assertFalse(res["success"])

    def test_failsafe_and_internal_error_do_not_leak(self) -> None:
        _mock_pyautogui.click.side_effect = _FakeFailSafeException("corner")
        res, code = command_executor.execute_command({"cmd": "CLICK"})
        self.assertEqual(code, 409)
        self.assertEqual(res, {"success": False, "message": "Command aborted by failsafe"})

        _mock_pyautogui.click.side_effect = RuntimeError("secret internal path")
        res, code = command_executor.execute_command({"cmd": "CLICK"})
        self.assertEqual(code, 500)
        self.assertEqual(res, {"success": False, "message": "Command execution failed"})
        self.assertNotIn("secret internal path", res["message"])


@unittest.skipIf(flask_app_module is None, "Flask is not installed")
class TestFlaskApp(unittest.TestCase):
    def setUp(self) -> None:
        self.client = flask_app_module.app.test_client()
        _mock_pyautogui.click.reset_mock(side_effect=True)

    def test_debug_disabled(self) -> None:
        self.assertFalse(flask_app_module.app.debug)

    def test_status_endpoint(self) -> None:
        resp = self.client.get("/status")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "connected")
        self.assertIn("hostname", data)

    def test_invalid_json_payload_rejected(self) -> None:
        resp = self.client.post(
            "/control",
            data="{not valid json",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json(), {"success": False, "message": "Invalid JSON payload"})

    def test_valid_control_request(self) -> None:
        resp = self.client.post("/control", json={"cmd": "CLICK"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {"success": True, "command": "CLICK"})
        _mock_pyautogui.click.assert_called_once_with(_pause=False)


if __name__ == "__main__":
    unittest.main()
