import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from poly_shell.desktop import (
    backlight_device,
    control,
    is_caffeine_active,
    restore_desktop,
    set_caffeine,
    set_night_light,
)
from poly_shell.state import ConfigError, Paths, atomic_json


class DesktopTests(unittest.TestCase):
    def test_backlight_conversion_and_missing_device(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(backlight_device(root), (None, 0))
            device = root / 'display'
            device.mkdir()
            (device / 'max_brightness').write_text('255')
            (device / 'brightness').write_text('128')
            self.assertEqual(backlight_device(root), ('display', 50))
            (device / 'max_brightness').write_text('0')
            self.assertEqual(backlight_device(root), (None, 0))

    def test_invalid_brightness_never_reaches_the_hardware_command(self):
        paths = Paths(Path('/unused'), Path('/unused'), Path('/unused'))
        for value in ('0', '-1', '101', '50; reboot', None):
            with self.subTest(value=value), patch('poly_shell.desktop.command') as run:
                with self.assertRaises(ConfigError):
                    control(paths, 'brightness', value)
                run.assert_not_called()

    def test_bluetooth_unblocks_before_enabling_and_blocks_after_disabling(self):
        paths = Paths(Path('/unused'), Path('/unused'), Path('/unused'))
        with patch('poly_shell.desktop.command') as run, patch('poly_shell.desktop.status', return_value={}):
            control(paths, 'bluetooth', 'on')
            self.assertEqual([c.args[0] for c in run.call_args_list], [
                ['rfkill', 'unblock', 'bluetooth'], ['bluetoothctl', '--timeout', '3', 'power', 'on']])
            run.reset_mock()
            control(paths, 'bluetooth', 'off')
            self.assertEqual([c.args[0] for c in run.call_args_list], [
                ['bluetoothctl', '--timeout', '3', 'power', 'off'], ['rfkill', 'block', 'bluetooth']])
            run.reset_mock()
            with self.assertRaises(ConfigError):
                control(paths, 'bluetooth', 'invalid')
            run.assert_not_called()

    def test_night_light_preference_is_reapplied_on_start(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = Paths(root / 'config', root / 'state', root / 'runtime')
            atomic_json(paths.state / 'desktop.json', {'nightLight': True})
            with patch('poly_shell.desktop.set_night_light') as apply:
                restore_desktop(paths)
                apply.assert_called_once_with(paths, True)

    def test_unsupported_action_raises_config_error(self):
        paths = Paths(Path('/unused'), Path('/unused'), Path('/unused'))
        with self.assertRaises(ConfigError):
            control(paths, 'invalid_action')

    def test_invalid_power_profile_raises_config_error(self):
        paths = Paths(Path('/unused'), Path('/unused'), Path('/unused'))
        with self.assertRaises(ConfigError):
            control(paths, 'power-profile', 'ultra-overclock')

    def test_invalid_airplane_value_raises_config_error(self):
        paths = Paths(Path('/unused'), Path('/unused'), Path('/unused'))
        with patch('poly_shell.desktop.set_airplane', side_effect=ConfigError('State must be on or off')):
            with self.assertRaises(ConfigError):
                control(paths, 'airplane', 'invalid')

    def test_hotspot_toggle_on_and_off(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = Paths(root / 'config', root / 'state', root / 'runtime')
            with patch('shutil.which', return_value='/usr/bin/nmcli'), \
                 patch('poly_shell.desktop.command') as run, \
                 patch('poly_shell.desktop.hotspot_status', return_value={'hotspot': False, 'hotspotAvailable': True}):
                run.return_value.returncode = 0
                run.return_value.stdout = 'OtherConn'
                control(paths, 'hotspot', 'on')
                self.assertTrue(any('hotspot' in c.args[0] or 'Hotspot' in c.args[0] for c in run.call_args_list))

                run.reset_mock()
                run.return_value.stdout = 'Hotspot:802-11-wireless'
                control(paths, 'hotspot', 'off')
                self.assertTrue(any('down' in c.args[0] for c in run.call_args_list))

    def test_hotspot_toggle_uses_desktop_command_for_status_check(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = Paths(root / 'config', root / 'state', root / 'runtime')

            def fake_cmd(args, check=True):
                res = MagicMock()
                res.returncode = 0
                if args[:4] == ['nmcli', '-t', '-f', 'NAME,TYPE,DEVICE']:
                    res.stdout = 'Hotspot:802-11-wireless:wlan0\n'
                elif args[:4] == ['nmcli', '-t', '-f', 'NAME,TYPE']:
                    res.stdout = 'Hotspot:802-11-wireless\n'
                elif args[:2] == ['ip', 'neigh']:
                    res.stdout = ''
                else:
                    res.stdout = ''
                return res

            with patch('shutil.which', return_value='/usr/bin/nmcli'), \
                 patch('poly_shell.desktop.command', side_effect=fake_cmd) as run:
                control(paths, 'hotspot', 'toggle')
                self.assertTrue(any(c.args[0][:3] == ['nmcli', 'connection', 'down'] for c in run.call_args_list))

    def test_hotspot_configuration_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = Paths(root / 'config', root / 'state', root / 'runtime')
            with patch('shutil.which', return_value='/usr/bin/nmcli'), \
                 patch('poly_shell.desktop.status', return_value={}):
                control(paths, 'hotspot', '{"ssid": "CustomAP", "password": "securepassword123"}')
                target = paths.config / 'hotspot.json'
                self.assertTrue(target.exists())
                import json
                saved = json.loads(target.read_text())
                self.assertEqual(saved['ssid'], 'CustomAP')
                self.assertEqual(saved['password'], 'securepassword123')

    def test_wifi_connect_personal(self):
        paths = Paths(Path('/unused'), Path('/unused'), Path('/unused'))
        with patch('shutil.which', return_value='/usr/bin/nmcli'), \
             patch('poly_shell.desktop.command') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = 'Successfully activated'
            result = control(paths, 'wifi-connect', '{"ssid": "HomeWiFi", "password": "mypassword123"}')
            self.assertEqual(result['success'], True)
            self.assertEqual(result['ssid'], 'HomeWiFi')
            self.assertEqual(run.call_args[0][0], ['nmcli', 'device', 'wifi', 'connect', 'HomeWiFi', 'password', 'mypassword123'])

    def test_wifi_connect_enterprise(self):
        paths = Paths(Path('/unused'), Path('/unused'), Path('/unused'))
        with patch('shutil.which', return_value='/usr/bin/nmcli'), \
             patch('poly_shell.desktop.command') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = ''
            result = control(paths, 'wifi-connect', '{"ssid": "UniWiFi", "identity": "student1", "password": "unipassword"}')
            self.assertEqual(result['success'], True)
            self.assertEqual(result['ssid'], 'UniWiFi')
            calls = [c.args[0] for c in run.call_args_list]
            self.assertTrue(any('802-1x.identity' in call for call in calls))
            self.assertTrue(any(['nmcli', 'connection', 'up', 'UniWiFi'] == call for call in calls))

    def test_wifi_connect_validation(self):
        paths = Paths(Path('/unused'), Path('/unused'), Path('/unused'))
        with patch('shutil.which', return_value='/usr/bin/nmcli'), \
             patch('poly_shell.desktop.command') as run:
            for bad_wifi in (
                '{"password": "test"}',
                'not-json',
                '{"ssid": "-evil", "password": "test"}',
                '{"ssid": "HomeWiFi\\n", "password": "test"}',
                '{"ssid": "CorpWiFi", "identity": "-admin", "password": "secret"}',
                '{"ssid": "CorpWiFi", "identity": "user\\n", "password": "secret"}',
            ):
                with self.assertRaises(ConfigError):
                    control(paths, 'wifi-connect', bad_wifi)
            run.assert_not_called()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hs_paths = Paths(root / 'config', root / 'state', root / 'runtime')
            with patch('shutil.which', return_value='/usr/bin/nmcli'), \
                 patch('poly_shell.desktop.command') as run:
                for bad_hs in (
                    '{"ssid": "-bad-ap", "password": "securepassword123"}',
                    '{"ssid": "Bad\\nAP", "password": "securepassword123"}',
                    '{"ssid": "GoodAP\\n", "password": "securepassword123"}',
                    '{"ssid": "GoodAP", "password": "password123\\n"}',
                ):
                    with self.assertRaises(ConfigError):
                        control(hs_paths, 'hotspot', bad_hs)
                run.assert_not_called()

    def test_night_light_uses_session_slice_systemd_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = Paths(root / 'config', root / 'state', root / 'runtime')

            def fake_cmd(args, check=True):
                res = MagicMock()
                res.stdout = ''
                res.returncode = 1 if args[0] == 'pgrep' else 0
                return res

            with patch('shutil.which', side_effect=lambda name: f'/usr/bin/{name}'), \
                 patch('poly_shell.desktop.command', side_effect=fake_cmd) as run:
                set_night_light(paths, True)

            sd_calls = [c.args[0] for c in run.call_args_list if c.args[0][0] == 'systemd-run']
            self.assertEqual(len(sd_calls), 1)
            self.assertIn('--slice=session.slice', sd_calls[0])
            self.assertIn('--unit=poly-shell-hyprsunset', sd_calls[0])
            self.assertIn('PartOf=graphical-session.target', sd_calls[0])

    def test_caffeine_uses_session_slice_unit_and_checks_live_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = Paths(root / 'config', root / 'state', root / 'runtime')
            calls = []

            def fake_cmd(args, check=True):
                calls.append(args)
                return MagicMock(returncode=0, stdout='')

            with patch('shutil.which', side_effect=lambda name: f'/usr/bin/{name}'), \
                 patch('poly_shell.desktop.command', side_effect=fake_cmd), \
                 patch('poly_shell.system.systemd.is_unit_active', return_value=True):
                self.assertTrue(set_caffeine(paths, True))
                self.assertTrue((paths.state / 'caffeine.unit').exists())
                self.assertTrue(is_caffeine_active(paths))

            sd_call = next(c for c in calls if c[0] == 'systemd-run')
            self.assertIn('--slice=session.slice', sd_call)
            self.assertIn('--unit=poly-shell-caffeine.service', sd_call)
            self.assertIn('PartOf=graphical-session.target', sd_call)

            # If caffeine unit died after a crash/restart, status must not lie.
            with patch('poly_shell.system.systemd.is_unit_active', return_value=False):
                self.assertFalse(is_caffeine_active(paths))

            with patch('poly_shell.desktop.command', side_effect=fake_cmd):
                self.assertFalse(set_caffeine(paths, False))
            self.assertIn(['systemctl', '--user', 'stop', 'poly-shell-caffeine.service'], calls)
            self.assertFalse((paths.state / 'caffeine.active').exists())


if __name__ == '__main__':
    unittest.main()
