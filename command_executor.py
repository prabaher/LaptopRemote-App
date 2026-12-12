"""Centralized, validated PyAutoGUI command execution for Laptop Remote."""

from __future__ import annotations

import ctypes
import logging
import math
import subprocess
import sys
import threading
import time
from typing import Any

import pyautogui

logger = logging.getLogger(__name__)

# Restore PyAutoGUI corner failsafe protection.
pyautogui.FAILSAFE = True

# Input bounds to prevent extreme cursor jumps or scroll flooding.
MAX_MOUSE_DELTA = 500.0
MAX_SCROLL_AMOUNT = 50.0
SCROLL_MULTIPLIER = 20

_SIMPLE_PRESS_COMMANDS: dict[str, str] = {
    "VOLUP": "volumeup",
    "VOLDOWN": "volumedown",
    "PLAY": "playpause",
    "FORWARD": "nexttrack",
    "BACKWARD": "prevtrack",
    "UP": "up",
    "DOWN": "down",
    "LEFT": "left",
    "RIGHT": "right",
}

_DIRECTIONAL_MOUSE_OFFSETS: dict[str, tuple[int, int]] = {
    "UP_m": (0, -30),
    "DOWN_m": (0, 30),
    "LEFT_m": (-30, 0),
    "RIGHT_m": (30, 0),
}

_HOTKEY_COMMANDS: dict[str, tuple[str, ...]] = {
    "MINIMIZE": ("win", "m"),
    "MAXIMIZE": ("win", "shift", "m"),
    "ALT_TAB": ("alt", "tab"),
}

_MOUSE_CLICK_COMMANDS: dict[str, str] = {
    "CLICK": "click",
    "DOUBLE_CLICK": "doubleClick",
    "RIGHT_CLICK": "rightClick",
}

POWER_COMMANDS: frozenset[str] = frozenset({"SLEEP", "SHUTDOWN", "RESTART"})
POWER_COOLDOWN_SECONDS = 10.0

_power_lock = threading.Lock()
_power_in_flight = False
_last_power_action_ts = 0.0

ALLOWED_COMMANDS: frozenset[str] = frozenset(
    {
        *_SIMPLE_PRESS_COMMANDS.keys(),
        *_DIRECTIONAL_MOUSE_OFFSETS.keys(),
        *_HOTKEY_COMMANDS.keys(),
        *_MOUSE_CLICK_COMMANDS.keys(),
        *POWER_COMMANDS,
        "MOUSE_MOVE",
        "SCROLL",
    }
)


def _parse_finite_float(value: Any, default: float | None = None) -> float | None:
    """Parse a numeric value into a finite float, rejecting booleans, NaN, and Inf."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def _clamp(value: float, limit: float) -> float:
    """Clamp value symmetrically to [-limit, limit]."""
    return max(-limit, min(limit, value))


def _error(message: str, status_code: int = 400) -> tuple[dict[str, Any], int]:
    return {"success": False, "message": message}, status_code


def reset_power_state() -> None:
    """Reset power rate-limit and in-flight state (intended for tests)."""
    global _power_in_flight, _last_power_action_ts
    with _power_lock:
        _power_in_flight = False
        _last_power_action_ts = 0.0


def _trigger_windows_sleep() -> bool:
    """Invoke Win32 SetSuspendState(Hibernate=False, Force=False, DisableWake=False)."""
    powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
    result = powrprof.SetSuspendState(False, False, False)
    return bool(result)


def _run_fixed_windows_shutdown(args: list[str]) -> tuple[bool, str]:
    """Run fixed Windows shutdown.exe arguments without shell expansion."""
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        shell=False,
        check=False,
        timeout=10,
    )
    if proc.returncode == 0:
        return True, ""
    return False, (proc.stderr or proc.stdout or "shutdown command failed").strip()


def prepare_power_command(cmd: str) -> tuple[bool, dict[str, Any], int]:
    """Validate platform and rate-limit/duplicate guards for a power command."""
    global _power_in_flight, _last_power_action_ts
    if cmd not in POWER_COMMANDS:
        resp, code = _error("Unknown command", 400)
        return False, resp, code

    if sys.platform != "win32":
        resp, code = _error("Power controls are only supported on Windows", 501)
        return False, resp, code

    now = time.monotonic()
    with _power_lock:
        if _power_in_flight:
            resp, code = _error("A power command is already in progress", 429)
            return False, resp, code
        if _last_power_action_ts > 0.0 and (now - _last_power_action_ts) < POWER_COOLDOWN_SECONDS:
            resp, code = _error("Power command rate limit exceeded; please wait", 429)
            return False, resp, code
        _power_in_flight = True
        _last_power_action_ts = now

    return True, {"success": True, "command": cmd, "status": "acknowledged"}, 200


def execute_power_operation(cmd: str) -> tuple[dict[str, Any], int]:
    """Execute a pre-validated fixed Windows power operation."""
    global _power_in_flight
    try:
        if cmd == "SLEEP":
            ok = _trigger_windows_sleep()
            if not ok:
                logger.error("Windows sleep API returned failure")
                return _error("Failed to put laptop to sleep", 500)
            logger.info("Power operation completed: %s", cmd)
            return {"success": True, "command": cmd}, 200

        if cmd == "SHUTDOWN":
            ok, err_detail = _run_fixed_windows_shutdown(["shutdown", "/s", "/t", "2"])
            if not ok:
                logger.error("Windows shutdown failed: %s", err_detail)
                return _error("Failed to initiate shutdown", 500)
            logger.info("Power operation initiated: %s", cmd)
            return {"success": True, "command": cmd}, 200

        if cmd == "RESTART":
            ok, err_detail = _run_fixed_windows_shutdown(["shutdown", "/r", "/t", "2"])
            if not ok:
                logger.error("Windows restart failed: %s", err_detail)
                return _error("Failed to initiate restart", 500)
            logger.info("Power operation initiated: %s", cmd)
            return {"success": True, "command": cmd}, 200

        return _error("Unknown command", 400)
    except Exception:
        logger.exception("Unexpected error executing power command %s", cmd)
        return _error("Power command execution failed", 500)
    finally:
        with _power_lock:
            _power_in_flight = False


def execute_command(payload: Any) -> tuple[dict[str, Any], int]:
    """Validate and execute a remote-control command payload.

    Returns a (response_dict, http_status_code) tuple.
    """
    if not isinstance(payload, dict):
        return _error("Invalid command payload", 400)

    cmd = payload.get("cmd")
    if not isinstance(cmd, str) or not cmd:
        return _error("No command received", 400)

    if cmd not in ALLOWED_COMMANDS:
        return _error("Unknown command", 400)

    try:
        if cmd in _MOUSE_CLICK_COMMANDS:
            method_name = _MOUSE_CLICK_COMMANDS[cmd]
            getattr(pyautogui, method_name)(_pause=False)

        elif cmd == "MOUSE_MOVE":
            dx = _parse_finite_float(payload.get("dx"), default=0.0)
            dy = _parse_finite_float(payload.get("dy"), default=0.0)
            if dx is None or dy is None:
                return _error("Invalid mouse movement values", 400)

            move_x = int(round(_clamp(dx, MAX_MOUSE_DELTA)))
            move_y = int(round(_clamp(dy, MAX_MOUSE_DELTA)))
            if move_x != 0 or move_y != 0:
                pyautogui.moveRel(move_x, move_y, _pause=False)

        elif cmd == "SCROLL":
            amount = _parse_finite_float(payload.get("amount"), default=0.0)
            if amount is None:
                return _error("Invalid scroll amount", 400)

            clamped_amount = _clamp(amount, MAX_SCROLL_AMOUNT)
            scroll_units = int(round(clamped_amount * SCROLL_MULTIPLIER))
            if scroll_units != 0:
                pyautogui.scroll(scroll_units, _pause=False)

        elif cmd in _DIRECTIONAL_MOUSE_OFFSETS:
            dx_off, dy_off = _DIRECTIONAL_MOUSE_OFFSETS[cmd]
            pyautogui.moveRel(dx_off, dy_off, _pause=False)

        elif cmd in _SIMPLE_PRESS_COMMANDS:
            pyautogui.press(_SIMPLE_PRESS_COMMANDS[cmd], _pause=False)

        elif cmd in _HOTKEY_COMMANDS:
            pyautogui.hotkey(*_HOTKEY_COMMANDS[cmd], _pause=False)

        elif cmd in POWER_COMMANDS:
            ok, prep_resp, prep_code = prepare_power_command(cmd)
            if not ok:
                return prep_resp, prep_code
            return execute_power_operation(cmd)

        return {"success": True, "command": cmd}, 200

    except pyautogui.FailSafeException:
        logger.warning("PyAutoGUI failsafe triggered during command %s", cmd)
        return _error("Command aborted by failsafe", 409)

    except Exception:
        logger.exception("Unexpected error executing command %s", cmd)
        return _error("Command execution failed", 500)
