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
from poly_shell.services.game_mode import GameModeService
from poly_shell.services.game_watcher import GameWatcher
from poly_shell.services.privacy_service import PrivacyService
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
                    {
                        "ssid": "CorpTLS",
                        "identity": "alice",
                        "eapMethod": "ttls",
                        "password": "x",
                        "caCert": str(self.root / "missing.pem"),
                    },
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
        self.assertFalse(status["allow_insecure_http"])

        with patch("poly_shell.services.caldav_sync._store_secret_tool", return_value=True):
            save_caldav_config(self.paths, "http://127.0.0.1:5232/dav", "pnam", "pw", allow_insecure_http=True)
        self.assertTrue(get_caldav_status(self.paths)["allow_insecure_http"])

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

        gm = GameModeService(paths=self.paths)
        ipc = FakeIpcServer()
        watcher = GameWatcher(gm, paths=self.paths, ipc_server=ipc)

        with (
            patch("poly_shell.services.game_mode.SafeRunner.is_available", return_value=False),
            patch("poly_shell.services.game_mode.os.setpriority"),
            patch("poly_shell.services.game_mode.glob.glob", return_value=[]),
        ):
            self.assertTrue(watcher.poll_once(proc_root=proc_dir))
            self.assertTrue(gm.get_state().enabled)
            status_on = watcher.get_status()
            self.assertEqual(status_on["active_game"], "gamescope")
            self.assertTrue(status_on["game_mode_active"])

            (proc_dir / "4242" / "comm").write_text("bash\n", encoding="utf-8")
            self.assertTrue(watcher.poll_once(proc_root=proc_dir))
            self.assertFalse(gm.get_state().enabled)
            self.assertFalse(watcher.get_status()["game_mode_active"])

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

        gm = GameModeService(paths=self.paths)
        daemon = SimpleNamespace(
            memory_service=SimpleNamespace(get_overview=lambda: SimpleNamespace(to_dict=lambda: {"used_mb": 100})),
            wellbeing_tracker=SimpleNamespace(get_summary=lambda _d="": {"total_minutes": 12, "apps": []}),
            snapshot_service=SimpleNamespace(
                delete_snapshot=lambda sid, cfg: {"success": True, "id": sid, "config": cfg}
            ),
            game_watcher=GameWatcher(gm, paths=self.paths),
        )
        ipc = FakeIpcServer()
        register_extended_routes(daemon, ipc)

        for route in (
            "memory.status",
            "wellbeing.summary",
            "snapshot.delete",
            "files.inspect",
            "gamemode.auto",
            "audio.cards",
            "caldav.status",
            "tasks.tab",
            "rice.export",
            "rice.import",
        ):
            self.assertIn(route, ipc.handlers)

        self.assertEqual(ipc.handlers["memory.status"]({}), {"used_mb": 100})
        self.assertEqual(ipc.handlers["wellbeing.summary"]({}), {"total_minutes": 12, "apps": []})
        self.assertEqual(
            ipc.handlers["snapshot.delete"]({"id": "7", "config": "root"}), {"success": True, "id": 7, "config": "root"}
        )
        with self.assertRaises(ConfigError):
            ipc.handlers["snapshot.delete"]({"id": "not-an-int"})

        with patch("poly_shell.services.game_mode.SafeRunner.is_available", return_value=False):
            gm_status = ipc.handlers["gamemode.auto"]({})
            self.assertIn("enabled", gm_status)
            self.assertFalse(gm_status["game_mode_active"])

        # Real PrivacyService DTO contract check
        privacy_report = PrivacyService().audit().to_dict()
        self.assertIn("apps", privacy_report)
        if privacy_report["apps"]:
            self.assertIn("app_name", privacy_report["apps"][0])
            self.assertIn("has_network", privacy_report["apps"][0])

        # Real task_manager schema contract checks through tasks.tab
        perf = ipc.handlers["tasks.tab"]({"tab": "performance"})
        for key in ("cpu_percent", "cpu_model", "memory_used_mb", "memory_total_mb", "memory_percent"):
            self.assertIn(key, perf)
        procs = ipc.handlers["tasks.tab"]({"tab": "processes"})
        if procs:
            self.assertIn("memory_mb", procs[0])
            self.assertIn("threads", procs[0])

        # Trust-boundary containment on files.inspect, rice.export, rice.import & widget.updated broadcast
        sample_file = self.paths.state / "sample.txt"
        self.paths.state.mkdir(parents=True, exist_ok=True)
        sample_file.write_text("hello", encoding="utf-8")
        rice_out = self.paths.state / "demo.alpora-rice"
        with patch("poly_shell.core.daemon_routes.Paths.current", return_value=self.paths):
            inspected = ipc.handlers["files.inspect"]({"path": str(sample_file)})
            self.assertTrue(inspected["exists"])
            for forbidden in ("/", "/etc/passwd", str(self.paths.state / "../etc/passwd"), None):
                with self.assertRaises(ConfigError):
                    ipc.handlers["files.inspect"]({"path": forbidden})

            exported = ipc.handlers["rice.export"]({"output": str(rice_out), "name": "Demo"})
            self.assertTrue(exported["success"])
            imported = ipc.handlers["rice.import"]({"file": str(rice_out), "apply": False})
            self.assertEqual(imported["status"], "preview")
            with self.assertRaises(ConfigError):
                ipc.handlers["rice.export"]({"output": "/etc/evil.alpora-rice"})
            with self.assertRaises(ConfigError):
                ipc.handlers["rice.import"]({"file": "/etc/passwd"})
            with self.assertRaises(ConfigError):
                ipc.handlers["rice.import"]({"file": None})
            with self.assertRaises(ConfigError):
                ipc.handlers["widget.install"]({"path": "/etc/passwd"})

            created_w = ipc.handlers["widget.create"]({"id": "ipc-test-w", "name": "IPC Test"})
            self.assertTrue(created_w["success"])
            self.assertTrue(any(e.event == "widget.updated" for e in ipc.events))

    def test_workspace_focus_filtered_from_wellbeing_and_qml_hal_contract(self):
        from unittest.mock import MagicMock

        from poly_shell.core.daemon import PolyShellDaemon

        self.assertEqual(_extract_app_class("workspace_focus", "2"), "")
        self.assertEqual(_extract_app_class("niri_window_focus", "kitty"), "kitty")
        self.assertEqual(_extract_app_class("niri_window_focus", ""), "")

        daemon = PolyShellDaemon(socket_path=self.root / "daemon.sock")
        try:
            daemon.wellbeing_tracker = MagicMock()
            daemon.ipc_server = FakeIpcServer()

            daemon._handle_compositor_event("workspace_focus", "2")
            daemon.wellbeing_tracker.record_switch.assert_not_called()
            self.assertEqual(daemon.ipc_server.events[-1].event, "workspace_focus")

            daemon._handle_compositor_event("niri_window_focus", "org.mozilla.firefox")
            daemon.wellbeing_tracker.record_switch.assert_called_once_with("org.mozilla.firefox")
        finally:
            daemon.clipboard_service.stop()

        root_dir = Path(__file__).resolve().parents[1]
        window_tracker = (root_dir / "shell" / "core" / "WindowTracker.qml").read_text(encoding="utf-8")
        self.assertIn("IpcClient", window_tracker)
        self.assertIn("compositor.workspaces", window_tracker)
        self.assertIn("compositor.clients", window_tracker)
        self.assertIn("compositor.monitors", window_tracker)
        self.assertIn("onEventReceived", window_tracker)

        top_bar = (root_dir / "shell" / "panels" / "TopBar.qml").read_text(encoding="utf-8")
        self.assertIn("WindowTracker.activeWorkspaceForScreen", top_bar)
        self.assertIn("WindowTracker.isWorkspaceOccupied", top_bar)
        self.assertIn("WindowTracker.isHyprland && bar.activePanel === appLauncher", top_bar)

        overview = (root_dir / "shell" / "core" / "OverviewState.qml").read_text(encoding="utf-8")
        self.assertIn("WindowTracker.compositorWorkspaces", overview)
        self.assertIn("IpcClient", overview)
        self.assertIn("compositor.clients", overview)

        running_apps = (root_dir / "shell" / "widgets" / "DesktopRunningApps.qml").read_text(encoding="utf-8")
        self.assertIn("WindowTracker.close", running_apps)
        self.assertIn("onSocketConnectedChanged", running_apps)

        self.assertIn("workspace: {id: wsId, name: wsName}", window_tracker)
        self.assertIn("focusedClientTitle", window_tracker)
        dock_qml = (root_dir / "shell" / "panels" / "Dock.qml").read_text(encoding="utf-8")
        self.assertIn("modelData.workspace ? modelData.workspace.name", dock_qml)
        display_state = (root_dir / "shell" / "core" / "DisplayProjectState.qml").read_text(encoding="utf-8")
        self.assertIn('WindowTracker.compositor === "sway"', display_state)
        self.assertIn('WindowTracker.compositor === "niri"', display_state)
        desktop_widgets = (root_dir / "shell" / "widgets" / "DesktopWidgets.qml").read_text(encoding="utf-8")
        self.assertIn("compositor.clients", desktop_widgets)


if __name__ == "__main__":
    unittest.main()
