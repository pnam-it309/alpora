"""Tests for headless Wayland session simulation and automated diagnostics."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from poly_shell.cli import main
from poly_shell.core.daemon import PolyShellDaemon
from poly_shell.core.state import Paths


class TestHeadlessSession(unittest.TestCase):
    """Verify system stability in virtual/headless execution environments."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.paths = Paths(
            self.root / "config",
            self.root / "state",
            self.root / "runtime",
        )
        self.paths.config.mkdir(parents=True, exist_ok=True)
        self.paths.state.mkdir(parents=True, exist_ok=True)
        self.paths.runtime.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-headless-0", "WLR_BACKENDS": "headless"})
    def test_daemon_headless_lifecycle(self):
        """Ensure daemon boots, listens on Unix socket, and stops without GUI hardware."""
        sock_path = self.paths.runtime / "headless-ipc.sock"
        daemon = PolyShellDaemon(socket_path=sock_path)
        daemon.start()
        try:
            time.sleep(0.05)
            self.assertTrue(sock_path.exists())
            self.assertTrue(daemon.ipc_server.is_running)

            # Test connecting to socket in headless mode
            import socket
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(2.0)
            client.connect(str(sock_path))
            try:
                ping_req = json.dumps({"id": 1, "action": "ping", "params": {}}) + "\n"
                client.sendall(ping_req.encode("utf-8"))
                resp_line = client.recv(4096).decode("utf-8").strip()
                resp = json.loads(resp_line)
                self.assertEqual(resp.get("id"), 1)
                self.assertTrue(resp.get("success"))
                self.assertEqual(resp.get("data", {}).get("pong"), True)
            finally:
                client.close()
        finally:
            daemon.stop()
            self.assertFalse(daemon.ipc_server.is_running)

    def test_qml_compositor_neutrality_guards(self):
        root = Path(__file__).resolve().parents[1]
        wt_text = (root / "shell/core/WindowTracker.qml").read_text(encoding="utf-8")
        self.assertIn('return "generic";', wt_text)
        self.assertIn('readonly property bool isHyprland:', wt_text)

        for rel in (
            "shell/core/BarState.qml",
            "shell/core/OverviewState.qml",
            "shell/core/DisplayProjectState.qml",
            "shell/core/DockState.qml",
            "shell/widgets/DesktopWidgets.qml",
            "shell/widgets/DesktopRunningApps.qml",
            "shell/panels/Launcher.qml",
        ):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertIn("WindowTracker.isHyprland", text, f"Missing compositor guard in {rel}")

        for rel in ("shell/welcome.qml", "shell/task_manager.qml", "shell/settings.qml"):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertIn('Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE")', text, f"Missing Hyprland env guard in {rel}")

        welcome_themes = (root / "shell/welcome/WelcomeThemesTab.qml").read_text(encoding="utf-8")
        self.assertNotIn("ThemeState.applyTheme(", welcome_themes)
        self.assertIn('ThemeState.request("apply"', welcome_themes)

        welcome_qml = (root / "shell/welcome.qml").read_text(encoding="utf-8")
        self.assertNotIn("welcomeWindow.close()", welcome_qml)

        quick_settings = (root / "shell/panels/QuickSettings.qml").read_text(encoding="utf-8")
        self.assertIn('"gamemode"', quick_settings)
        self.assertIn('"bluetooth-pair"', quick_settings)

    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-headless-0"})
    @patch("poly_shell.cli.runtime_check", return_value="Quickshell 0.3.2")
    @patch(
        "poly_shell.cli.inventory",
        return_value=[
            {
                "name": "Quickshell",
                "package": "quickshell",
                "purpose": "Panel",
                "available": True,
                "required": True,
                "tools": {"quickshell": True},
            }
        ],
    )
    def test_doctor_headless_execution(self, _mock_inventory, _mock_runtime):
        """Ensure doctor diagnostics execute and return clean status under headless sessions."""
        with patch("poly_shell.core.state.Paths.current", return_value=self.paths):
            code = main(["doctor"])
            self.assertEqual(code, 0)

    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-headless-0"})
    def test_widget_list_headless(self):
        """Ensure widget CLI functions headless."""
        with patch("poly_shell.core.state.Paths.current", return_value=self.paths):
            code = main(["widget", "list", "--json"])
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
