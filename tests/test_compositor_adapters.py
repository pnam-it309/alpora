"""Tests for multi-compositor adapters (Hyprland and Generic wlroots)."""

import os
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from poly_shell.adapters import (
    BaseCompositorAdapter,
    GenericWlrootsAdapter,
    HyprlandAdapter,
    get_compositor_adapter,
)


class TestCompositorAdapters(unittest.TestCase):
    """Verify compositor adapter detection, queries, and dispatch actions."""

    def test_hyprland_adapter_interface(self):
        self.assertTrue(issubclass(HyprlandAdapter, BaseCompositorAdapter))

    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_hyprland_adapter_get_monitors(self, mock_run):
        mock_proc = MagicMock()
        mock_proc.stdout = '[{"id": 0, "name": "eDP-1", "width": 1920, "height": 1080}]'
        mock_proc.returncode = 0
        mock_run.return_value = mock_proc

        monitors = HyprlandAdapter.get_monitors()
        self.assertEqual(len(monitors), 1)
        self.assertEqual(monitors[0]["name"], "eDP-1")

    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_generic_wlroots_get_monitors(self, mock_run):
        mock_proc = MagicMock()
        mock_proc.stdout = '[{"id": 1, "name": "DP-1", "current_mode": {"width": 2560, "height": 1440, "refresh": 144000}, "focused": true}]'
        mock_proc.returncode = 0
        mock_run.return_value = mock_proc

        with patch("poly_shell.adapters.base.SafeRunner.is_available", return_value=True):
            monitors = GenericWlrootsAdapter.get_monitors()
            self.assertEqual(len(monitors), 1)
            self.assertEqual(monitors[0]["name"], "DP-1")
            self.assertEqual(monitors[0]["width"], 2560)
            self.assertEqual(monitors[0]["refreshRate"], 144.0)

    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_generic_wlroots_get_workspaces(self, mock_run):
        mock_proc = MagicMock()
        mock_proc.stdout = '[{"num": 2, "name": "2", "output": "DP-1", "focused": true, "urgent": false}]'
        mock_proc.returncode = 0
        mock_run.return_value = mock_proc

        with patch("poly_shell.adapters.base.SafeRunner.is_available", return_value=True):
            workspaces = GenericWlrootsAdapter.get_workspaces()
            self.assertEqual(len(workspaces), 1)
            self.assertEqual(workspaces[0]["id"], 2)
            self.assertTrue(workspaces[0]["active"])

    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_generic_wlroots_get_clients(self, mock_run):
        tree = {
            "type": "root",
            "nodes": [
                {
                    "type": "output",
                    "nodes": [
                        {
                            "type": "con",
                            "name": "Firefox",
                            "app_id": "firefox",
                            "id": 42,
                            "workspace_id": 1,
                            "focused": True,
                        }
                    ],
                }
            ],
        }
        import json

        mock_proc = MagicMock()
        mock_proc.stdout = json.dumps(tree)
        mock_proc.returncode = 0
        mock_run.return_value = mock_proc

        with patch("poly_shell.adapters.base.SafeRunner.is_available", return_value=True):
            clients = GenericWlrootsAdapter.get_clients()
            self.assertEqual(len(clients), 1)
            self.assertEqual(clients[0]["title"], "Firefox")
            self.assertEqual(clients[0]["class_name"], "firefox")

    def test_get_compositor_adapter_resolution(self):
        with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "Hyprland"}):
            adapter = get_compositor_adapter()
            self.assertEqual(adapter, HyprlandAdapter)

        with (
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "sway"}),
            patch("poly_shell.adapters.hyprland.HyprlandAdapter.is_available", return_value=False),
            patch("poly_shell.adapters.generic_wlroots.GenericWlrootsAdapter.is_available", return_value=True),
        ):
            adapter = get_compositor_adapter()
            self.assertEqual(adapter, GenericWlrootsAdapter)

    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_generic_wlroots_niri_fallbacks(self, mock_run):
        import json

        responses = {
            ("niri", "msg", "-j", "outputs"): json.dumps(
                {
                    "DP-2": {
                        "id": 3,
                        "name": "DP-2",
                        "modes": [{"width": 1920, "height": 1080, "refresh_rate": 75000}],
                        "current_mode": 0,
                        "logical": {"width": 1920, "height": 1080},
                        "focused": True,
                    }
                }
            ),
            ("niri", "msg", "-j", "workspaces"): json.dumps(
                [{"idx": 1, "name": "work", "output": "DP-2", "is_focused": True, "is_urgent": False}]
            ),
            ("niri", "msg", "-j", "windows"): json.dumps(
                [
                    {
                        "id": 99,
                        "title": "Alacritty",
                        "app_id": "Alacritty",
                        "workspace_id": 1,
                        "is_floating": False,
                        "is_focused": True,
                    }
                ]
            ),
        }

        def fake_run(cmd, timeout=3.0, check=False):
            proc = MagicMock()
            proc.returncode = 0
            proc.stdout = responses.get(tuple(cmd), "")
            return proc

        mock_run.side_effect = fake_run

        with patch("poly_shell.adapters.base.SafeRunner.is_available", side_effect=lambda b: b == "niri"):
            monitors = GenericWlrootsAdapter.get_monitors()
            self.assertEqual(len(monitors), 1)
            self.assertEqual(monitors[0]["name"], "DP-2")
            self.assertEqual(monitors[0]["refreshRate"], 75.0)

            workspaces = GenericWlrootsAdapter.get_workspaces()
            self.assertEqual(len(workspaces), 1)
            self.assertEqual(workspaces[0]["name"], "work")
            self.assertTrue(workspaces[0]["active"])

            clients = GenericWlrootsAdapter.get_clients()
            self.assertEqual(len(clients), 1)
            self.assertEqual(clients[0]["class_name"], "Alacritty")
            self.assertTrue(GenericWlrootsAdapter.dispatch("focus-workspace", "1"))

    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_generic_wlroots_wlr_randr_fallback(self, mock_run):
        import json

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = json.dumps(
            [
                {
                    "name": "HDMI-A-1",
                    "enabled": True,
                    "modes": [{"width": 3840, "height": 2160, "refresh": 60.0, "current": True}],
                }
            ]
        )
        mock_run.return_value = mock_proc

        with patch("poly_shell.adapters.base.SafeRunner.is_available", side_effect=lambda b: b == "wlr-randr"):
            monitors = GenericWlrootsAdapter.get_monitors()
            self.assertEqual(len(monitors), 1)
            self.assertEqual(monitors[0]["name"], "HDMI-A-1")
            self.assertEqual(monitors[0]["width"], 3840)
            self.assertEqual(monitors[0]["refreshRate"], 60.0)

    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_generic_wlroots_falls_through_when_swaymsg_unavailable_at_runtime(self, mock_run):
        import json

        def fake_run(cmd, timeout=3.0, check=False):
            proc = MagicMock()
            if cmd[0] == "swaymsg":
                proc.returncode = 1
                proc.stdout = ""
                return proc
            if cmd[:3] == ["niri", "msg", "-j"]:
                proc.returncode = 0
                if cmd[3] == "outputs":
                    proc.stdout = json.dumps(
                        [
                            {
                                "id": 4,
                                "name": "eDP-1",
                                "modes": [{"width": 1920, "height": 1200, "refresh_rate": 60000}],
                                "current_mode": 0,
                                "logical": {"width": 1920, "height": 1200},
                                "focused": True,
                            }
                        ]
                    )
                elif cmd[3] == "workspaces":
                    proc.stdout = json.dumps([{"idx": 1, "name": "main", "output": "eDP-1", "is_focused": True}])
                elif cmd[3] == "windows":
                    proc.stdout = json.dumps(
                        [{"id": 7, "title": "Foot", "app_id": "foot", "workspace_id": 1, "is_focused": True}]
                    )
                return proc
            if cmd[:3] == ["niri", "msg", "action"]:
                proc.returncode = 0
                proc.stdout = ""
                return proc
            proc.returncode = 1
            proc.stdout = ""
            return proc

        mock_run.side_effect = fake_run

        with patch("poly_shell.adapters.base.SafeRunner.is_available", return_value=True):
            monitors = GenericWlrootsAdapter.get_monitors()
            self.assertEqual(len(monitors), 1)
            self.assertEqual(monitors[0]["name"], "eDP-1")
            self.assertEqual(len(GenericWlrootsAdapter.get_workspaces()), 1)
            self.assertEqual(len(GenericWlrootsAdapter.get_clients()), 1)
            self.assertTrue(GenericWlrootsAdapter.dispatch("focus-workspace", "1"))

        with (
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "niri"}),
            patch("poly_shell.adapters.base.SafeRunner.is_available", return_value=True),
        ):
            mock_run.reset_mock()
            GenericWlrootsAdapter.get_monitors()
            self.assertEqual(mock_run.call_args_list[0].args[0][0], "niri")

    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_apply_monitor_layout_sway_and_niri(self, mock_run):
        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        monitors = [{"name": "DP-1", "width": 2560, "height": 1440, "refresh_rate": 144, "x": 0, "y": 0, "scale": 1.25}]

        with (
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "sway"}),
            patch("poly_shell.adapters.base.SafeRunner.is_available", side_effect=lambda cmd: cmd == "swaymsg"),
        ):
            cmds = GenericWlrootsAdapter.apply_monitor_layout(monitors)
            self.assertEqual(len(cmds), 1)
            self.assertIn("output DP-1 enable mode 2560x1440@144Hz", cmds[0])

        mock_run.reset_mock()
        with (
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "niri"}),
            patch("poly_shell.adapters.base.SafeRunner.is_available", side_effect=lambda cmd: cmd == "niri"),
        ):
            cmds = GenericWlrootsAdapter.apply_monitor_layout(monitors)
            self.assertEqual(len(cmds), 4)
            self.assertIn("niri msg output DP-1 mode 2560x1440@144Hz", cmds)

    def test_stream_events_sway(self):
        import json

        fake_lines = [
            json.dumps({"change": "focus", "container": {"app_id": "kitty", "name": "Shell"}}) + "\n",
            json.dumps({"change": "focus", "current": {"name": "2"}}) + "\n",
            json.dumps({"change": "unspecified"}) + "\n",
        ]
        mock_proc = MagicMock()
        mock_proc.stdout = iter(fake_lines)

        with (
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "sway", "SWAYSOCK": "/run/user/1000/sway.sock"}),
            patch("poly_shell.adapters.base.SafeRunner.is_available", side_effect=lambda cmd: cmd == "swaymsg"),
            patch("subprocess.Popen", return_value=mock_proc),
        ):
            events = list(GenericWlrootsAdapter.stream_events())
            self.assertEqual(events[0], ("window_focus", "kitty"))
            self.assertEqual(events[1], ("workspace_focus", "2"))
            self.assertEqual(events[2][0], "sway_output")

    def test_stream_events_niri_resolves_app_id_and_handles_unfocus(self):
        import json

        fake_lines = [
            json.dumps({"WindowsChanged": {"windows": [{"id": 10, "app_id": "kitty", "title": "Shell"}]}}) + "\n",
            json.dumps({"WindowFocusChanged": {"id": 10}}) + "\n",
            json.dumps(
                {"WindowOpenedOrChanged": {"window": {"id": 20, "app_id": "org.mozilla.firefox", "title": "Docs"}}}
            )
            + "\n",
            json.dumps({"WindowFocusChanged": {"id": 20}}) + "\n",
            json.dumps({"WindowFocusChanged": {"id": 30}}) + "\n",
            json.dumps({"WindowFocusChanged": {"id": None}}) + "\n",
            json.dumps({"WindowClosed": {"id": 20}}) + "\n",
            json.dumps({"WindowsChanged": {"windows": [{"id": 99, "app_id": "code", "title": "Editor"}]}}) + "\n",
            json.dumps({"WindowFocusChanged": {"id": 10}}) + "\n",
        ]
        mock_proc = MagicMock()
        mock_proc.stdout = iter(fake_lines)

        with (
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "niri", "NIRI_SOCKET": "/run/user/1000/niri.sock"}),
            patch("poly_shell.adapters.base.SafeRunner.is_available", side_effect=lambda cmd: cmd == "niri"),
            patch("subprocess.Popen", return_value=mock_proc),
            patch.object(
                GenericWlrootsAdapter,
                "_clients_from_niri",
                return_value=[{"address": "30", "class_name": "foot", "title": "Terminal"}],
            ),
        ):
            events = list(GenericWlrootsAdapter.stream_events())

        self.assertEqual(events[1], ("niri_window_focus", "kitty"))
        self.assertEqual(events[2], ("WindowOpenedOrChanged", "org.mozilla.firefox"))
        self.assertEqual(events[3], ("niri_window_focus", "org.mozilla.firefox"))
        self.assertEqual(events[4], ("niri_window_focus", "foot"))
        self.assertEqual(events[5], ("niri_window_focus", ""))
        self.assertEqual(events[6], ("WindowClosed", "org.mozilla.firefox"))
        self.assertEqual(events[8], ("niri_window_focus", ""))

    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_sway_tree_workspace_inheritance_and_niri_workspace_idx_mapping(self, mock_run):
        import json

        sway_tree = {
            "type": "root",
            "nodes": [
                {
                    "type": "output",
                    "nodes": [
                        {
                            "type": "workspace",
                            "num": 3,
                            "name": "3",
                            "nodes": [
                                {
                                    "type": "con",
                                    "name": "Neovim",
                                    "app_id": "foot",
                                    "id": 77,
                                    "pid": 4321,
                                    "rect": {"x": 20, "y": 50, "width": 800, "height": 600},
                                    "focused": True,
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        mock_run.return_value = subprocess.CompletedProcess(
            args=["swaymsg"], returncode=0, stdout=json.dumps(sway_tree), stderr=""
        )
        with (
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "sway", "SWAYSOCK": "/tmp/sway.sock"}),
            patch("poly_shell.adapters.base.SafeRunner.is_available", side_effect=lambda cmd: cmd == "swaymsg"),
        ):
            clients = GenericWlrootsAdapter.get_clients()
            self.assertEqual(clients[0]["workspace_id"], 3)
            self.assertEqual(clients[0]["pid"], 4321)
            self.assertEqual(clients[0]["at"], [20, 50])
            self.assertEqual(clients[0]["size"], [800, 600])

        def fake_niri(cmd, timeout=3.0, check=False):
            if cmd == ["niri", "msg", "-j", "windows"]:
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout=json.dumps(
                        [
                            {
                                "id": 55,
                                "title": "Term",
                                "app_id": "kitty",
                                "pid": 9876,
                                "workspace_id": 900,
                                "is_focused": True,
                            }
                        ]
                    ),
                    stderr="",
                )
            if cmd == ["niri", "msg", "-j", "workspaces"]:
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout=json.dumps([{"id": 900, "idx": 2, "name": "dev", "output": "DP-1", "is_focused": True}]),
                    stderr="",
                )
            return subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="")

        mock_run.side_effect = fake_niri
        with (
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "niri", "NIRI_SOCKET": "/tmp/niri.sock"}),
            patch("poly_shell.adapters.base.SafeRunner.is_available", side_effect=lambda cmd: cmd == "niri"),
        ):
            clients = GenericWlrootsAdapter.get_clients()
            self.assertEqual(clients[0]["workspace_id"], 2)
            self.assertEqual(clients[0]["pid"], 9876)

        # Pinned NIRI_SOCKET with 0 open windows must not fall through to swaymsg
        calls = []

        def empty_niri(cmd, timeout=3.0, check=False):
            calls.append(cmd[0])
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="[]", stderr="")

        mock_run.side_effect = empty_niri
        with (
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "niri", "NIRI_SOCKET": "/tmp/niri.sock"}),
            patch("poly_shell.adapters.base.SafeRunner.is_available", return_value=True),
        ):
            self.assertEqual(GenericWlrootsAdapter.get_clients(), [])
            self.assertEqual(calls, ["niri"])


if __name__ == "__main__":
    unittest.main()
