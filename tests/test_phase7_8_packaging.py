import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import startup_manager
import tray_app
from auth_manager import DeviceStore
from instance_lock import SingleInstanceLock


class FakeWinreg:
    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self) -> None:
        self.store: dict[tuple[object, str], dict[str, tuple[int, str]]] = {}

    class _KeyCtx:
        def __init__(self, reg: "FakeWinreg", root: object, subkey: str) -> None:
            self.reg = reg
            self.root = root
            self.subkey = subkey

        def __enter__(self) -> "FakeWinreg._KeyCtx":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    def CreateKeyEx(self, root: object, subkey: str, _res: int, _sam: int) -> "_KeyCtx":
        self.store.setdefault((root, subkey), {})
        return self._KeyCtx(self, root, subkey)

    def OpenKey(self, root: object, subkey: str, _res: int, _sam: int) -> "_KeyCtx":
        if (root, subkey) not in self.store:
            raise FileNotFoundError(subkey)
        return self._KeyCtx(self, root, subkey)

    def SetValueEx(self, key: "_KeyCtx", name: str, _res: int, reg_type: int, value: str) -> None:
        self.store[(key.root, key.subkey)][name] = (reg_type, value)

    def QueryValueEx(self, key: "_KeyCtx", name: str) -> tuple[str, int]:
        bucket = self.store.get((key.root, key.subkey), {})
        if name not in bucket:
            raise FileNotFoundError(name)
        reg_type, value = bucket[name]
        return value, reg_type

    def DeleteValue(self, key: "_KeyCtx", name: str) -> None:
        bucket = self.store.get((key.root, key.subkey), {})
        if name not in bucket:
            raise FileNotFoundError(name)
        del bucket[name]


class TestStartupManager(unittest.TestCase):
    def test_startup_command_quotes_paths_with_spaces(self) -> None:
        exe = Path(r"C:\Users\Test User\AppData\Local\Programs\Laptop Remote\LaptopRemote.exe")
        cmd = startup_manager.get_startup_command(exe)
        self.assertTrue(cmd.startswith('"') and cmd.endswith('"'))
        self.assertIn("Laptop Remote", cmd)

    def test_enable_disable_and_persistence(self) -> None:
        fake_reg = FakeWinreg()
        exe = Path(r"C:\Users\Test User\AppData\Local\Programs\Laptop Remote\LaptopRemote.exe")

        self.assertFalse(startup_manager.is_startup_enabled(winreg_module=fake_reg))

        cmd = startup_manager.enable_startup(executable_path=exe, winreg_module=fake_reg)
        self.assertIn("LaptopRemote.exe", cmd)
        self.assertTrue(startup_manager.is_startup_enabled(winreg_module=fake_reg))
        self.assertTrue(
            startup_manager.is_startup_enabled(expected_executable=exe, winreg_module=fake_reg)
        )
        self.assertFalse(
            startup_manager.is_startup_enabled(
                expected_executable=Path(r"C:\Other\LaptopRemote.exe"), winreg_module=fake_reg
            )
        )

        # Simulate reading state again (persisted in registry)
        self.assertTrue(startup_manager.is_startup_enabled(winreg_module=fake_reg))

        self.assertTrue(startup_manager.disable_startup(winreg_module=fake_reg))
        self.assertFalse(startup_manager.is_startup_enabled(winreg_module=fake_reg))
        self.assertFalse(startup_manager.disable_startup(winreg_module=fake_reg))

    def test_set_startup_enabled_toggles(self) -> None:
        fake_reg = FakeWinreg()
        exe = Path(r"C:\Program Files\Laptop Remote\LaptopRemote.exe")
        self.assertTrue(
            startup_manager.set_startup_enabled(True, executable_path=exe, winreg_module=fake_reg)
        )
        self.assertTrue(startup_manager.is_startup_enabled(winreg_module=fake_reg))
        self.assertFalse(startup_manager.set_startup_enabled(False, winreg_module=fake_reg))
        self.assertFalse(startup_manager.is_startup_enabled(winreg_module=fake_reg))


class TestTrayStartupLoggingAndPackaging(unittest.TestCase):
    def test_tray_startup_menu_toggle_and_preserves_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store_path = tmp_path / "paired_devices.json"
            cfg_path = tmp_path / "config.json"
            lock_path = tmp_path / "agent.lock"

            store = DeviceStore(store_path)
            store.add_device("dev-1", "Phone", "token-secret-123456")
            before = store_path.read_text(encoding="utf-8")

            fake_reg = FakeWinreg()

            class FakeStartupOps:
                def is_startup_enabled(self) -> bool:
                    return startup_manager.is_startup_enabled(winreg_module=fake_reg)

                def set_startup_enabled(self, enabled: bool) -> bool:
                    return startup_manager.set_startup_enabled(
                        enabled,
                        executable_path=Path(r"C:\Apps\Laptop Remote\LaptopRemote.exe"),
                        winreg_module=fake_reg,
                    )

            app = tray_app.LaptopRemoteTrayApp(
                signaling_url="wss://example.onrender.com",
                store=store,
                instance_lock=SingleInstanceLock(lock_path),
                config_path=cfg_path,
                startup_ops=FakeStartupOps(),
            )
            app.icon = MagicMock()
            menu = app.build_menu()
            labels = [getattr(item, "text", None) for item in menu.items]
            self.assertIn("Start with Windows", labels)
            self.assertIn("Show Status", labels)
            self.assertIn("Exit", labels)

            self.assertFalse(app.is_startup_enabled())
            self.assertTrue(app.toggle_startup())
            self.assertTrue(app.is_startup_enabled())
            self.assertFalse(app.toggle_startup())
            self.assertFalse(app.is_startup_enabled())

            # Paired devices & host identity remain untouched
            self.assertEqual(store_path.read_text(encoding="utf-8"), before)

    def test_configure_logging_handles_none_stdout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "logs" / "agent.log"
            with patch.object(sys, "stdout", None):
                resolved = tray_app.configure_logging(log_file)
                logging.getLogger("tray_app").info("Windowed startup test log")
            for h in list(logging.getLogger().handlers):
                if getattr(h, "baseFilename", None) == str(resolved.resolve()):
                    logging.getLogger().removeHandler(h)
                    h.close()
            self.assertTrue(log_file.exists())
            self.assertIn("Windowed startup test log", log_file.read_text(encoding="utf-8"))

    def test_pyinstaller_spec_and_inno_setup_script_configuration(self) -> None:
        root = Path(__file__).resolve().parent.parent
        spec_text = (root / "laptop_remote.spec").read_text(encoding="utf-8")
        self.assertIn("COLLECT(", spec_text)
        self.assertIn("console=False", spec_text)
        self.assertIn("laptop_remote.ico", spec_text)
        self.assertNotIn("paired_devices.json", spec_text)

        iss_text = (root / "installer" / "LaptopRemote.iss").read_text(encoding="utf-8")
        self.assertIn('#define MyAppName "Laptop Remote"', iss_text)
        self.assertIn('#define MyAppVersion "1.0.0"', iss_text)
        self.assertIn('#define MyAppPublisher "PRABAHER J"', iss_text)
        self.assertIn(r"DefaultDirName={localappdata}\Programs\Laptop Remote", iss_text)
        self.assertIn("PrivilegesRequired=lowest", iss_text)
        self.assertIn("OutputBaseFilename=LaptopRemote-Setup", iss_text)
        self.assertIn('Name: "autostart"', iss_text)
        self.assertIn("uninsdeletevalue", iss_text)
        self.assertNotIn("paired_devices.json", iss_text)

        ico_bytes = (root / "laptop_remote.ico").read_bytes()
        # Standard Windows ICO header starts with 00 00 01 00 (not JPEG FF D8)
        self.assertEqual(ico_bytes[:4], b"\x00\x00\x01\x00")


if __name__ == "__main__":
    unittest.main()
