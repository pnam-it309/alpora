"""Unit tests for ALPORA Storage Guard and Anti-Bloat Service."""
import argparse
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poly_shell.commands.storage_cmd import _safe_print, handle_storage
from poly_shell.services.storage_service import StorageService, _format_bytes


class StorageServiceTests(unittest.TestCase):
    """Test suite for StorageService partition queries and clean mechanics."""

    def setUp(self):
        self.service = StorageService()

    def test_health_check(self):
        """Storage health check should query successfully."""
        self.assertTrue(self.service.health_check())

    def test_format_bytes(self):
        """Format bytes should produce clean units."""
        self.assertEqual(_format_bytes(500), "500 B")
        self.assertEqual(_format_bytes(1024), "1.0 KB")
        self.assertEqual(_format_bytes(1024 * 1024 * 50), "50.0 MB")
        self.assertEqual(_format_bytes(1024 * 1024 * 1024 * 2), "2.0 GB")

    def test_get_overview_contains_partitions(self):
        """Overview must contain at least root partition."""
        overview = self.service.get_overview()
        self.assertTrue(len(overview.partitions) >= 1)
        root_part = overview.partitions[0]
        self.assertGreater(root_part.total_bytes, 0)
        self.assertGreater(root_part.free_bytes, 0)

    def test_clean_caches(self):
        """Clean method should succeed and return cleaned targets."""
        res = self.service.clean(targets=["thumbnails", "pip"])
        self.assertTrue(res.success)
        self.assertIsInstance(res.cleaned_targets, list)

    def test_move_directory_library(self):
        """Moving directory library should move content and create functional symlink."""
        with tempfile.TemporaryDirectory() as src_parent:
            with tempfile.TemporaryDirectory() as dst_parent:
                source_dir = Path(src_parent) / "GameLibrary"
                source_dir.mkdir()
                test_file = source_dir / "asset.pak"
                test_file.write_text("dummy game data", encoding="utf-8")

                res = self.service.move_directory_library(str(source_dir), dst_parent)
                self.assertTrue(res.get("success"))
                is_link = source_dir.is_symlink() or (hasattr(source_dir, "is_junction") and source_dir.is_junction())
                self.assertTrue(is_link)

                # The file must still be accessible through the original path via symlink
                self.assertTrue(test_file.exists())
                self.assertEqual(test_file.read_text(encoding="utf-8"), "dummy game data")

    def test_move_directory_library_rejects_unsafe_paths(self):
        """Moving $HOME, /, system paths, symlinks, files, or into self/descendant must fail."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dst_parent = root / "dest"
            dst_parent.mkdir()
            src_dir = root / "lib"
            src_dir.mkdir()
            sub_dir = src_dir / "child"
            sub_dir.mkdir()

            # Empty / null-byte paths
            self.assertFalse(self.service.move_directory_library("", str(dst_parent))["success"])
            self.assertFalse(self.service.move_directory_library(str(src_dir), "")["success"])
            self.assertFalse(self.service.move_directory_library(str(src_dir) + "\x00", str(dst_parent))["success"])

            # Protected $HOME, /, system paths, and world-writable temp directories as source
            for protected in (str(Path.home()), "/", "/etc", "/etc/ssl", "/usr", "/bin", "/var", "/boot", "/dev", "/proc", "/sys", "/run", "/tmp", "/var/tmp"):
                if not Path(protected).exists() and protected in ("/tmp", "/var/tmp"):
                    continue
                res = self.service.move_directory_library(protected, str(dst_parent))
                self.assertFalse(res["success"], f"Expected rejection for {protected}")

            # Protected system paths as destination parent
            for protected_dst in ("/", "/etc", "/usr", "/bin", "/proc", "/sys"):
                if Path(protected_dst).exists():
                    res = self.service.move_directory_library(str(src_dir), protected_dst)
                    self.assertFalse(res["success"], f"Expected destination rejection for {protected_dst}")

            # Moving into self or descendant
            self.assertFalse(self.service.move_directory_library(str(src_dir), str(src_dir))["success"])
            self.assertFalse(self.service.move_directory_library(str(src_dir), str(sub_dir))["success"])

            # Moving a symlink must be rejected
            sym = root / "sym_lib"
            sym.symlink_to(src_dir)
            self.assertFalse(self.service.move_directory_library(str(sym), str(dst_parent))["success"])

            # Moving a regular file must be rejected
            reg = root / "file.txt"
            reg.write_text("x", encoding="utf-8")
            self.assertFalse(self.service.move_directory_library(str(reg), str(dst_parent))["success"])


class StorageCommandTests(unittest.TestCase):
    """Test suite for poly-shell storage CLI subcommands."""

    def test_safe_print_does_not_crash(self):
        """_safe_print must handle unicode cleanly."""
        _safe_print("ALPORA Storage: [OK] Clean")

    @patch("sys.stdout")
    def test_handle_storage_status(self, _mock_stdout):
        """`poly-shell storage status` should execute successfully."""
        args = argparse.Namespace(storage_action="status")
        code = handle_storage(args)
        self.assertEqual(code, 0)

    @patch("sys.stdout")
    @patch.object(StorageService, "clean")
    def test_handle_storage_clean(self, mock_clean, _mock_stdout):
        """`poly-shell storage clean` should execute and reclaim space."""
        from poly_shell.contracts.hardware import StorageCleanResultDTO
        mock_clean.return_value = StorageCleanResultDTO(
            freed_bytes=1048576,
            freed_human="1.0 MB",
            cleaned_targets=["Thumbnails Cache (1.0 MB)"],
            success=True,
        )
        args = argparse.Namespace(storage_action="clean")
        code = handle_storage(args)
        self.assertEqual(code, 0)
        mock_clean.assert_called_once()


if __name__ == "__main__":
    unittest.main()
