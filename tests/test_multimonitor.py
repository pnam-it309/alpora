"""Tests for multi-monitor layouts, fractional scaling, and hotplug edge cases."""

import unittest


def widget_bounds(setting, width, height, top, natural_w, natural_h):
    """Python model of shell/logic/WidgetGeometry.js boundsForSize."""
    safe_setting = setting or {"x": 50, "y": 50}
    scale = max(0.25, min(1.0, width / 1000.0, height / 800.0)) if width > 0 and height > 0 else 0.25
    margin = 20.0 * scale
    w = min(natural_w * scale, max(1.0, width - margin * 2))
    h = min(natural_h * scale, max(1.0, height - top - margin))
    origin = min(top, max(0.0, height - h - margin))
    x_pos = margin + max(0.0, width - margin * 2 - w) * safe_setting.get("x", 50) / 100.0
    y_pos = origin + max(0.0, min(safe_setting.get("y", 50) * scale, height - origin - margin - h))
    return {
        "x": x_pos,
        "y": y_pos,
        "width": w,
        "height": h,
        "scale": scale,
        "margin": margin,
        "top": origin,
    }


def landscape_layout(width, height):
    """Python model of shell/logic/LandscapeGeometry.js layout scaling."""
    scale = max(0.72, min(1.35, min(width / 1920.0, height / 1080.0))) if width > 0 and height > 0 else 0.72
    return {"scale": scale}


class MultiMonitorTests(unittest.TestCase):
    def test_standard_fhd_1080p(self):
        b = widget_bounds({"x": 50, "y": 100}, 1920, 1080, 48, 460, 200)
        self.assertAlmostEqual(b["scale"], 1.0)
        self.assertEqual(b["width"], 460)
        self.assertEqual(b["height"], 200)
        self.assertGreater(b["x"], 0)
        self.assertLess(b["x"] + b["width"], 1920)

    def test_fractional_scaling_display_resolutions(self):
        # 1080p at 1.25x effective viewport: 1536 x 864
        # 1440p at 1.25x effective viewport: 2048 x 1152
        # 4K at 1.5x effective viewport: 2560 x 1440
        # 4K at 1.75x effective viewport: 2194 x 1234
        resolutions = [
            (1536, 864),
            (2048, 1152),
            (2560, 1440),
            (2194, 1234),
        ]
        for w, h in resolutions:
            with self.subTest(width=w, height=h):
                b = widget_bounds({"x": 50, "y": 50}, w, h, 48, 460, 200)
                self.assertGreater(b["scale"], 0)
                self.assertLessEqual(b["scale"], 1.0)
                self.assertGreater(b["x"], 0)
                self.assertLessEqual(b["x"] + b["width"], w)
                self.assertLessEqual(b["y"] + b["height"], h)

    def test_ultrawide_aspect_ratio_21_9(self):
        # 3440 x 1440 ultrawide
        b = widget_bounds({"x": 0, "y": 0}, 3440, 1440, 48, 410, 206)
        self.assertEqual(b["x"], b["margin"])
        self.assertLess(b["width"], 3440)
        ls = landscape_layout(3440, 1440)
        self.assertLessEqual(ls["scale"], 1.35)

    def test_portrait_mode_9_16(self):
        # 1080 x 1920 vertical monitor
        b = widget_bounds({"x": 50, "y": 50}, 1080, 1920, 48, 390, 360)
        self.assertGreater(b["x"], 0)
        self.assertLess(b["x"] + b["width"], 1080)
        self.assertLess(b["y"] + b["height"], 1920)

    def test_hotplug_zero_sized_screen_does_not_crash_or_divide_by_zero(self):
        # When a secondary monitor is unplugged, Wayland may temporarily report 0x0
        b = widget_bounds({"x": 50, "y": 50}, 0, 0, 48, 460, 200)
        self.assertEqual(b["scale"], 0.25)
        self.assertGreaterEqual(b["width"], 1.0)
        self.assertGreaterEqual(b["height"], 1.0)

    def test_null_or_missing_setting_uses_safe_fallback(self):
        b = widget_bounds(None, 1920, 1080, 48, 460, 200)
        self.assertGreater(b["width"], 0)
        self.assertGreater(b["height"], 0)

    def test_monitor_spec_validation_and_persistence(self):
        from unittest.mock import MagicMock, patch

        from poly_shell.core.state import ConfigError
        from poly_shell.services.monitor_service import (
            MonitorService,
            validate_monitor_spec,
        )

        # Valid spec
        valid = validate_monitor_spec(
            {
                "name": "DP-1",
                "width": 2560,
                "height": 1440,
                "refreshRate": 144.0,
                "x": 1920,
                "y": 0,
                "scale": 1.25,
            }
        )
        self.assertEqual(valid["name"], "DP-1")
        self.assertEqual(valid["width"], 2560)
        self.assertEqual(valid["refresh_rate"], 144.0)
        self.assertEqual(valid["scale"], 1.25)

        # Invalid spec
        with self.assertRaises(ConfigError):
            validate_monitor_spec({"name": "bad;injection", "width": 1920})
        with self.assertRaises(ConfigError):
            validate_monitor_spec({"name": "DP-1", "width": -100})
        with self.assertRaises(ConfigError):
            validate_monitor_spec({"name": "DP-1", "scale": 10.0})

        # Apply and persist mock
        srv = MonitorService()
        with patch("poly_shell.services.monitor_service.SafeRunner.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            with patch.object(srv, "persist_configs", return_value=["/fake/monitors.lua"]):
                res = srv.apply_and_persist(
                    [
                        {
                            "name": "eDP-1",
                            "width": 1920,
                            "height": 1080,
                            "refreshRate": 60.0,
                            "x": 0,
                            "y": 0,
                            "scale": 1.0,
                        }
                    ]
                )
                self.assertTrue(res["success"])
                self.assertEqual(res["applied_count"], 1)
                mock_run.assert_called_once()
                self.assertIn("eDP-1,1920x1080@60.0,0x0,1.0", mock_run.call_args[0][0][3])

        # Test CLI handle_monitor
        import argparse

        from poly_shell.commands.monitor_cmd import handle_monitor

        args_list = argparse.Namespace(action="list")
        self.assertEqual(handle_monitor(self.paths if hasattr(self, "paths") else None, args_list), 0)

        with patch("poly_shell.services.monitor_service.SafeRunner.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            with patch.object(MonitorService, "persist_configs", return_value=["/fake/monitors.lua"]):
                args_apply = argparse.Namespace(
                    action="apply",
                    payload='[{"name": "HDMI-A-1", "width": 1920, "height": 1080, "refreshRate": 60, "x": 1920, "y": 0, "scale": 1.0}]',
                )
                self.assertEqual(handle_monitor(None, args_apply), 0)

        # Test apply_workspace_rules for multi-monitor setup
        with patch("poly_shell.services.monitor_service.SafeRunner.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            ws_cmds = srv.apply_workspace_rules([{"name": "DP-1"}, {"name": "HDMI-A-1"}])
            self.assertEqual(len(ws_cmds), 10)
            self.assertIn("1,monitor:DP-1", ws_cmds[0])
            self.assertIn("6,monitor:HDMI-A-1", ws_cmds[5])

    def test_persist_configs_is_xdg_neutral_and_never_writes_repo_dotfiles(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from poly_shell.core.state import ROOT, Paths
        from poly_shell.services.monitor_service import MonitorService

        with tempfile.TemporaryDirectory() as tmp:
            xdg_cfg = Path(tmp) / "xdg_config"
            xdg_state = Path(tmp) / "xdg_state"
            xdg_rt = Path(tmp) / "xdg_runtime"
            paths = Paths(xdg_cfg / "poly-shell", xdg_state / "poly-shell", xdg_rt / "poly-shell")
            hypr_conf = xdg_cfg / "hypr" / "hyprland.conf"
            hypr_conf.parent.mkdir(parents=True, exist_ok=True)
            hypr_conf.write_text("monitor = DP-1, 1920x1080@60, 0x0, 1\n", encoding="utf-8")

            repo_conf = ROOT / "dotfiles" / "hypr" / ".config" / "hypr" / "hyprland.conf"
            repo_before = repo_conf.read_text(encoding="utf-8") if repo_conf.exists() else None

            srv = MonitorService(paths)
            specs = [
                {
                    "name": "DP-1",
                    "width": 2560,
                    "height": 1440,
                    "refresh_rate": 144.0,
                    "x": 0,
                    "y": 0,
                    "scale": 1.25,
                    "disabled": False,
                },
                {
                    "name": "HDMI-A-1",
                    "width": 1920,
                    "height": 1080,
                    "refresh_rate": 60.0,
                    "x": 2560,
                    "y": 0,
                    "scale": 1.0,
                    "disabled": True,
                },
            ]
            persisted = srv.persist_configs(specs)
            lua_out = xdg_cfg / "hypr" / "config" / "monitors.lua"
            self.assertIn(str(lua_out), persisted)
            self.assertIn(str(hypr_conf), persisted)
            for item in persisted:
                self.assertTrue(Path(item).is_relative_to(xdg_cfg))

            lua_text = lua_out.read_text(encoding="utf-8")
            self.assertIn('output = "DP-1"', lua_text)
            self.assertIn('mode = "disable"', lua_text)

            conf_text = hypr_conf.read_text(encoding="utf-8")
            self.assertIn("monitor = DP-1, 2560x1440@144.0, 0x0, 1.25", conf_text)
            self.assertIn("monitor = HDMI-A-1, disable", conf_text)
            if repo_before is not None:
                self.assertEqual(repo_conf.read_text(encoding="utf-8"), repo_before)

            # Sway & Niri persistence under XDG_CONFIG_HOME
            with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "sway", "SWAYSOCK": "/tmp/sway.sock"}, clear=False):
                sway_persisted = srv._persist_wlroots_configs(specs)
                sway_out = xdg_cfg / "sway" / "config.d" / "99-alpora-outputs.conf"
                self.assertIn(str(sway_out), sway_persisted)
                sway_text = sway_out.read_text(encoding="utf-8")
                self.assertIn("output DP-1 mode 2560x1440@144.0Hz pos 0 0 scale 1.25", sway_text)
                self.assertIn("output HDMI-A-1 disable", sway_text)

            with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "niri", "NIRI_SOCKET": "/tmp/niri.sock"}, clear=False):
                niri_persisted = srv._persist_wlroots_configs(specs)
                niri_out = xdg_cfg / "niri" / "outputs.kdl"
                self.assertIn(str(niri_out), niri_persisted)
                niri_text = niri_out.read_text(encoding="utf-8")
                self.assertIn('output "DP-1" {', niri_text)
                self.assertIn('mode "2560x1440@144.0"', niri_text)
                self.assertIn("scale 1.25", niri_text)
                self.assertIn("position x=0 y=0", niri_text)
                self.assertIn('output "HDMI-A-1" {\n    off\n}', niri_text)


if __name__ == "__main__":
    unittest.main()
