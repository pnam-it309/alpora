import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from poly_shell.state import Paths
from poly_shell.toolkit_refresh import refresh, schedule


class ToolkitRefreshTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.paths = Paths(root / 'config/poly-shell', root / 'state', root / 'runtime')
        css = self.paths.config.parent / 'gtk-4.0/poly-palette.css'
        css.parent.mkdir(parents=True)
        css.write_text('window { background: #123456; }')

    def reply(self, owner=True, busy=False):
        def run(command, **kwargs):
            if command[0] == 'systemd-run':
                return CompletedProcess(command, 0, '')
            if 'NameHasOwner' in command[-2]:
                return CompletedProcess(command, 0, '(true,)' if owner else '(false,)')
            if command[-1] == 'Busy':
                return CompletedProcess(command, 0, '(<true>,)' if busy else '(<false>,)')
            if command[-1] == 'OpenLocations':
                return CompletedProcess(command, 0, "(<['file:///home/user/a%20b', 'file:///home/user/project']>,)")
            return CompletedProcess(command, 255, '')  # Quit can outlive its D-Bus reply.
        return run

    def test_schedule_places_timer_in_background_slice(self):
        with patch('poly_shell.toolkit_refresh.Paths.current', return_value=self.paths), \
             patch('poly_shell.toolkit_refresh.subprocess.run', return_value=CompletedProcess([], 0, '')) as run:
            schedule(self.paths)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], 'systemd-run')
        self.assertIn('--slice=background.slice', cmd)
        self.assertIn('--unit=poly-shell-toolkit-refresh', cmd)

    def test_absent_file_manager_is_not_started(self):
        with patch('poly_shell.toolkit_refresh.subprocess.run', side_effect=self.reply(owner=False)), patch('poly_shell.toolkit_refresh.subprocess.Popen') as launch:
            self.assertFalse(refresh(self.paths)['refreshed'])
            launch.assert_not_called()

    def test_busy_file_operations_are_not_interrupted(self):
        with patch('poly_shell.toolkit_refresh.subprocess.run', side_effect=self.reply(busy=True)) as run, patch('poly_shell.toolkit_refresh.subprocess.Popen') as launch:
            self.assertTrue(refresh(self.paths)['deferred'])
            self.assertFalse(any(command.args[0][0] == 'nautilus' for command in run.call_args_list))
            launch.assert_not_called()
            self.assertFalse((self.paths.state / 'toolkit-refresh.json').exists())

    def test_refresh_relaunches_nautilus_in_app_slice_and_skips_unchanged(self):
        with patch('poly_shell.toolkit_refresh.shutil.which', return_value='/usr/bin/systemd-run'), \
             patch('poly_shell.toolkit_refresh.subprocess.run', side_effect=self.reply()) as run, \
             patch('poly_shell.toolkit_refresh.subprocess.Popen') as launch, \
             patch('poly_shell.toolkit_refresh.time.sleep'):
            self.assertTrue(refresh(self.paths)['refreshed'])
            sd_calls = [c.args[0] for c in run.call_args_list if c.args[0][0] == 'systemd-run']
            self.assertEqual(len(sd_calls), 1)
            self.assertIn('--slice=app.slice', sd_calls[0])
            self.assertIn('ExitType=cgroup', sd_calls[0])
            self.assertEqual(sd_calls[0][-5:], ['nautilus', '--new-window', '--', 'file:///home/user/a%20b', 'file:///home/user/project'])
            launch.assert_not_called()
            self.assertFalse(refresh(self.paths)['refreshed'])

    def test_refresh_falls_back_to_popen_without_systemd_run(self):
        with patch('poly_shell.toolkit_refresh.shutil.which', return_value=None), \
             patch('poly_shell.toolkit_refresh.subprocess.run', side_effect=self.reply()), \
             patch('poly_shell.toolkit_refresh.subprocess.Popen') as launch, \
             patch('poly_shell.toolkit_refresh.time.sleep'):
            self.assertTrue(refresh(self.paths)['refreshed'])
            self.assertEqual(launch.call_args.args[0], ['nautilus', '--new-window', '--', 'file:///home/user/a%20b', 'file:///home/user/project'])
