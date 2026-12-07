import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from poly_shell.contracts.base import ShellEventEnvelope
from poly_shell.core.daemon import PolyShellDaemon
from poly_shell.core.ipc_server import IPCServer


class TestIPCDaemon(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.sock_path = Path(self.temp_dir.name) / "test_ipc.sock"

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_connected_client(self, server: IPCServer) -> socket.socket:
        client = socket.socket(
            socket.AF_UNIX if hasattr(socket, "AF_UNIX") and server.socket_path else socket.AF_INET,
            socket.SOCK_STREAM,
        )
        client.settimeout(2.0)
        if hasattr(socket, "AF_UNIX") and server.socket_path:
            client.connect(str(server.socket_path))
        else:
            host, port = server.endpoint_address.split(":")
            client.connect((host, int(port)))
        return client

    def _wait_for_client_count(self, server: IPCServer, expected: int, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while server.client_count != expected and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(server.client_count, expected)

    def test_ipc_server_ping_and_handlers(self):
        server = IPCServer(socket_path=self.sock_path)
        server.register_handler("test.echo", lambda params: {"echo": params.get("val")})
        server.start()
        self.assertTrue(server.is_running)

        try:
            client = self._create_connected_client(server)
            client_file = client.makefile("r")
            self._wait_for_client_count(server, 1)

            # Test 1: ping
            ping_req = json.dumps({"id": "p-1", "action": "ping"}) + "\n"
            client.sendall(ping_req.encode("utf-8"))
            resp_line = client_file.readline()
            resp = json.loads(resp_line)
            self.assertTrue(resp.get("success"))
            self.assertEqual(resp.get("id"), "p-1")
            self.assertTrue(resp.get("data", {}).get("pong"))

            # Test 2: custom handler
            echo_req = json.dumps({"id": "e-2", "action": "test.echo", "params": {"val": 42}}) + "\n"
            client.sendall(echo_req.encode("utf-8"))
            resp_line = client_file.readline()
            resp = json.loads(resp_line)
            self.assertTrue(resp.get("success"))
            self.assertEqual(resp.get("data", {}).get("echo"), 42)

            # Test 3: unknown action
            bad_req = json.dumps({"id": "b-3", "action": "nonexistent"}) + "\n"
            client.sendall(bad_req.encode("utf-8"))
            resp_line = client_file.readline()
            resp = json.loads(resp_line)
            self.assertFalse(resp.get("success"))
            self.assertIn("Unknown action", resp.get("error", ""))

            client_file.close()
            client.close()
        finally:
            server.stop()
            self.assertFalse(server.is_running)

    def test_ipc_server_broadcast(self):
        server = IPCServer(socket_path=self.sock_path)
        server.start()

        try:
            client = self._create_connected_client(server)
            client_file = client.makefile("r")
            self._wait_for_client_count(server, 1)

            envelope = ShellEventEnvelope(
                domain="audio",
                event="volume_changed",
                data={"level": 75},
            )
            count = server.broadcast(envelope)
            self.assertEqual(count, 1)

            line = client_file.readline()
            event = json.loads(line)
            self.assertEqual(event.get("domain"), "audio")
            self.assertEqual(event.get("event"), "volume_changed")
            self.assertEqual(event.get("data", {}).get("level"), 75)

            client_file.close()
            client.close()
        finally:
            server.stop()

    def test_ipc_server_rejects_clients_over_limit(self):
        server = IPCServer(socket_path=self.sock_path)
        server.MAX_CLIENTS = 1
        server.start()

        try:
            first = self._create_connected_client(server)
            deadline = time.monotonic() + 2
            while server.client_count != 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(server.client_count, 1)

            second = self._create_connected_client(server)
            second.settimeout(2)
            self.assertEqual(second.recv(1), b"")
            self.assertEqual(server.client_count, 1)
            first.close()
            second.close()
        finally:
            server.stop()

    def test_ipc_server_rejects_oversized_request(self):
        server = IPCServer(socket_path=self.sock_path)
        server.MAX_REQUEST_BYTES = 8
        server.start()

        try:
            client = self._create_connected_client(server)
            client.settimeout(2)
            client.sendall(b'{"action":"ping"}\n')
            self.assertEqual(client.recv(1), b"")
            client.close()
        finally:
            server.stop()

    def test_daemon_initialization_and_routes(self):
        daemon = PolyShellDaemon(socket_path=self.sock_path)
        self.assertFalse(daemon._running)

        daemon.start()
        self.assertTrue(daemon._running)
        self.assertTrue(daemon.ipc_server.is_running)

        try:
            client = self._create_connected_client(daemon.ipc_server)
            client_file = client.makefile("r")
            self._wait_for_client_count(daemon.ipc_server, 1)
            # Query system.health via IPC
            req = json.dumps({"id": "h-1", "action": "system.health"}) + "\n"
            client.sendall(req.encode("utf-8"))
            resp_line = client_file.readline()
            resp = json.loads(resp_line)
            self.assertTrue(resp.get("success"))
            self.assertIn("audio", resp.get("data", {}))
            self.assertIn("network", resp.get("data", {}))
            self.assertIn("power", resp.get("data", {}))

            # Query apps.snapshot via IPC (zero-spawn)
            req = json.dumps({"id": "a-1", "action": "apps.snapshot", "params": {"windows": []}}) + "\n"
            client.sendall(req.encode("utf-8"))
            resp_line = client_file.readline()
            resp = json.loads(resp_line)
            self.assertTrue(resp.get("success"))
            self.assertIn("processes", resp.get("data", {}))

            client_file.close()
            client.close()
        finally:
            daemon.stop()
            self.assertFalse(daemon._running)

    def test_fast_c_ipc_client(self):
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("C compiler not available")

        source = Path(__file__).resolve().parents[1] / "poly_shell" / "core" / "fast_ipc_client.c"
        with tempfile.TemporaryDirectory() as build_dir:
            binary = Path(build_dir) / "poly-ipc-fast"
            subprocess.run(
                [compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(binary), str(source)],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )

            server = IPCServer(socket_path=self.sock_path)
            server.register_handler("fast.test", lambda params: {"pong": True, "num": params.get("num")})
            server.start()

            try:
                env = dict(os.environ, POLY_SHELL_SOCK=str(self.sock_path))
                res = subprocess.run(
                    [str(binary), "fast.test", '{"num": 777}'],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                    env=env,
                )
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout.strip())
                self.assertTrue(data.get("success"))
                self.assertEqual(data.get("data", {}).get("num"), 777)

                # Reject CR/LF in raw JSON and params (NDJSON frame injection)
                for bad_args in (
                    ['{"action":"ping"}\n{"action":"evil"}'],
                    ["fast.test", '{"num":1}\n{"action":"evil"}'],
                    ["fast.test", '{"num":1}\r{"action":"evil"}'],
                ):
                    bad_res = subprocess.run(
                        [str(binary), *bad_args],
                        capture_output=True,
                        text=True,
                        timeout=3,
                        check=False,
                        env=env,
                    )
                    self.assertNotEqual(bad_res.returncode, 0)

                # Reject overlong action name instead of silent truncation
                long_action = "a" * 1200
                trunc_res = subprocess.run(
                    [str(binary), long_action],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                    env=env,
                )
                self.assertNotEqual(trunc_res.returncode, 0)

                # Explicit XDG_RUNTIME_DIR must be honored when POLY_SHELL_SOCK is unset
                with tempfile.TemporaryDirectory() as xdg_rt:
                    xdg_env = {k: v for k, v in os.environ.items() if k != "POLY_SHELL_SOCK"}
                    xdg_env["XDG_RUNTIME_DIR"] = xdg_rt
                    xdg_res = subprocess.run(
                        [str(binary), "ping"],
                        capture_output=True,
                        text=True,
                        timeout=3,
                        check=False,
                        env=xdg_env,
                    )
                    self.assertNotEqual(xdg_res.returncode, 0)
                    self.assertIn(f"{xdg_rt}/poly-shell/ipc.sock", xdg_res.stderr)
            finally:
                server.stop()

    def test_fast_c_ipc_client_ignores_interleaved_broadcasts(self):
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("C compiler not available")

        source = Path(__file__).resolve().parents[1] / "poly_shell" / "core" / "fast_ipc_client.c"
        with tempfile.TemporaryDirectory() as build_dir:
            binary = Path(build_dir) / "poly-ipc-fast"
            subprocess.run(
                [compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(binary), str(source)],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )

            # Fake socket server that pushes a broadcast event and another-id frame before the "cli" response
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(self.sock_path))
            srv.listen(1)
            srv.settimeout(3.0)

            import threading

            def _serve_once():
                conn, _ = srv.accept()
                try:
                    _ = conn.recv(4096)
                    conn.sendall(
                        b'{"domain":"compositor","event":"workspace","data":{"id":"cli","success":true}}\n'
                        b'{"id": "other", "success": true, "data": {"wrong": true}}\n'
                        b'{"id": "cli", "success": false, "error": "boom", "data": {"success": true}}\n'
                    )
                finally:
                    conn.close()

            worker = threading.Thread(target=_serve_once, daemon=True)
            worker.start()
            try:
                env = dict(os.environ, POLY_SHELL_SOCK=str(self.sock_path))
                res = subprocess.run(
                    [str(binary), "fast.test", "{}"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                    env=env,
                )
                self.assertEqual(res.returncode, 1)
                parsed = json.loads(res.stdout.strip())
                self.assertEqual(parsed.get("id"), "cli")
                self.assertFalse(parsed.get("success"))
                self.assertEqual(parsed.get("error"), "boom")
            finally:
                worker.join(timeout=2.0)
                srv.close()

    def test_daemon_service_handlers_no_attribute_error(self):
        daemon = PolyShellDaemon(socket_path=self.sock_path)
        try:
            with (
                patch.object(daemon.network_service, "set_wifi", return_value=True) as mock_wifi,
                patch.object(daemon.power_service, "set_caffeine", return_value=True) as mock_caffeine,
            ):
                self.assertTrue(daemon.ipc_server._handlers["network.set_wifi"]({"enabled": False}))
                mock_wifi.assert_called_once_with(False)

                self.assertTrue(daemon.ipc_server._handlers["power.toggle_caffeine"]({}))
                self.assertTrue(mock_caffeine.called)

                items = daemon.ipc_server._handlers["clipboard.items"]({})
                self.assertIsInstance(items, list)
        finally:
            daemon.clipboard_service.stop()


if __name__ == "__main__":
    unittest.main()

