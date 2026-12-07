"""Regression tests for poly_shell.services.task_manager."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poly_shell.core.state import ConfigError
from poly_shell.services.task_manager import kill_process, toggle_startup_item


class TaskManagerTests(unittest.TestCase):
    def test_toggle_startup_item_uses_xdg_config_and_handles_system_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            xdg_config = root / "xdg_config"
            sys_autostart = root / "etc_autostart"
            sys_autostart.mkdir(parents=True)
            (sys_autostart / "demo-app.desktop").write_text(
                "[Desktop Entry]\nType=Application\nName=Demo App\nExec=demo-app\n",
                encoding="utf-8",
            )
            with (
                patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg_config)}),
                patch("poly_shell.services.task_manager._SYSTEM_AUTOSTART_DIR", sys_autostart),
            ):
                # Passing full system autostart path resolves safely to user XDG override
                ok = toggle_startup_item(str(sys_autostart / "demo-app.desktop"), False)
                self.assertTrue(ok)
                override = xdg_config / "autostart" / "demo-app.desktop"
                self.assertTrue(override.is_file())
                self.assertIn("Hidden=true", override.read_text(encoding="utf-8"))
                self.assertNotIn("Hidden=", (sys_autostart / "demo-app.desktop").read_text(encoding="utf-8"))

                # Re-enable by simple name
                self.assertTrue(toggle_startup_item("demo-app", True))
                self.assertIn("Hidden=false", override.read_text(encoding="utf-8"))

    def test_toggle_startup_item_rejects_traversal_and_injection(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmpdir}):
                for bad in (
                    "",
                    "../evil.desktop",
                    "../../etc/cron.d/pwn",
                    "/tmp/evil.desktop",
                    "/etc/passwd",
                    "app\nExec=evil",
                    "app\r\nHidden=false",
                    "app\x00.desktop",
                    "-leading-dash",
                ):
                    with self.assertRaises(ConfigError):
                        toggle_startup_item(bad, True)

                # Symlink target inside user autostart must be refused
                autostart = Path(tmpdir) / "autostart"
                autostart.mkdir(parents=True)
                outside = Path(tmpdir) / "outside.desktop"
                outside.write_text("[Desktop Entry]\n", encoding="utf-8")
                (autostart / "sym.desktop").symlink_to(outside)
                with self.assertRaises(ConfigError):
                    toggle_startup_item("sym.desktop", False)

    def test_kill_process_enforces_signal_allowlist_and_protected_processes(self):
        with self.assertRaises(ConfigError):
            kill_process(1, 15)
        with self.assertRaises(ConfigError):
            kill_process(0, 15)
        for bad_sig in (0, -1, 19, 999, True):
            with self.assertRaises(ConfigError):
                kill_process(999999, bad_sig)  # type: ignore[arg-type]

        # Current process and protected process names must be rejected
        with self.assertRaises(ConfigError):
            kill_process(os.getpid(), 15)
        with patch(
            "poly_shell.services.task_manager._read_process",
            return_value={"pid": 4242, "name": "hyprland", "exe": "Hyprland", "uid": os.getuid(), "protected": True},
        ):
            with self.assertRaises(ConfigError):
                kill_process(4242, 15)

        with (
            patch("poly_shell.services.task_manager._read_process", return_value=None),
            patch("poly_shell.services.task_manager.os.kill") as mock_kill,
        ):
            self.assertTrue(kill_process(43210, 15))
            mock_kill.assert_called_once_with(43210, 15)


if __name__ == "__main__":
    unittest.main()
