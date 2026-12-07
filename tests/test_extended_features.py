import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from poly_shell.core.daemon_routes import _extract_app_class, register_extended_routes
from poly_shell.services.bluetooth_service import BluetoothService
from poly_shell.services.caldav_sync import get_caldav_status, save_caldav_config
from poly_shell.services.file_inspector import FileInspectorService
from poly_shell.services.game_watcher import GameWatcher
from poly_shell.state import ConfigError, Paths, atomic_json
from poly_shell.system.network_controls import connect_wifi
from poly_shell.widgets import DEFAULTS as WIDGET_DEFAULTS
from poly_shell.widgets import values_for


class FakeIpcServer:
    def __init__(self):
        self.handlers = {}
        self.is_running = True
        self.events = []

    def register_handler(self, name, fn):
        self.handlers[name] = fn

    def broadcast(self, env):
        self.events.append(env)


class TestExtendedFeatures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = Paths(self.root / "config", self.root / "state", self.root / "runtime")

    def test_connect_wifi_eap_ttls_tls_and_cert_validation(self):
        ca_file = self.root / "ca.pem"
        client_cert = self.root / "client.crt"
        client_key = self.root / "client.key"
        for f in (ca_file, client_cert, client_key):
            f.write_text("dummy", encoding="utf-8")

        calls = []

        def fake_cmd(args, *, check=True):
            calls.append(list(args))
            return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

        with patch("shutil.which", return_value="/usr/bin/nmcli"):
            res = connect_wifi(
                {
                    "ssid": "CampusNet",
                    "identity": "alice@uni.edu",
                    "password": "secret",
                    "eapMethod": "ttls",
                    "phase2Auth": "pap",
                    "caCert": str(ca_file),
                },
                run_command=fake_cmd,
            )
            self.assertEqual(res["eap"], "ttls")
            add_cmd = next(c for c in calls if "add" in c)
            self.assertIn("ttls", add_cmd)
            self.assertIn("pap", add_cmd)
            self.assertIn(str(ca_file.resolve()), add_cmd)

            calls.clear()
            res_tls = connect_wifi(
                {
                    "ssid": "CorpTLS",
                    "identity": "alice",
                    "eapMethod": "tls",
                    "clientCert": str(client_cert),
                    "privateKey": str(client_key),
                },
                run_command=fake_cmd,
            )
            self.assertEqual(res_tls["eap"], "tls")
            tls_cmd = next(c for c in calls if "add" in c)
            self.assertIn(str(client_cert.resolve()), tls_cmd)
            self.assertIn(str(client_key.resolve()), tls_cmd)

            with self.assertRaises(ConfigError):
                connect_wifi(
                    {"ssid": "CorpTLS", "identity": "alice", "eapMethod": "ttls", "password": "x", "caCert": str(self.root / "missing.pem")},
                    run_command=fake_cmd,
                )

    def test_caldav_config_status_and_save(self):
        self.assertFalse(get_caldav_status(self.paths)["configured"])
        with patch("poly_shell.services.caldav_sync._store_secret_tool", return_value=True) as mock_store:
            saved = save_caldav_config(self.paths, "https://cloud.example.com/dav", "pnam", "s3cr3t")
            self.assertTrue(saved["success"])
            self.assertTrue(saved["keyring_saved"])
            mock_store.assert_called_once_with("pnam", "s3cr3t")
        status = get_caldav_status(self.paths)
        self.assertTrue(status["configured"])
        self.assertEqual(status["username"], "pnam")

    def test_widgets_day_and_notifications_migration(self):
        legacy = deepcopy(WIDGET_DEFAULTS)
        legacy.pop("day", None)
        legacy.pop("notifications", None)
        atomic_json(self.paths.config / "widgets.json", {"schemaVersion": 1, "values": legacy})
        loaded = values_for(self.paths)
        self.assertIn("day", loaded)
        self.assertIn("notifications", loaded)

    def test_game_watcher_detects_and_toggles_game_mode(self):
        proc_dir = self.root / "proc"
        (proc_dir / "4242").mkdir(parents=True)
        (proc_dir / "4242" / "comm").write_text("gamescope\n", encoding="utf-8")

        gm = SimpleNamespace(
            _active=False,
            get_state=lambda: SimpleNamespace(active=gm._active),
            enable=lambda _g="": (setattr(gm, "_active", True) or True),
            disable=lambda: (setattr(gm, "_active", False) or True),
        )
        ipc = FakeIpcServer()
        watcher = GameWatcher(gm, paths=self.paths, ipc_server=ipc)

        self.assertTrue(watcher.poll_once(proc_root=proc_dir))
        self.assertTrue(gm._active)
        self.assertEqual(watcher.get_status()["active_game"], "gamescope")

        (proc_dir / "4242" / "comm").write_text("bash\n", encoding="utf-8")
        self.assertTrue(watcher.poll_once(proc_root=proc_dir))
        self.assertFalse(gm._active)

        status = watcher.set_enabled(False)
        self.assertFalse(status["enabled"])

    def test_daemon_routes_and_bluetooth_parse_and_file_inspector(self):
        parsed = BluetoothService._parse_device_lines("Device AA:BB:CC:DD:EE:FF Pixel Buds\n")
        self.assertEqual(parsed, [("AA:BB:CC:DD:EE:FF", "Pixel Buds")])
        self.assertEqual(_extract_app_class("activewindow", "firefox,Docs"), "firefox")
        self.assertEqual(_extract_app_class("window_focus", "kitty"), "kitty")

        bad_inspect = FileInspectorService.inspect("")
        self.assertFalse(bad_inspect["exists"])
        self.assertIn("error", bad_inspect)

        gm = SimpleNamespace(get_state=lambda: SimpleNamespace(active=False), enable=lambda _g="": True, disable=lambda: True)
        daemon = SimpleNamespace(
            memory_service=SimpleNamespace(get_overview=lambda: SimpleNamespace(to_dict=lambda: {"used_mb": 100})),
            wellbeing_tracker=SimpleNamespace(get_summary=lambda _d="": {"total_minutes": 12, "apps": []}),
            snapshot_service=SimpleNamespace(delete_snapshot=lambda sid, cfg: {"success": True, "id": sid, "config": cfg}),
            game_watcher=GameWatcher(gm, paths=self.paths),
        )
        ipc = FakeIpcServer()
        register_extended_routes(daemon, ipc)

        for route in ("memory.status", "wellbeing.summary", "snapshot.delete", "files.inspect", "gamemode.auto", "audio.cards", "caldav.status"):
            self.assertIn(route, ipc.handlers)

        self.assertEqual(ipc.handlers["memory.status"]({}), {"used_mb": 100})
        self.assertEqual(ipc.handlers["wellbeing.summary"]({}), {"total_minutes": 12, "apps": []})
        self.assertEqual(ipc.handlers["snapshot.delete"]({"id": "7", "config": "root"}), {"success": True, "id": 7, "config": "root"})
        with self.assertRaises(ConfigError):
            ipc.handlers["snapshot.delete"]({"id": "not-an-int"})


if __name__ == "__main__":
    unittest.main()
