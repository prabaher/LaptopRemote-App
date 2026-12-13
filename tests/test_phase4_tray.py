"""Automated unit tests for Phase 4 (Background agent, single-instance lock, system tray)."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


def _install_tray_mocks() -> None:
    if "pystray" not in sys.modules:
        fake_pystray = types.ModuleType("pystray")

        class _FakeMenuItem:
            def __init__(self, text, action=None, enabled=True, checked=None, **_kwargs) -> None:
                self.text = text
                self.action = action
                self.enabled = enabled
                self.checked = checked

        class _FakeMenu:
            SEPARATOR = "---"

            def __init__(self, *items) -> None:
                self.items = items

        class _FakeIcon:
            def __init__(self, name, icon=None, title="", menu=None) -> None:
                self.name = name
                self.icon = icon
                self.title = title
                self.menu = menu
                self.stopped = False
                self.menu_updated = False

            def run(self) -> None:
                pass

            def stop(self) -> None:
                self.stopped = True

            def update_menu(self) -> None:
                self.menu_updated = True

        fake_pystray.Icon = _FakeIcon
        fake_pystray.Menu = _FakeMenu
        fake_pystray.MenuItem = _FakeMenuItem
        sys.modules["pystray"] = fake_pystray

    if "PIL" not in sys.modules:
        fake_pil = types.ModuleType("PIL")
        fake_image = types.ModuleType("PIL.Image")
        fake_draw = types.ModuleType("PIL.ImageDraw")
        fake_tk = types.ModuleType("PIL.ImageTk")

        fake_image.Image = type("Image", (), {})
        fake_image.new = MagicMock(return_value=MagicMock())
        fake_draw.Draw = MagicMock(return_value=MagicMock())
        fake_tk.PhotoImage = MagicMock(return_value=MagicMock())

        fake_pil.Image = fake_image
        fake_pil.ImageDraw = fake_draw
        fake_pil.ImageTk = fake_tk
        sys.modules["PIL"] = fake_pil
        sys.modules["PIL.Image"] = fake_image
        sys.modules["PIL.ImageDraw"] = fake_draw
        sys.modules["PIL.ImageTk"] = fake_tk


_install_tray_mocks()

import agent_controller  # noqa: E402
import auth_manager  # noqa: E402
import instance_lock  # noqa: E402
import tray_app  # noqa: E402
import tray_ui  # noqa: E402


class _FakeAgent:
    def __init__(self, signaling_url: str, store: auth_manager.DeviceStore, on_status=None) -> None:
        self.signaling_url = signaling_url
        self.store = store
        self._on_status = on_status
        self._stop_event = asyncio.Event()
        _, _, derived_room = store.get_or_create_host_identity()
        self.pairing_manager = auth_manager.PairingManager(store, room_id=derived_room)
        self.revoked_live: list[str] = []
        self.removed_all_live = False

    async def run_forever(self) -> None:
        if self._on_status:
            self._on_status("connecting", "Connecting...")
            self._on_status("waiting", "Waiting for paired device")
        await self._stop_event.wait()
        if self._on_status:
            self._on_status("stopped", "Remote access stopped")

    def stop(self) -> None:
        self._stop_event.set()

    async def close_peer_connection(self) -> None:
        pass

    async def start_pairing_live(self) -> auth_manager.PairingSession:
        return self.pairing_manager.start_pairing()

    async def revoke_device_live(self, device_id: str) -> bool:
        self.revoked_live.append(device_id)
        return self.store.revoke_device(device_id)

    async def remove_all_devices_live(self) -> int:
        self.removed_all_live = True
        return self.store.remove_all_devices()


class TestSingleInstanceLock(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.lock_path = Path(self._tmp.name) / "agent.lock"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_duplicate_instance_blocked_and_released(self) -> None:
        lock1 = instance_lock.SingleInstanceLock(self.lock_path)
        lock2 = instance_lock.SingleInstanceLock(self.lock_path)

        self.assertTrue(lock1.acquire())
        self.assertFalse(lock2.acquire())

        lock1.release()
        self.assertTrue(lock2.acquire())
        lock2.release()


class TestAgentController(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = auth_manager.DeviceStore(Path(self._tmp.name) / "devices.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_start_stop_and_duplicate_start_ignored(self) -> None:
        statuses: list[tuple[str, str]] = []
        ctrl = agent_controller.AgentController(
            signaling_url="wss://example.onrender.com",
            store=self.store,
            on_status_change=lambda s, d: statuses.append((s, d)),
            agent_factory=_FakeAgent,
        )

        self.assertTrue(ctrl.start())
        self.assertTrue(ctrl.is_running())
        self.assertFalse(ctrl.start())

        self.assertTrue(ctrl.stop())
        self.assertFalse(ctrl.is_running())
        self.assertEqual(ctrl.get_status()[0], "stopped")
        self.assertIn("waiting", [s for s, _ in statuses])

    def test_network_disconnection_and_reconnect_recovery(self) -> None:
        statuses: list[tuple[str, str]] = []

        class _ReconnectingAgent(_FakeAgent):
            async def run_forever(self) -> None:
                if self._on_status:
                    self._on_status("connecting", "Connecting...")
                    self._on_status("reconnecting", "Reconnecting in 1s...")
                    await asyncio.sleep(0.02)
                    self._on_status("waiting", "Waiting for paired device")
                await self._stop_event.wait()

        ctrl = agent_controller.AgentController(
            signaling_url="wss://example.onrender.com",
            store=self.store,
            on_status_change=lambda s, d: statuses.append((s, d)),
            agent_factory=_ReconnectingAgent,
        )
        ctrl.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and "waiting" not in [s for s, _ in statuses]:
            time.sleep(0.01)
        ctrl.stop()

        state_names = [s for s, _ in statuses]
        self.assertIn("reconnecting", state_names)
        self.assertIn("waiting", state_names)

    def test_pairing_and_device_management(self) -> None:
        ctrl = agent_controller.AgentController(
            signaling_url="wss://example.onrender.com",
            store=self.store,
            agent_factory=_FakeAgent,
        )
        self.store.add_device("dev_a", "Pixel 8", "token-secret-a-123456")
        self.store.add_device("dev_b", "Galaxy S24", "token-secret-b-123456")

        ctrl.start()
        try:
            session, qr_payload = ctrl.start_pairing()
            self.assertEqual(len(session.pin), 6)
            self.assertEqual(qr_payload["room_id"], ctrl.room_id)
            self.assertNotIn("host_private_key", qr_payload)

            devices = ctrl.list_devices()
            self.assertEqual(len(devices), 2)

            self.assertTrue(ctrl.revoke_device("dev_a"))
            self.assertFalse(self.store.verify_device_token("dev_a", "token-secret-a-123456"))

            removed = ctrl.remove_all_devices()
            self.assertEqual(removed, 2)
            self.assertEqual(ctrl.list_devices(), [])
        finally:
            ctrl.stop()


class TestTrayApp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = auth_manager.DeviceStore(Path(self._tmp.name) / "devices.json")
        self.lock_path = Path(self._tmp.name) / "tray.lock"
        self.config_path = Path(self._tmp.name) / "config.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tray_startup_menu_status_and_exit(self) -> None:
        lock = instance_lock.SingleInstanceLock(self.lock_path)
        app = tray_app.LaptopRemoteTrayApp(
            signaling_url="wss://example.onrender.com",
            store=self.store,
            instance_lock=lock,
            config_path=self.config_path,
        )
        app.controller._agent_factory = _FakeAgent

        menu = app.build_menu()
        labels = [getattr(item, "text", item) for item in menu.items]
        for expected in (
            "Start Remote Access",
            "Stop Remote Access",
            "Show Status",
            "Change Signaling URL",
            "Pair New Device",
            "Manage Paired Devices",
            "Exit",
        ):
            self.assertIn(expected, labels)

        self.assertEqual(app.run(auto_start=True), 0)
        self.assertFalse(app.controller.is_running())

        # Re-acquire lock to verify run() released it cleanly on exit
        self.assertTrue(lock.acquire())
        lock.release()

    def test_tray_blocks_duplicate_instance(self) -> None:
        held_lock = instance_lock.SingleInstanceLock(self.lock_path)
        self.assertTrue(held_lock.acquire())
        try:
            dup_lock = instance_lock.SingleInstanceLock(self.lock_path)
            app = tray_app.LaptopRemoteTrayApp(
                signaling_url="wss://example.onrender.com",
                store=self.store,
                instance_lock=dup_lock,
                config_path=self.config_path,
            )
            self.assertEqual(app.run(auto_start=False), 1)
        finally:
            held_lock.release()

    def test_tray_start_stop_and_exit_actions(self) -> None:
        lock = instance_lock.SingleInstanceLock(self.lock_path)
        app = tray_app.LaptopRemoteTrayApp(
            signaling_url="wss://example.onrender.com",
            store=self.store,
            instance_lock=lock,
            config_path=self.config_path,
        )
        app.controller._agent_factory = _FakeAgent
        app.icon = MagicMock()

        app.start_remote_access()
        self.assertTrue(app.controller.is_running())

        app._on_status_change("connected", "Controlled by dev_1")
        self.assertIn("Connected", app.icon.title)

        app.stop_remote_access()
        self.assertFalse(app.controller.is_running())

        app.exit_app()
        app.icon.stop.assert_called_once()


class TestSignalingUrlDialogAndDispatcher(unittest.TestCase):
    def tearDown(self) -> None:
        import gc

        gc.collect()

    def test_prompt_signaling_url_enter_submits_trimmed_value(self) -> None:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        try:
            def _drive_dialog() -> None:
                top = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                entry = next(
                    c
                    for frame in top.winfo_children()
                    for c in frame.winfo_children()
                    if isinstance(c, tk.ttk.Entry)
                )
                entry.delete(0, tk.END)
                entry.insert(0, "  wss://demo.onrender.com  ")
                entry.event_generate("<Control-a>")
                entry.event_generate("<Return>")

            root.after(50, _drive_dialog)
            result = tray_ui.prompt_signaling_url("wss://old.example.com", master=root)
            self.assertEqual(result, "wss://demo.onrender.com")
        finally:
            root.destroy()

    def test_prompt_signaling_url_escape_returns_none(self) -> None:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        try:
            def _cancel_dialog() -> None:
                top = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                top.event_generate("<Escape>")

            root.after(50, _cancel_dialog)
            result = tray_ui.prompt_signaling_url("wss://old.example.com", master=root)
            self.assertIsNone(result)
        finally:
            root.destroy()

    def test_main_thread_ui_dispatcher_runs_background_calls_on_main_thread(self) -> None:
        import threading

        dispatcher = tray_ui.MainThreadUIDispatcher()
        main_tid = threading.get_ident()
        observed: dict[str, int] = {}

        def _fake_dialog(val: str, master=None) -> str:
            observed["tid"] = threading.get_ident()
            return f"echo:{val}"

        def _bg_worker() -> None:
            dispatcher._started.wait(timeout=2.0)
            observed["result"] = dispatcher.dispatch_sync(_fake_dialog, "wss://test.onrender.com")
            dispatcher.stop()

        t = threading.Thread(target=_bg_worker, daemon=True)
        t.start()
        dispatcher.run_mainloop()
        t.join(timeout=2.0)

        self.assertEqual(observed["tid"], main_tid)
        self.assertEqual(observed["result"], "echo:wss://test.onrender.com")


class TestSignalingUrlConfigAndMenu(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = auth_manager.DeviceStore(Path(self._tmp.name) / "devices.json")
        self.lock_path = Path(self._tmp.name) / "tray.lock"
        self.config_path = Path(self._tmp.name) / "config.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_validate_signaling_url_accepts_ws_wss_and_rejects_invalid(self) -> None:
        self.assertEqual(
            tray_app.validate_signaling_url("  wss://my-app.onrender.com:443/ws  "),
            "wss://my-app.onrender.com:443/ws",
        )
        self.assertEqual(
            tray_app.validate_signaling_url("ws://127.0.0.1:8765"),
            "ws://127.0.0.1:8765",
        )

        for bad in (
            "",
            "   ",
            "https://my-app.onrender.com",
            "http://127.0.0.1:8765",
            "wss://",
            "wss://bad host.com",
            "wss://example.com:99999",
            "wss://example.com:abc",
            "wss://user:pass@example.com",
            "wss://example.com#frag",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                tray_app.validate_signaling_url(bad)

    def test_change_url_saves_reloads_and_preserves_paired_devices(self) -> None:
        self.store.add_device("dev_keep", "Pixel 8", "token-secret-123456")
        _, _, orig_room = self.store.get_or_create_host_identity()

        app = tray_app.LaptopRemoteTrayApp(
            signaling_url="wss://old.onrender.com",
            store=self.store,
            instance_lock=instance_lock.SingleInstanceLock(self.lock_path),
            config_path=self.config_path,
        )
        app.controller._agent_factory = _FakeAgent

        with patch("tray_ui.prompt_signaling_url", return_value="  wss://new.onrender.com  ") as mock_prompt:
            changed = app.change_signaling_url()
            self.assertTrue(changed)
            mock_prompt.assert_called_once_with("wss://old.onrender.com")

        self.assertEqual(app.controller.signaling_url, "wss://new.onrender.com")

        app2 = tray_app.LaptopRemoteTrayApp(
            store=self.store,
            instance_lock=instance_lock.SingleInstanceLock(self.lock_path),
            config_path=self.config_path,
        )
        self.assertEqual(app2.controller.signaling_url, "wss://new.onrender.com")
        self.assertEqual(app2.controller.room_id, orig_room)
        self.assertTrue(self.store.verify_device_token("dev_keep", "token-secret-123456"))

    def test_cancel_or_invalid_url_makes_no_changes(self) -> None:
        tray_app.save_signaling_url("wss://initial.onrender.com", self.config_path)
        app = tray_app.LaptopRemoteTrayApp(
            store=self.store,
            instance_lock=instance_lock.SingleInstanceLock(self.lock_path),
            config_path=self.config_path,
        )

        with patch("tray_ui.prompt_signaling_url", return_value=None):
            self.assertFalse(app.change_signaling_url())
        self.assertEqual(app.controller.signaling_url, "wss://initial.onrender.com")

        with patch("tray_ui.prompt_signaling_url", return_value="https://not-ws.com"), \
             patch.object(app.ui_dispatcher, "dispatch_async") as mock_dispatch:
            self.assertFalse(app.change_signaling_url())
            mock_dispatch.assert_called_once()
            self.assertEqual(mock_dispatch.call_args[0][1], "Invalid Signaling URL")
        self.assertEqual(app.controller.signaling_url, "wss://initial.onrender.com")
        self.assertEqual(tray_app.load_signaling_url(self.config_path), "wss://initial.onrender.com")

    def test_change_url_while_running_stops_without_autorestart_then_starts_with_new_url(self) -> None:
        started_urls: list[str] = []

        class _TrackingAgent(_FakeAgent):
            def __init__(self, signaling_url: str, store: auth_manager.DeviceStore, on_status=None) -> None:
                super().__init__(signaling_url, store, on_status)
                started_urls.append(signaling_url)

        app = tray_app.LaptopRemoteTrayApp(
            signaling_url="wss://first.onrender.com",
            store=self.store,
            instance_lock=instance_lock.SingleInstanceLock(self.lock_path),
            config_path=self.config_path,
        )
        app.controller._agent_factory = _TrackingAgent

        app.start_remote_access()
        self.assertTrue(app.controller.is_running())
        self.assertEqual(started_urls, ["wss://first.onrender.com"])

        with patch("tray_ui.prompt_signaling_url", return_value="wss://second.onrender.com"):
            self.assertTrue(app.change_signaling_url())

        self.assertFalse(app.controller.is_running())
        self.assertEqual(app.controller.signaling_url, "wss://second.onrender.com")
        self.assertEqual(started_urls, ["wss://first.onrender.com"])

        app.start_remote_access()
        self.assertTrue(app.controller.is_running())
        self.assertEqual(started_urls, ["wss://first.onrender.com", "wss://second.onrender.com"])
        app.controller.stop()

    def test_env_var_precedence_does_not_override_saved_url(self) -> None:
        import os

        with patch.dict(os.environ, {"SIGNALING_URL": "wss://env-default.onrender.com"}):
            self.assertEqual(tray_app.load_signaling_url(self.config_path), "wss://env-default.onrender.com")

            tray_app.save_signaling_url("wss://user-saved.onrender.com", self.config_path)
            self.assertEqual(tray_app.load_signaling_url(self.config_path), "wss://user-saved.onrender.com")


if __name__ == "__main__":
    unittest.main()
