"""Centralized, validated PyAutoGUI command execution for Laptop Remote."""

from __future__ import annotations

import logging
import math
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

ALLOWED_COMMANDS: frozenset[str] = frozenset(
    {
        *_SIMPLE_PRESS_COMMANDS.keys(),
        *_DIRECTIONAL_MOUSE_OFFSETS.keys(),
        *_HOTKEY_COMMANDS.keys(),
        *_MOUSE_CLICK_COMMANDS.keys(),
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

        return {"success": True, "command": cmd}, 200

    except pyautogui.FailSafeException:
        logger.warning("PyAutoGUI failsafe triggered during command %s", cmd)
        return _error("Command aborted by failsafe", 409)

    except Exception:
        logger.exception("Unexpected error executing command %s", cmd)
        return _error("Command execution failed", 500)
