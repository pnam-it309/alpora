"""Tests for BluetoothService discovery, status, pairing, and connection management."""
import unittest
from unittest.mock import MagicMock, patch

from poly_shell.services.bluetooth_service import BluetoothService


class TestBluetoothService(unittest.TestCase):
    """Verify BluetoothService operations and command parsing."""

    @patch("poly_shell.adapters.base.SafeRunner.is_available")
    def test_status_when_unavailable(self, mock_avail):
        mock_avail.return_value = False
        status = BluetoothService.get_status()
        self.assertFalse(status["available"])
        self.assertFalse(status["powered"])

    @patch("poly_shell.adapters.base.SafeRunner.run")
    @patch("poly_shell.adapters.base.SafeRunner.is_available")
    def test_status_when_powered_on(self, mock_avail, mock_run):
        mock_avail.return_value = True
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = """
Controller 00:1A:7D:DA:71:13 (public)
\tName: ALPORA-Host
\tAlias: ALPORA-Host
\tClass: 0x006c010c
\tPowered: yes
\tPowerState: on
\tDiscoverable: yes
\tDiscovering: no
"""
        mock_run.return_value = mock_proc

        status = BluetoothService.get_status()
        self.assertTrue(status["available"])
        self.assertTrue(status["powered"])
        self.assertTrue(status["discoverable"])
        self.assertFalse(status["discovering"])

    @patch("poly_shell.adapters.base.SafeRunner.run")
    @patch("poly_shell.adapters.base.SafeRunner.is_available")
    def test_list_devices(self, mock_avail, mock_run):
        mock_avail.return_value = True
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = """
Device 88:C9:E8:12:34:56 Sony WH-1000XM4
Device 00:1B:66:AA:BB:CC Keychron K2
"""
        mock_run.return_value = mock_proc

        devices = BluetoothService.list_devices()
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0]["mac"], "88:C9:E8:12:34:56")
        self.assertEqual(devices[0]["name"], "Sony WH-1000XM4")
        self.assertEqual(devices[1]["name"], "Keychron K2")

    @patch("poly_shell.adapters.base.SafeRunner.run")
    @patch("poly_shell.adapters.base.SafeRunner.is_available", return_value=True)
    def test_list_devices_distinguishes_paired_vs_discovered(self, _mock_avail, mock_run):
        all_proc = MagicMock(
            returncode=0,
            stdout="Device 88:C9:E8:12:34:56 Sony WH-1000XM4\nDevice AA:BB:CC:DD:EE:FF Guest Buds\n",
        )
        paired_proc = MagicMock(returncode=0, stdout="Device 88:C9:E8:12:34:56 Sony WH-1000XM4\n")
        mock_run.side_effect = [all_proc, paired_proc]

        devices = BluetoothService.list_devices()
        self.assertEqual(len(devices), 2)
        self.assertTrue(devices[0]["paired"])
        self.assertFalse(devices[1]["paired"])

    @patch("poly_shell.adapters.base.SafeRunner.run")
    @patch("poly_shell.adapters.base.SafeRunner.is_available")
    def test_pair_and_connect(self, mock_avail, mock_run):
        mock_avail.return_value = True
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "Pairing successful"
        mock_run.return_value = mock_proc

        pair_res = BluetoothService.pair("88:C9:E8:12:34:56")
        self.assertTrue(pair_res["success"])

        conn_res = BluetoothService.connect("88:C9:E8:12:34:56")
        self.assertTrue(conn_res)

        disconn_res = BluetoothService.disconnect("88:C9:E8:12:34:56")
        self.assertTrue(disconn_res)

    @patch("poly_shell.adapters.base.SafeRunner.run")
    @patch("poly_shell.adapters.base.SafeRunner.is_available")
    def test_pair_with_pin_and_trust(self, mock_avail, mock_run):
        mock_avail.return_value = True
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "Pairing successful"
        mock_proc.stderr = ""
        mock_run.return_value = mock_proc

        res = BluetoothService.pair("88:C9:E8:12:34:56", pin="1234")
        self.assertTrue(res["success"])
        mock_run.assert_called_with(
            ["bluetoothctl", "--timeout", "10", "pair", "88:C9:E8:12:34:56"],
            timeout=10.0,
            input_text="1234\n",
        )
        self.assertTrue(BluetoothService.trust("88:C9:E8:12:34:56"))

    def test_rejects_invalid_mac_address(self):
        res = BluetoothService.pair("invalid-mac")
        self.assertFalse(res["success"])
        self.assertFalse(BluetoothService.trust("not-a-mac"))
        self.assertFalse(BluetoothService.connect("not-a-mac"))

    @patch("poly_shell.services.bluetooth_service.SafeRunner.is_available", return_value=True)
    @patch("poly_shell.services.bluetooth_service.subprocess.Popen")
    def test_scan_async_and_pair_async_do_not_block(self, mock_popen, _mock_avail):
        mock_proc = MagicMock()
        mock_proc.poll.return_value = 0
        mock_proc.wait.return_value = 0
        mock_popen.return_value = mock_proc

        events = []

        class FakeIpc:
            is_running = True

            def broadcast(self, env):
                events.append(env)

        scan_res = BluetoothService.scan_async(True, duration=3.0, ipc_server=FakeIpc())
        self.assertTrue(scan_res["started"])
        self.assertTrue(scan_res["scanning"])

        bad_pair = BluetoothService.pair_async("invalid", ipc_server=FakeIpc())
        self.assertFalse(bad_pair["success"])

        with patch.object(BluetoothService, "pair", return_value={"success": True, "mac": "88:C9:E8:12:34:56"}):
            pair_res = BluetoothService.pair_async("88:C9:E8:12:34:56", ipc_server=FakeIpc())
            self.assertTrue(pair_res["success"])
            self.assertTrue(pair_res["pending"])
            import time
            deadline = time.monotonic() + 2.0
            while not any(e.event == "bluetooth.pair_result" for e in events) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(any(e.event == "bluetooth.pair_result" and e.data["success"] for e in events))

    @patch("poly_shell.services.bluetooth_service.SafeRunner.is_available", return_value=True)
    @patch("poly_shell.services.bluetooth_service.subprocess.Popen")
    def test_scan_async_timeout_terminates_process(self, mock_popen, _mock_avail):
        import subprocess
        import time

        mock_proc = MagicMock()
        mock_proc.poll.side_effect = [None, 0]
        mock_proc.wait.side_effect = [subprocess.TimeoutExpired("bluetoothctl", 4), 0]
        mock_popen.return_value = mock_proc

        events = []

        class FakeIpc:
            is_running = True

            def broadcast(self, env):
                events.append(env)

        with patch.object(BluetoothService, "list_devices", return_value=[]):
            res = BluetoothService.scan_async(True, duration=2.0, ipc_server=FakeIpc())
            self.assertTrue(res["started"])
            deadline = time.monotonic() + 2.0
            while not any(e.event == "bluetooth.scan_finished" for e in events) and time.monotonic() < deadline:
                time.sleep(0.02)
            mock_proc.terminate.assert_called()


if __name__ == "__main__":
    unittest.main()
