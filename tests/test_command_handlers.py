"""Direct unit tests for CLI command handlers in poly_shell/commands/*_cmd.py."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from poly_shell.commands.desktop_cmd import (
    handle_control,
    handle_dotfiles,
    handle_lock_date,
    handle_lock_media,
    handle_osd,
    handle_project,
    handle_wallpaper,
    handle_windows_drives,
)
from poly_shell.commands.doctor_cmd import handle_doctor, handle_preflight
from poly_shell.commands.memory_cmd import handle_memory
from poly_shell.commands.organizer_cmd import handle_organizer
from poly_shell.commands.screen_cmd import handle_screen
from poly_shell.commands.shortcuts_cmd import handle_shortcuts
from poly_shell.commands.tasks_cmd import handle_task_manager, handle_tasks, open_task_manager
from poly_shell.commands.theme_cmd import (
    handle_appearance,
    handle_assets,
    handle_palette_extract,
    handle_theme,
    handle_timeline,
    handle_toolkit_refresh,
    handle_widgets,
)
from poly_shell.commands.wellbeing_cmd import handle_wellbeing
from poly_shell.core.state import ConfigError, Paths


class CommandHandlerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.paths = Paths(root / "config", root / "state", root / "runtime")

    def test_desktop_cmd_control_and_validation(self):
        out = io.StringIO()
        with patch("poly_shell.services.window_service.cascade_floating_windows", return_value=3), redirect_stdout(out):
            rc = handle_control(self.paths, SimpleNamespace(action="cascade", value=None))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue()), {"success": True, "action": "cascade", "cascaded": 3})

        out = io.StringIO()
        with patch("poly_shell.services.window_service.toggle_floating_smart") as toggle_fn, redirect_stdout(out):
            rc = handle_control(self.paths, SimpleNamespace(action="float-toggle", value=None))
        self.assertEqual(rc, 0)
        toggle_fn.assert_called_once_with()

        out = io.StringIO()
        with patch("poly_shell.commands.desktop_cmd.control", return_value={"dnd": True}) as ctrl, redirect_stdout(out):
            rc = handle_control(self.paths, SimpleNamespace(action="dnd", value=""))
        self.assertEqual(rc, 0)
        ctrl.assert_called_once_with(self.paths, "dnd", "")
        self.assertEqual(json.loads(out.getvalue()), {"dnd": True})

        with self.assertRaises(ConfigError):
            handle_control(self.paths, SimpleNamespace(action="bogus", value=None))

    def test_desktop_cmd_wallpaper_project_dotfiles_drives_osd_lock(self):
        for bad in ("-evil.png", "bad\n.png", "bad\x00.png"):
            with self.assertRaises(ConfigError):
                handle_wallpaper(self.paths, SimpleNamespace(image=bad, reset=False))
        with patch("poly_shell.commands.desktop_cmd.wallpaper") as wp:
            self.assertEqual(handle_wallpaper(self.paths, SimpleNamespace(image="/a.png", reset=True)), 0)
            wp.assert_called_once_with(self.paths, "/a.png", reset=True)

        out = io.StringIO()
        with patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run_mock, redirect_stdout(out):
            self.assertEqual(handle_project(self.paths, SimpleNamespace(mode="extend")), 0)
        self.assertIn("setMode", run_mock.call_args[0][0])
        with patch("subprocess.run", return_value=SimpleNamespace(returncode=1)):
            with self.assertRaises(ConfigError):
                handle_project(self.paths, SimpleNamespace(mode="toggle"))

        with patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run_mock:
            self.assertEqual(handle_dotfiles(self.paths, SimpleNamespace(action="stow")), 0)
            self.assertEqual(run_mock.call_args[0][0][-1], "link")
        with self.assertRaises(ConfigError):
            handle_dotfiles(self.paths, SimpleNamespace(action="unknown"))

        out = io.StringIO()
        with (
            patch("poly_shell.system.windows_fs.normalize_windows_path", return_value="/mnt/c/foo"),
            redirect_stdout(out),
        ):
            self.assertEqual(
                handle_windows_drives(self.paths, SimpleNamespace(action="normalize-path", target=r"C:\foo")), 0
            )
        self.assertEqual(out.getvalue().strip(), "/mnt/c/foo")

        with patch("poly_shell.commands.desktop_cmd.SafeRunner.run") as runner:
            self.assertEqual(handle_osd(self.paths, SimpleNamespace(kind="capslock", state="on")), 0)
            runner.assert_called_once()
        with patch("poly_shell.commands.desktop_cmd.show_indicator") as ind:
            self.assertEqual(handle_osd(self.paths, SimpleNamespace(kind="volume")), 0)
            ind.assert_called_once_with("volume")
        with self.assertRaises(ConfigError):
            handle_osd(self.paths, SimpleNamespace(kind="bad-kind"))

        out = io.StringIO()
        with patch("poly_shell.commands.desktop_cmd.lock_date", return_value="Mon 01 Jan"), redirect_stdout(out):
            self.assertEqual(handle_lock_date(self.paths, SimpleNamespace()), 0)
        self.assertEqual(out.getvalue().strip(), "Mon 01 Jan")

        with patch("poly_shell.system.lock_media.handle_cli") as media_cli:
            self.assertEqual(handle_lock_media(self.paths, SimpleNamespace(field="title")), 0)
            media_cli.assert_called_once_with("title")

    def test_doctor_and_preflight_cmds(self):
        out = io.StringIO()
        with (
            patch("poly_shell.commands.doctor_cmd.collect_diagnostic_bundle", return_value=Path("/tmp/b.tar.gz")),
            redirect_stdout(out),
        ):
            self.assertEqual(handle_doctor(self.paths, SimpleNamespace(bundle=True, output=None)), 0)
        self.assertIn("/tmp/b.tar.gz", out.getvalue())

        out = io.StringIO()
        with (
            patch(
                "poly_shell.system.programs.inventory",
                return_value=[{"name": "Python", "required": True, "available": False}],
            ),
            redirect_stdout(out),
        ):
            self.assertEqual(handle_doctor(self.paths, SimpleNamespace(bundle=False)), 1)

        out = io.StringIO()
        with (
            patch("poly_shell.commands.doctor_cmd.run_preflight", return_value={"ready": True, "checks": []}),
            redirect_stdout(out),
        ):
            self.assertEqual(handle_preflight(self.paths, SimpleNamespace(json=True)), 0)
        self.assertTrue(json.loads(out.getvalue())["ready"])

        out = io.StringIO()
        with (
            patch("poly_shell.commands.doctor_cmd.run_preflight", return_value={"ready": False}),
            patch("poly_shell.commands.doctor_cmd.format_preflight_report", return_value="NOT READY"),
            redirect_stdout(out),
        ):
            self.assertEqual(handle_preflight(self.paths, SimpleNamespace(json=False)), 1)
        self.assertEqual(out.getvalue().strip(), "NOT READY")

    def test_memory_cmd_actions(self):
        fake_state = SimpleNamespace(
            total_mb=16000.0,
            used_mb=4000.0,
            percent=25.0,
            available_mb=12000.0,
            cached_mb=1000.0,
            has_zram=True,
            zram_orig_mb=500.0,
            zram_compr_mb=200.0,
            zram_ratio=2.5,
            swap_total_mb=0.0,
            swap_used_mb=0.0,
            psi_some_avg10=0.1,
            psi_full_avg10=0.0,
            is_thrashing=False,
            workspaces=[SimpleNamespace(workspace_id=1, total_rss_mb=512.0, apps=["kitty", "firefox", "code", "bash"])],
        )
        svc = MagicMock()
        svc.get_overview.return_value = fake_state
        svc.drop_caches.return_value = {
            "dropped_caches": True,
            "compacted_memory": True,
            "available_before_mb": 1000,
            "available_after_mb": 1200,
            "reclaimed_mb": 200,
        }
        svc.eco_optimize_workspaces.return_value = {
            "success": True,
            "active_workspace": 1,
            "throttled_count": 1,
            "throttled_apps": ["steam"],
        }
        svc.get_zram_config.return_value = "[zram0]\n"
        svc.get_performance_sysctl.return_value = "vm.swappiness=10\n"

        with patch("poly_shell.commands.memory_cmd.MemoryService", return_value=svc):
            for action in ("status", "drop", "eco", "setup-zram"):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(handle_memory(SimpleNamespace(action=action)), 0)
                self.assertTrue(out.getvalue().strip())
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(handle_memory(SimpleNamespace(action="invalid")), 1)

    def test_organizer_and_shortcuts_cmds(self):
        out = io.StringIO()
        with (
            patch("poly_shell.commands.organizer_cmd.organizer", return_value={"ok": True}) as org,
            redirect_stdout(out),
        ):
            self.assertEqual(handle_organizer(self.paths, SimpleNamespace(action="import", payload="/tmp/cal.ics")), 0)
        org.assert_called_once_with(self.paths, "import", {"file": "/tmp/cal.ics"})

        with self.assertRaises(ConfigError):
            handle_organizer(self.paths, SimpleNamespace(action="list", payload="{bad"))

        out = io.StringIO()
        with (
            patch("poly_shell.commands.shortcuts_cmd.shortcuts_control", return_value={"items": []}),
            redirect_stdout(out),
        ):
            self.assertEqual(handle_shortcuts(self.paths, SimpleNamespace(action="list", payload="{}")), 0)
        with self.assertRaises(ConfigError):
            handle_shortcuts(self.paths, SimpleNamespace(action="list", payload="not-json"))

    def test_screen_cmd_mapping(self):
        with patch(
            "poly_shell.commands.screen_cmd.SafeRunner.run", return_value=SimpleNamespace(returncode=0)
        ) as runner:
            rc = handle_screen(SimpleNamespace(action="record", with_audio=True))
        self.assertEqual(rc, 0)
        cmd = runner.call_args[0][0]
        self.assertEqual(cmd[-2:], ["record-start", "--with-audio"])

    def test_tasks_cmd_and_open_task_manager(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ConfigError):
                open_task_manager(self.paths)

        with (
            patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-1"}),
            patch("poly_shell.commands.tasks_cmd.SafeRunner.run", return_value=SimpleNamespace(returncode=0)) as runner,
        ):
            self.assertEqual(handle_task_manager(self.paths, SimpleNamespace()), 0)
        runner.assert_called_once()

        fake_tm = MagicMock()
        fake_tm.get_processes.return_value = [{"pid": 1}]
        with patch("poly_shell.task_manager", fake_tm):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(
                    handle_tasks(
                        self.paths, SimpleNamespace(kill=None, service=None, startup_toggle=None, tab="processes")
                    ),
                    0,
                )
            self.assertEqual(json.loads(out.getvalue()), [{"pid": 1}])

            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(
                    handle_tasks(
                        self.paths, SimpleNamespace(kill=42, sig=9, service=None, startup_toggle=None, tab="processes")
                    ),
                    0,
                )
            fake_tm.kill_process.assert_called_once_with(42, sig=9)

            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(
                    handle_tasks(
                        self.paths,
                        SimpleNamespace(kill=None, service=("foo", "restart"), startup_toggle=None, tab="processes"),
                    ),
                    0,
                )
            fake_tm.control_service.assert_called_once_with("foo", "restart")

            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(
                    handle_tasks(
                        self.paths,
                        SimpleNamespace(kill=None, service=None, startup_toggle=("app", "on"), tab="processes"),
                    ),
                    0,
                )
            fake_tm.toggle_startup_item.assert_called_once_with("app", True)

    def test_theme_and_wellbeing_cmds(self):
        with self.assertRaises(ConfigError):
            handle_widgets(self.paths, SimpleNamespace(action="list", payload="[]"))
        with self.assertRaises(ConfigError):
            handle_theme(self.paths, SimpleNamespace(action="list", payload="{bad"))
        with self.assertRaises(ConfigError):
            handle_timeline(self.paths, SimpleNamespace(action="get", payload="{bad"))
        with self.assertRaises(ConfigError):
            handle_appearance(self.paths, SimpleNamespace(action="get", payload="{bad"))

        out = io.StringIO()
        with (
            patch("poly_shell.commands.theme_cmd.theme_control", return_value={"ok": True}),
            patch("poly_shell.commands.theme_cmd.timeline_control", return_value={"ok": True}),
            patch("poly_shell.commands.theme_cmd.widgets_control", return_value={"ok": True}),
            patch("poly_shell.commands.theme_cmd.appearance_control", return_value={"ok": True}),
            patch("poly_shell.commands.theme_cmd.extract_palette_from_image", return_value={"accent": "#aabbcc"}),
            patch("poly_shell.commands.theme_cmd.install_assets", return_value={"installed": True}),
            patch("poly_shell.commands.theme_cmd.refresh_toolkit", return_value={"busy": True}),
            patch("poly_shell.commands.theme_cmd.schedule_toolkit") as sched,
            redirect_stdout(out),
        ):
            self.assertEqual(handle_theme(self.paths, SimpleNamespace(action="list", payload="{}")), 0)
            self.assertEqual(handle_timeline(self.paths, SimpleNamespace(action="get", payload="{}")), 0)
            self.assertEqual(handle_widgets(self.paths, SimpleNamespace(action="list", payload="{}")), 0)
            self.assertEqual(handle_appearance(self.paths, SimpleNamespace(action="get", payload="{}")), 0)
            self.assertEqual(handle_palette_extract(self.paths, SimpleNamespace(image="/x.png")), 0)
            self.assertEqual(handle_assets(self.paths, SimpleNamespace(action="install")), 0)
            self.assertEqual(handle_toolkit_refresh(self.paths, SimpleNamespace()), 0)
            sched.assert_called_once_with(self.paths)

        mock_tracker = MagicMock()
        mock_tracker.get_summary.return_value = {
            "date": "2026-12-07",
            "total_minutes": 95,
            "apps": [{"name": "firefox", "minutes": 60.0}],
        }
        with patch("poly_shell.commands.wellbeing_cmd.WellbeingTracker", return_value=mock_tracker):
            out_json = io.StringIO()
            with redirect_stdout(out_json):
                self.assertEqual(handle_wellbeing(self.paths, SimpleNamespace(date="", json=True)), 0)
            self.assertEqual(json.loads(out_json.getvalue())["total_minutes"], 95)

            out_txt = io.StringIO()
            with redirect_stdout(out_txt):
                self.assertEqual(handle_wellbeing(self.paths, SimpleNamespace(date="2026-12-07", json=False)), 0)
            self.assertIn("1h 35m total screen time", out_txt.getvalue())


if __name__ == "__main__":
    unittest.main()
