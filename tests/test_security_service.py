"""Unit tests for ALPORA Security and System Hardening Service."""
import argparse
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from poly_shell.commands.security_cmd import _safe_print, handle_security
from poly_shell.core.state import Paths
from poly_shell.services.security_service import SecurityService, resolve_ipc_socket_path


class SecurityServiceTests(unittest.TestCase):
    """Test suite for SecurityService audit and hardening recommendations."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.sock_path = Path(self.temp_dir.name) / "ipc.sock"
        self.service = SecurityService(socket_path=self.sock_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_health_check_passes(self):
        """Health check should return True under normal conditions."""
        self.assertTrue(self.service.health_check())

    def test_sysctl_strings_contain_critical_keys(self):
        """Security and performance sysctl configurations must contain vital kernel keys."""
        sec = self.service.get_security_sysctl()
        self.assertIn("kernel.dmesg_restrict = 1", sec)
        self.assertIn("kernel.kptr_restrict = 2", sec)
        self.assertIn("kernel.unprivileged_bpf_disabled = 1", sec)
        self.assertIn("net.ipv4.tcp_syncookies = 1", sec)

        perf = self.service.get_performance_sysctl()
        self.assertIn("vm.swappiness = 10", perf)
        self.assertIn("vm.max_map_count = 1048576", perf)

    def test_hardening_commands_are_valid(self):
        """Hardening commands must include firewall, apparmor, and sysctl commands."""
        cmds = self.service.get_hardening_commands()
        self.assertIsInstance(cmds, list)
        self.assertTrue(any("ufw" in cmd for cmd in cmds))
        self.assertTrue(any("apparmor" in cmd for cmd in cmds))
        self.assertTrue(any("sysctl" in cmd for cmd in cmds))

    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"})
    def test_audit_detects_wayland(self):
        """Audit must recognize an active Wayland session."""
        audit = self.service.audit()
        self.assertTrue(audit.wayland_session)
        self.assertGreaterEqual(audit.score, 20)

    @patch("poly_shell.services.security_service.shutil.which")
    @patch("poly_shell.adapters.base.SafeRunner.run")
    def test_audit_with_active_ufw_and_apparmor(self, mock_run, mock_which):
        """Audit score increases when UFW and AppArmor are active."""
        mock_which.return_value = "/usr/bin/ufw"
        mock_run.return_value = MagicMock(returncode=0, stdout="Status: active\n")

        with patch.object(self.service, "is_apparmor_active", return_value=True):
            with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}):
                audit = self.service.audit()
                self.assertTrue(audit.ufw_active)
                self.assertTrue(audit.apparmor_active)
                self.assertGreaterEqual(audit.score, 50)

    def test_missing_or_none_socket_is_not_secure(self):
        """Missing socket or socket_path=None must never award secure socket status."""
        self.assertFalse(SecurityService(socket_path=None).is_socket_secure())
        self.assertFalse(self.service.is_socket_secure())

        # Regular file is not a socket
        self.sock_path.write_text("not a socket", encoding="utf-8")
        self.sock_path.chmod(0o600)
        self.assertFalse(self.service.is_socket_secure())

    @unittest.skipIf(not hasattr(socket, "AF_UNIX"), "AF_UNIX required")
    def test_real_socket_permissions_symlink_and_ownership(self):
        """Real Unix socket is secure only when 0o600, parent 0o700, non-symlink, and owned by uid."""
        sock_dir = Path(self.temp_dir.name) / "sockdir"
        sock_dir.mkdir(mode=0o700)
        os.chmod(sock_dir, 0o700)
        real_sock = sock_dir / "ipc.sock"

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(str(real_sock))
            os.chmod(real_sock, 0o600)
            svc = SecurityService(socket_path=real_sock)
            self.assertTrue(svc.is_socket_secure())

            # Too permissive socket mode (0o644)
            os.chmod(real_sock, 0o644)
            self.assertFalse(svc.is_socket_secure())
            os.chmod(real_sock, 0o600)

            # Too permissive parent mode (0o755)
            os.chmod(sock_dir, 0o755)
            self.assertFalse(svc.is_socket_secure())
            os.chmod(sock_dir, 0o700)

            # Symlink to socket must fail
            sym_sock = sock_dir / "link.sock"
            sym_sock.symlink_to(real_sock)
            self.assertFalse(SecurityService(socket_path=sym_sock).is_socket_secure())

            # Ownership mismatch must fail
            with patch("os.getuid", return_value=os.getuid() + 1):
                self.assertFalse(svc.is_socket_secure())
        finally:
            srv.close()

    def test_resolve_ipc_socket_path_uses_env_or_runtime(self):
        """resolve_ipc_socket_path prefers POLY_SHELL_SOCK and falls back to runtime/ipc.sock."""
        with patch.dict(os.environ, {"POLY_SHELL_SOCK": "/tmp/custom.sock"}):
            self.assertEqual(resolve_ipc_socket_path(), Path("/tmp/custom.sock"))

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("POLY_SHELL_SOCK", None)
            custom_paths = Paths(Path("/tmp/c"), Path("/tmp/s"), Path("/tmp/rt"))
            self.assertEqual(resolve_ipc_socket_path(custom_paths), Path("/tmp/rt/ipc.sock"))


class SecurityCommandTests(unittest.TestCase):
    """Test suite for poly-shell security CLI command handler."""

    def test_safe_print_does_not_crash(self):
        """_safe_print should safely handle UTF-8 strings."""
        _safe_print("ALPORA Security: [OK] Hardened")

    @patch("sys.stdout")
    def test_handle_security_status_passes_resolved_socket(self, _mock_stdout):
        """`poly-shell security status` must pass resolved runtime socket path to SecurityService."""
        args = argparse.Namespace(security_action="status")
        with patch.dict(os.environ, {"POLY_SHELL_SOCK": "/tmp/nonexistent-test-ipc.sock"}):
            with patch("poly_shell.commands.security_cmd.SecurityService", wraps=SecurityService) as mock_cls:
                code = handle_security(args)
                self.assertEqual(code, 0)
                mock_cls.assert_called_once_with(socket_path=Path("/tmp/nonexistent-test-ipc.sock"))

    @patch("sys.stdout")
    def test_handle_security_harden(self, _mock_stdout):
        """`poly-shell security harden` should print hardening commands and exit 0."""
        args = argparse.Namespace(security_action="harden")
        code = handle_security(args)
        self.assertEqual(code, 0)

    @patch("sys.stdout")
    def test_handle_security_sysctl(self, _mock_stdout):
        """`poly-shell security sysctl` should output sysctl blocks and exit 0."""
        args = argparse.Namespace(security_action="sysctl")
        code = handle_security(args)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()

