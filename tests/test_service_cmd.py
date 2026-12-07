"""Unit tests for poly-shell service command, parser, and systemd unit config."""
from __future__ import annotations

import argparse
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from poly_shell.commands.parser import build_parser
from poly_shell.commands.service_cmd import SERVICE_UNIT, VALID_ACTIONS, handle_service
from poly_shell.core.state import ROOT, Paths
from poly_shell.system.integration import (
    alpora_shell_unit_text,
    session_target_text,
    unit_text,
    watchdog_unit_text,
)


class ServiceCmdTests(unittest.TestCase):
    def setUp(self):
        self.paths = MagicMock(spec=Paths)

    @patch("subprocess.run")
    def test_service_status(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)
        args = argparse.Namespace(action="status")
        ret = handle_service(self.paths, args)
        self.assertEqual(ret, 0)
        mock_run.assert_called_once_with(["systemctl", "--user", "status", "--no-pager", SERVICE_UNIT])

    @patch("subprocess.run")
    def test_service_lifecycle_actions(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)
        for act in ("start", "stop", "restart", "enable", "disable"):
            with self.subTest(action=act):
                mock_run.reset_mock()
                args = argparse.Namespace(action=act)
                ret = handle_service(self.paths, args)
                self.assertEqual(ret, 0)
                mock_run.assert_called_once_with(["systemctl", "--user", act, SERVICE_UNIT])

    @patch("subprocess.run")
    def test_service_logs_default(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)
        args = argparse.Namespace(action="logs")
        ret = handle_service(self.paths, args)
        self.assertEqual(ret, 0)
        mock_run.assert_called_once_with(
            ["journalctl", "--user", "-u", SERVICE_UNIT, "-n", "80", "--no-pager"]
        )

    @patch("subprocess.run")
    def test_service_logs_custom_options(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)
        args = argparse.Namespace(action="logs", lines=50, follow=True)
        ret = handle_service(self.paths, args)
        self.assertEqual(ret, 0)
        mock_run.assert_called_once_with(
            ["journalctl", "--user", "-u", SERVICE_UNIT, "-n", "50", "-f"]
        )

    @patch("subprocess.run")
    def test_service_custom_unit(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)
        args = argparse.Namespace(action="restart", unit="custom.service")
        ret = handle_service(self.paths, args)
        self.assertEqual(ret, 0)
        mock_run.assert_called_once_with(["systemctl", "--user", "restart", "custom.service"])

    def test_service_unknown_action(self):
        args = argparse.Namespace(action="unknown_action")
        ret = handle_service(self.paths, args)
        self.assertEqual(ret, 1)

    @patch("subprocess.run", side_effect=OSError("systemctl not found"))
    def test_service_subprocess_error(self, mock_run):
        args = argparse.Namespace(action="status")
        ret = handle_service(self.paths, args)
        self.assertEqual(ret, 1)

    def test_parser_service_command(self):
        parser = build_parser("1.0.0")

        # Default action should be "status"
        args = parser.parse_args(["service"])
        self.assertEqual(args.command, "service")
        self.assertEqual(args.action, "status")
        self.assertEqual(args.lines, 80)
        self.assertFalse(args.follow)

        # All supported actions
        for act in VALID_ACTIONS:
            args = parser.parse_args(["service", act])
            self.assertEqual(args.command, "service")
            self.assertEqual(args.action, act)

        # Flags for logs
        args = parser.parse_args(["service", "logs", "-n", "100", "-f"])
        self.assertEqual(args.action, "logs")
        self.assertEqual(args.lines, 100)
        self.assertTrue(args.follow)

    @patch("poly_shell.commands.handle_service")
    def test_cli_dispatch_service(self, mock_handle):
        mock_handle.return_value = 0
        from poly_shell.cli import main
        ret = main(["service", "restart"])
        self.assertEqual(ret, 0)
        self.assertTrue(mock_handle.called)

    def test_unit_text_systemd_properties(self):
        text = unit_text(Path("/usr/bin/poly-shell"))
        self.assertIn("Slice=session.slice", text)
        self.assertIn("OOMPolicy=continue", text)
        self.assertIn("Restart=on-failure", text)
        self.assertIn("RestartSec=2", text)
        self.assertIn("StartLimitBurst=3", text)

        alpora_text = alpora_shell_unit_text(Path("/usr/bin/poly-shell"))
        self.assertIn("Slice=session.slice", alpora_text)
        self.assertIn("OOMPolicy=continue", alpora_text)
        self.assertIn("Restart=on-failure", alpora_text)
        self.assertIn("RestartSec=2", alpora_text)
        self.assertIn("StartLimitBurst=3", alpora_text)

        watchdog_text = watchdog_unit_text(Path("/usr/bin/poly-shell"))
        self.assertIn("Slice=session.slice", watchdog_text)
        self.assertIn("Restart=on-failure", watchdog_text)
        self.assertIn("RestartSec=2", watchdog_text)
        self.assertIn("watchdog run", watchdog_text)

        target_text = session_target_text()
        self.assertIn("Wants=alpora-shell.service alpora-watchdog.service", target_text)

    def test_dotfiles_service_systemd_properties(self):
        for filename in ("poly-shell.service", "alpora-shell.service", "alpora-watchdog.service"):
            with self.subTest(file=filename):
                service_file = ROOT / f"dotfiles/systemd/.config/systemd/user/{filename}"
                self.assertTrue(service_file.exists(), f"Missing {service_file}")
                content = service_file.read_text(encoding="utf-8")
                self.assertIn("Slice=session.slice", content)
                self.assertIn("Restart=on-failure", content)
                self.assertIn("RestartSec=2", content)
                self.assertIn("StartLimitBurst=3", content)
                if filename in ("poly-shell.service", "alpora-shell.service"):
                    self.assertIn("OOMPolicy=continue", content)

        target_file = ROOT / "dotfiles/systemd/.config/systemd/user/alpora-session.target"
        self.assertTrue(target_file.exists(), f"Missing {target_file}")
        self.assertIn("Wants=alpora-shell.service alpora-watchdog.service", target_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
