"""Verify poly-shell restart and stop reload systemd before stopping the unit."""
from __future__ import annotations

import subprocess
import unittest
from unittest.mock import MagicMock, call, patch

from poly_shell import cli


class ServiceCommandsTests(unittest.TestCase):
    def test_restart_calls_daemon_reload_before_stop_then_start(self):
        events: list[tuple[str, tuple]] = []

        def fake_systemctl(*args, **_kwargs):
            events.append(("systemctl", args))
            return MagicMock(returncode=0)

        def fake_start(_paths):
            events.append(("start", ()))

        with patch.object(cli, "systemctl", side_effect=fake_systemctl) as mock_systemctl, patch.object(
            cli, "start", side_effect=fake_start
        ) as mock_start:
            rc = cli.main(["restart"])

        self.assertEqual(rc, 0)
        self.assertEqual(
            mock_systemctl.call_args_list,
            [call("daemon-reload"), call("stop", "poly-shell.service")],
        )
        mock_start.assert_called_once()
        self.assertEqual(
            events,
            [
                ("systemctl", ("daemon-reload",)),
                ("systemctl", ("stop", "poly-shell.service")),
                ("start", ()),
            ],
        )

    def test_stop_calls_daemon_reload_before_stop(self):
        with patch.object(cli, "systemctl", return_value=MagicMock(returncode=0)) as mock_systemctl, patch.object(
            cli, "start"
        ) as mock_start:
            rc = cli.main(["stop"])

        self.assertEqual(rc, 0)
        self.assertEqual(
            mock_systemctl.call_args_list,
            [call("daemon-reload"), call("stop", "poly-shell.service")],
        )
        mock_start.assert_not_called()

    def test_reload_failure_aborts_before_stop_or_start(self):
        error = subprocess.CalledProcessError(1, ["systemctl", "--user", "daemon-reload"])
        for command in ("restart", "stop"):
            with self.subTest(command=command):
                with patch.object(cli, "systemctl", side_effect=error) as mock_systemctl, patch.object(
                    cli, "start"
                ) as mock_start:
                    rc = cli.main([command])
                self.assertEqual(rc, 1)
                self.assertEqual(mock_systemctl.call_args_list, [call("daemon-reload")])
                mock_start.assert_not_called()

    def test_start_skips_import_environment_when_whitelist_empty(self):
        import os
        import tempfile
        from pathlib import Path

        from poly_shell.core.state import Paths

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = Paths(root / "cfg", root / "state", root / "rt")
            paths.runtime.mkdir(parents=True)
            (paths.runtime / "ready").write_text("1")

            def fake_systemctl(action, *args, **_kwargs):
                res = MagicMock()
                res.returncode = 0 if action in ("is-active", "start", "daemon-reload", "reset-failed") else 1
                return res

            with patch.dict(os.environ, {"SECRET_API_TOKEN": "topsecret"}, clear=True), patch.object(
                cli, "runtime_check", return_value="ok"
            ), patch.object(cli, "systemctl", side_effect=fake_systemctl) as mock_systemctl:
                cli.start(paths)

            imported = [c for c in mock_systemctl.call_args_list if c.args and c.args[0] == "import-environment"]
            self.assertEqual(imported, [])


if __name__ == "__main__":
    unittest.main()
