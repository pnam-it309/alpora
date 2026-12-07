"""Unit tests for poly_shell.system.programs and poly_shell.system.installer_ui."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poly_shell.commands.update_tui import UpdateCenterTUI
from poly_shell.core.state import ConfigError
from poly_shell.system.desktop_wallpaper import validate_transition
from poly_shell.system.installer_ui import InstallerUI
from poly_shell.system.programs import PROGRAMS, inventory


class SystemMiscTests(unittest.TestCase):
    def test_desktop_wallpaper_validate_transition_and_update_tui(self):
        self.assertIsNone(validate_transition(None))
        self.assertEqual(validate_transition("fade"), {"type": "fade"})
        self.assertEqual(validate_transition({"x": 0.5, "y": 0.5}), {"x": 0.5, "y": 0.5})
        with self.assertRaises(ConfigError):
            validate_transition({"x": 1.5, "y": 0.5})
        tui = UpdateCenterTUI(theme_label="Alpine", color=False, inner_width=60)
        self.assertIn("60%", tui.progress_bar(60, width=10))

    def test_programs_inventory_structure_and_availability(self):
        self.assertGreaterEqual(len(PROGRAMS), 10)
        with patch(
            "shutil.which",
            side_effect=lambda cmd: f"/usr/bin/{cmd}" if cmd in ("quickshell", "hyprctl", "python3") else None,
        ):
            items = inventory()

        names = {item["name"]: item for item in items}
        self.assertIn("Quickshell", names)
        self.assertIn("Pillow", names)
        self.assertTrue(names["Quickshell"]["available"])
        self.assertTrue(names["Quickshell"]["required"])
        self.assertFalse(names["Foot"]["available"])
        self.assertEqual(set(names["Pillow"]["tools"].keys()), {"PIL"})

    def test_installer_ui_logging_and_stage_success_and_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "install.log"
            stream = io.StringIO()
            with patch.dict(os.environ, {"ALPORA_INSTALL_LOG": str(log_file), "NO_COLOR": "1"}):
                ui = InstallerUI(stream=stream)
                self.assertFalse(ui.tty)
                self.assertFalse(ui.colour)

                with ui.stage(1, "Verify environment"):
                    ui.line("checking deps")

                with self.assertRaises(RuntimeError):
                    with ui.stage(2, "Failing step"):
                        raise RuntimeError("boom")

            output = stream.getvalue()
            self.assertIn("[1/6] Verify environment", output)
            self.assertIn("Done ·", output)
            self.assertIn("[2/6] Failing step", output)
            self.assertIn("Stopped ·", output)

            logged = log_file.read_text(encoding="utf-8")
            self.assertIn("checking deps", logged)
            self.assertIn("Done ·", logged)
            self.assertIn("Stopped ·", logged)

    def test_qml_pragma_ordering_and_quicksettings_contract(self):
        root = Path(__file__).resolve().parents[1]
        for qml in (root / "shell").rglob("*.qml"):
            lines = qml.read_text(encoding="utf-8").splitlines()
            seen_import = False
            pragma_count = 0
            for idx, line in enumerate(lines, start=1):
                stripped = line.strip()
                if stripped.startswith("import "):
                    seen_import = True
                elif stripped.startswith("pragma "):
                    pragma_count += 1
                    self.assertFalse(seen_import, f"{qml}:{idx} has pragma after import")
            self.assertLessEqual(pragma_count, 1, f"{qml} has duplicate pragma declarations")

        qs_text = (root / "shell/panels/QuickSettings.qml").read_text(encoding="utf-8")
        self.assertIn("readonly property alias pageMotion: pageMotion", qs_text)
        self.assertIn("readonly property var passwordInput: subpages.passwordInput", qs_text)

        ra_text = (root / "shell/widgets/DesktopRunningApps.qml").read_text(encoding="utf-8")
        self.assertIn("!root.terminatorRunning", ra_text)
        self.assertNotIn("!terminator.running", ra_text)


if __name__ == "__main__":
    unittest.main()
