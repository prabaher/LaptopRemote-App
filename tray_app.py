"""Windows system tray application for Laptop Remote."""

from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pystray
from PIL import Image, ImageDraw

from agent_controller import AgentController
from auth_manager import DeviceStore
from instance_lock import SingleInstanceLock
import startup_manager
from tray_ui import MainThreadUIDispatcher

logger = logging.getLogger("tray_app")


def default_log_path() -> Path:
    env_path = os.environ.get("LAPTOP_REMOTE_LOG_PATH", "").strip()
    if env_path:
        return Path(env_path)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home()
    return base / "LaptopRemote" / "logs" / "agent.log"


def configure_logging(log_path: Path | None = None) -> Path:
    """Configure rotating file logging (safe in console=False windowed builds)."""
    target = log_path if log_path is not None else default_log_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    resolved_target = str(target.resolve())
    has_file_handler = any(
        isinstance(h, RotatingFileHandler) and getattr(h, "baseFilename", None) == resolved_target
        for h in root_logger.handlers
    )
    if not has_file_handler:
        file_handler = RotatingFileHandler(
            target, maxBytes=1_048_576, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        root_logger.addHandler(file_handler)

    if sys.stdout is not None and not any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler)
        for h in root_logger.handlers
    ):
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(fmt)
        root_logger.addHandler(stream_handler)

    return target

_STATUS_COLORS: dict[str, str] = {
    "connected": "#22c55e",
    "waiting": "#3b82f6",
    "connecting": "#f59e0b",
    "starting": "#f59e0b",
    "reconnecting": "#f59e0b",
    "stopped": "#64748b",
    "error": "#ef4444",
}


_HOST_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def validate_signaling_url(raw_url: str) -> str:
    """Validate a WebSocket signaling URL (ws:// or wss://) and return the trimmed string."""
    if not isinstance(raw_url, str):
        raise ValueError("Signaling URL must be a string.")
    url = raw_url.strip()
    if not url:
        raise ValueError("Signaling URL cannot be empty.")
    if any(ch.isspace() for ch in url):
        raise ValueError("Signaling URL cannot contain whitespace.")

    parsed = urlparse(url)
    if parsed.scheme not in ("ws", "wss"):
        raise ValueError("Signaling URL must start with ws:// or wss://.")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Signaling URL must not contain credentials or fragments.")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Signaling URL must include a valid hostname.")
    if ":" not in hostname:
        labels = hostname.split(".")
        if any(not _HOST_LABEL_RE.match(label) for label in labels):
            raise ValueError("Signaling URL contains an invalid hostname.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Signaling URL contains a malformed port.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Signaling URL port must be between 1 and 65535.")

    return url


def default_config_path() -> Path:
    env_path = os.environ.get("LAPTOP_REMOTE_CONFIG_PATH", "").strip()
    if env_path:
        return Path(env_path)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home()
    return base / "LaptopRemote" / "config.json"


def load_signaling_url(config_path: Path | None = None) -> str:
    """Load the signaling URL using explicit precedence:

    1. Saved user configuration in config.json (if present and valid).
    2. SIGNALING_URL environment variable (fallback when no saved config exists).
    3. Empty string (prompts user on first start/pair).
    """
    path = config_path if config_path is not None else default_config_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("signaling_url"), str):
                saved_url = data["signaling_url"].strip()
                if saved_url:
                    return validate_signaling_url(saved_url)
        except (OSError, ValueError):
            pass

    env_url = os.environ.get("SIGNALING_URL", "").strip()
    if env_url:
        try:
            return validate_signaling_url(env_url)
        except ValueError:
            return ""
    return ""


def save_signaling_url(url: str, config_path: Path | None = None) -> str:
    """Validate and persist the signaling URL to config.json without touching paired_devices.json."""
    validated = validate_signaling_url(url)
    path = config_path if config_path is not None else default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    existing: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError):
            existing = {}

    existing["signaling_url"] = validated
    path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    return validated


def create_status_icon(state: str = "stopped") -> Image.Image:
    """Generate a 64x64 tray icon reflecting the current connection status."""
    color = _STATUS_COLORS.get(state, _STATUS_COLORS["stopped"])
    img = Image.new("RGBA", (64, 64), (15, 20, 26, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((6, 10, 58, 44), radius=6, outline="#cbd5e1", width=3, fill="#1e293b")
    draw.rectangle((18, 48, 46, 54), fill="#cbd5e1")
    draw.ellipse((24, 19, 40, 35), fill=color)
    return img


class LaptopRemoteTrayApp:
    """Coordinates the pystray icon, context menu, and background AgentController."""

    def __init__(
        self,
        signaling_url: str = "",
        store: DeviceStore | None = None,
        instance_lock: SingleInstanceLock | None = None,
        config_path: Path | None = None,
        startup_ops: Any = None,
    ) -> None:
        self.config_path = config_path
        resolved_url = signaling_url or load_signaling_url(self.config_path)
        self.store = store if store is not None else DeviceStore()
        self.instance_lock = instance_lock if instance_lock is not None else SingleInstanceLock()
        self.startup_ops = startup_ops if startup_ops is not None else startup_manager
        self.controller = AgentController(
            signaling_url=resolved_url,
            store=self.store,
            on_status_change=self._on_status_change,
        )
        self.ui_dispatcher = MainThreadUIDispatcher()
        self.icon: Any = None

    def _on_status_change(self, state: str, detail: str) -> None:
        if self.icon is not None:
            try:
                self.icon.icon = create_status_icon(state)
                self.icon.title = f"Laptop Remote — {state.capitalize()}"
                self.icon.update_menu()
            except Exception:
                pass

    def _prompt_and_save_signaling_url(self, initial_url: str = "") -> str | None:
        from tray_ui import prompt_signaling_url, show_error_dialog

        raw_url = self.ui_dispatcher.dispatch_sync(prompt_signaling_url, initial_url)
        if raw_url is None:
            return None

        try:
            validated = validate_signaling_url(raw_url)
        except ValueError as exc:
            self.ui_dispatcher.dispatch_async(show_error_dialog, "Invalid Signaling URL", str(exc))
            return None

        if self.controller.is_running():
            self.controller.stop()

        save_signaling_url(validated, self.config_path)
        self.controller.signaling_url = validated
        return validated

    def start_remote_access(self, _icon: Any = None, _item: Any = None) -> None:
        if not self.controller.signaling_url:
            if not self._prompt_and_save_signaling_url():
                return
        self.controller.start()

    def stop_remote_access(self, _icon: Any = None, _item: Any = None) -> None:
        self.controller.stop()

    def change_signaling_url(self, _icon: Any = None, _item: Any = None) -> bool:
        updated = self._prompt_and_save_signaling_url(self.controller.signaling_url)
        return updated is not None

    def show_status(self, _icon: Any = None, _item: Any = None) -> None:
        from tray_ui import show_status_dialog

        status, detail = self.controller.get_status()
        devices = self.controller.list_devices()
        self.ui_dispatcher.dispatch_async(
            show_status_dialog,
            status,
            detail,
            self.controller.room_id,
            self.controller.signaling_url,
            len(devices),
        )

    def pair_new_device(self, _icon: Any = None, _item: Any = None) -> None:
        if not self.controller.signaling_url:
            if not self._prompt_and_save_signaling_url():
                return

        if not self.controller.is_running():
            self.controller.start()

        session, qr_payload = self.controller.start_pairing()
        from tray_ui import show_pairing_dialog

        self.ui_dispatcher.dispatch_async(
            show_pairing_dialog,
            qr_payload,
            session.pin,
            session.expires_at,
        )

    def manage_paired_devices(self, _icon: Any = None, _item: Any = None) -> None:
        from tray_ui import show_manage_devices_dialog

        self.ui_dispatcher.dispatch_async(
            show_manage_devices_dialog,
            self.controller.list_devices,
            self.controller.revoke_device,
            self.controller.remove_all_devices,
        )

    def is_startup_enabled(self) -> bool:
        try:
            return bool(self.startup_ops.is_startup_enabled())
        except Exception:
            return False

    def toggle_startup(self, _icon: Any = None, _item: Any = None) -> bool:
        new_state = not self.is_startup_enabled()
        try:
            result = bool(self.startup_ops.set_startup_enabled(new_state))
            logger.info("Windows startup %s", "enabled" if result else "disabled")
            if self.icon is not None:
                self.icon.update_menu()
            return result
        except Exception as exc:
            logger.exception("Failed to update Windows startup setting")
            from tray_ui import show_error_dialog

            self.ui_dispatcher.dispatch_async(
                show_error_dialog, "Startup Setting Error", f"Could not update startup setting: {exc}"
            )
            return self.is_startup_enabled()

    def exit_app(self, _icon: Any = None, _item: Any = None) -> None:
        self.controller.stop()
        self.ui_dispatcher.stop()
        self.instance_lock.release()
        if self.icon is not None:
            self.icon.stop()

    def build_menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(
                "Start Remote Access",
                self.start_remote_access,
                enabled=lambda _item: not self.controller.is_running(),
            ),
            pystray.MenuItem(
                "Stop Remote Access",
                self.stop_remote_access,
                enabled=lambda _item: self.controller.is_running(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Show Status", self.show_status),
            pystray.MenuItem("Change Signaling URL", self.change_signaling_url),
            pystray.MenuItem("Pair New Device", self.pair_new_device),
            pystray.MenuItem("Manage Paired Devices", self.manage_paired_devices),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Start with Windows",
                self.toggle_startup,
                checked=lambda _item: self.is_startup_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", self.exit_app),
        )

    def run(self, auto_start: bool = True) -> int:
        if not self.instance_lock.acquire():
            logger.warning("Another Laptop Remote instance is already running.")
            return 1

        try:
            self.icon = pystray.Icon(
                "LaptopRemote",
                create_status_icon("stopped"),
                "Laptop Remote — Stopped",
                menu=self.build_menu(),
            )
            if auto_start and self.controller.signaling_url:
                self.controller.start()
            elif auto_start and not self.controller.signaling_url and hasattr(self.icon, "run_detached"):
                self.ui_dispatcher.dispatch_async(lambda master=None: self.start_remote_access())
            if hasattr(self.icon, "run_detached"):
                self.icon.run_detached()
                self.ui_dispatcher.run_mainloop()
            else:
                self.icon.run()
            return 0
        finally:
            self.ui_dispatcher.stop()
            self.controller.stop()
            self.instance_lock.release()


def main() -> None:
    configure_logging()
    try:
        app = LaptopRemoteTrayApp()
        raise SystemExit(app.run())
    except SystemExit:
        raise
    except Exception:
        logger.exception("Fatal error in Laptop Remote agent")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
