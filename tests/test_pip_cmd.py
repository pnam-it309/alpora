import argparse
import unittest
from unittest.mock import patch

from poly_shell.commands.pip_cmd import (
    DEFAULT_SIZES,
    PRESET_URLS,
    detect_browser,
    handle_pip,
    launch_video_pip,
)


class TestPipCmd(unittest.TestCase):
    def test_presets_and_sizes(self):
        self.assertIn("tiktok", PRESET_URLS)
        self.assertIn("shorts", PRESET_URLS)
        self.assertIn("youtube", PRESET_URLS)

        self.assertEqual(DEFAULT_SIZES["vertical"], (360, 640))
        self.assertEqual(DEFAULT_SIZES["landscape"], (540, 304))

    @patch("shutil.which")
    def test_detect_browser_found(self, mock_which):
        mock_which.side_effect = lambda cmd: "/usr/bin/chromium" if cmd == "chromium" else None
        browser = detect_browser()
        self.assertEqual(browser, "/usr/bin/chromium")

    @patch("shutil.which")
    def test_detect_browser_none(self, mock_which):
        mock_which.return_value = None
        browser = detect_browser()
        self.assertIsNone(browser)

    @patch("poly_shell.commands.pip_cmd.detect_browser")
    @patch("poly_shell.commands.pip_cmd.shutil.which", return_value=None)
    @patch("subprocess.Popen")
    def test_launch_video_pip_vertical_tiktok_popen_fallback(self, mock_popen, _mock_which, mock_detect):
        mock_detect.return_value = "/usr/bin/chromium"
        res = launch_video_pip("tiktok")
        self.assertEqual(res, 0)
        mock_popen.assert_called_once()
        cmd = mock_popen.call_args[0][0]
        self.assertIn("/usr/bin/chromium", cmd)
        self.assertTrue(any("--app=https://www.tiktok.com" in arg for arg in cmd))
        self.assertTrue(any("--class=alpora-pip-vertical" in arg for arg in cmd))
        self.assertTrue(any("--window-size=360,640" in arg for arg in cmd))

    @patch("poly_shell.commands.pip_cmd.detect_browser")
    @patch("poly_shell.commands.pip_cmd.shutil.which", return_value="/usr/bin/systemd-run")
    @patch("subprocess.run")
    def test_launch_video_pip_uses_app_slice_and_xdg_state_home(self, mock_run, _mock_which, mock_detect):
        import os
        import tempfile
        from unittest.mock import MagicMock

        mock_detect.return_value = "/usr/bin/chromium"
        mock_run.return_value = MagicMock(returncode=0, stderr="")
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"XDG_STATE_HOME": tmpdir}):
                res = launch_video_pip("youtube")
        self.assertEqual(res, 0)
        cmd = mock_run.call_args[0][0]
        self.assertEqual(cmd[0], "systemd-run")
        self.assertIn("--slice=app.slice", cmd)
        self.assertIn("ExitType=cgroup", cmd)
        self.assertTrue(any(arg == f"--user-data-dir={tmpdir}/alpora/pip-profile" for arg in cmd))
        self.assertTrue(any("--class=alpora-pip-landscape" in arg for arg in cmd))
        self.assertTrue(any("--window-size=540,304" in arg for arg in cmd))

    @patch("poly_shell.commands.pip_cmd.launch_video_pip")
    def test_handle_pip_cli(self, mock_launch):
        mock_launch.return_value = 0
        args = argparse.Namespace(
            target="shorts",
            mode="vertical",
            width=400,
            height=700
        )
        res = handle_pip(args)
        self.assertEqual(res, 0)
        mock_launch.assert_called_once_with(target="shorts", mode="vertical", width=400, height=700)


if __name__ == "__main__":
    unittest.main()

