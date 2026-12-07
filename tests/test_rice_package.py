"""Tests for 1-click .alpora-rice packaging and CLI."""
import argparse
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poly_shell.commands.rice_cmd import handle_rice
from poly_shell.core.rice_package import export_rice, import_rice, inspect_rice
from poly_shell.core.state import Paths


class TestRicePackage(unittest.TestCase):
    """Test rice bundle export, inspection, and application."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.paths = Paths(
            self.root / "config",
            self.root / "state",
            self.root / "runtime",
        )
        self.paths.config.mkdir(parents=True, exist_ok=True)
        self.paths.state.mkdir(parents=True, exist_ok=True)
        self.paths.runtime.mkdir(parents=True, exist_ok=True)

        # Seed theme and canonical wallpaper.json
        (self.paths.config / "theme.json").write_text(json.dumps({"theme": "nord"}), encoding="utf-8")
        fake_wp = self.root / "sample-wallpaper.png"
        fake_wp.write_bytes(b"FAKE_PNG_BYTES")
        (self.paths.config / "wallpaper.json").write_text(json.dumps({"image": str(fake_wp)}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_export_and_inspect_rice(self):
        out_file = self.root / "nord-rice.alpora-rice"
        exported = export_rice(
            self.paths,
            out_file,
            name="Nord Frost",
            author="TestAuthor",
            description="Clean arctic theme",
        )
        self.assertTrue(exported.exists())
        self.assertTrue(exported.is_file())

        manifest = inspect_rice(exported)
        self.assertEqual(manifest["name"], "Nord Frost")
        self.assertEqual(manifest["author"], "TestAuthor")
        self.assertEqual(manifest["theme"], "nord")
        self.assertTrue(manifest["has_wallpaper"])
        self.assertIn("theme.json", manifest["files"])
        self.assertGreater(manifest["archive_size_bytes"], 0)

    def test_import_rice_preview_and_apply(self):
        out_file = self.root / "test-rice.alpora-rice"
        export_rice(self.paths, out_file, name="Preview Rice")

        # Create new target environment
        target_tmp = tempfile.TemporaryDirectory()
        try:
            target_root = Path(target_tmp.name)
            target_paths = Paths(
                target_root / "config",
                target_root / "state",
                target_root / "runtime",
            )

            # Preview
            preview_res = import_rice(target_paths, out_file, apply=False)
            self.assertEqual(preview_res["status"], "preview")
            self.assertFalse((target_paths.config / "theme.json").exists())

            # Apply
            apply_res = import_rice(target_paths, out_file, apply=True)
            self.assertEqual(apply_res["status"], "applied")
            self.assertTrue((target_paths.config / "theme.json").exists())
            self.assertTrue((target_paths.config / "appearance.json").exists())
            wp_cfg = target_paths.config / "wallpaper.json"
            self.assertTrue(wp_cfg.exists())
            wp_data = json.loads(wp_cfg.read_text(encoding="utf-8"))
            self.assertIn("image", wp_data)
            self.assertTrue(Path(wp_data["image"]).is_file())
        finally:
            target_tmp.cleanup()

    def test_export_rice_legacy_state_wallpaper_fallback(self):
        (self.paths.config / "wallpaper.json").unlink()
        legacy_wp = self.root / "legacy.png"
        legacy_wp.write_bytes(b"LEGACY_PNG")
        (self.paths.state / "wallpaper.json").write_text(json.dumps({"path": str(legacy_wp)}), encoding="utf-8")
        out_file = self.root / "legacy-rice.alpora-rice"
        export_rice(self.paths, out_file, name="Legacy")
        manifest = inspect_rice(out_file)
        self.assertTrue(manifest["has_wallpaper"])
        self.assertEqual(manifest["wallpaper_file"], "wallpaper.png")

    def test_handle_rice_cli(self):
        out_file = self.root / "cli-rice.alpora-rice"

        # Test CLI export
        args_export = argparse.Namespace(
            action="export",
            output=str(out_file),
            name="CLI Rice",
            author="CLI Tester",
            desc="CLI Description",
        )
        code = handle_rice(self.paths, args_export)
        self.assertEqual(code, 0)
        self.assertTrue(out_file.exists())

        # Test CLI inspect
        with patch("sys.stdout", new=io.StringIO()) as fake_out:
            args_inspect = argparse.Namespace(
                action="inspect",
                file=str(out_file),
                json=True,
            )
            code = handle_rice(self.paths, args_inspect)
            self.assertEqual(code, 0)
            data = json.loads(fake_out.getvalue())
            self.assertEqual(data["name"], "CLI Rice")

        # Test CLI import preview
        with patch("sys.stdout", new=io.StringIO()) as fake_out:
            args_import = argparse.Namespace(
                action="import",
                file=str(out_file),
                preview=True,
            )
            code = handle_rice(self.paths, args_import)
            self.assertEqual(code, 0)
            self.assertIn("Rice Package Preview", fake_out.getvalue())

    def test_import_rice_rejects_wallpaper_path_traversal(self):
        import tarfile

        from poly_shell.core.state import ConfigError

        evil_rice = self.root / "evil.alpora-rice"
        manifest = json.dumps({"name": "Evil", "wallpaper_file": "../../evil.png"}).encode("utf-8")
        with tarfile.open(evil_rice, "w:gz") as tar:
            info = tarfile.TarInfo("rice.json")
            info.size = len(manifest)
            tar.addfile(info, io.BytesIO(manifest))

        with self.assertRaises(ConfigError):
            import_rice(self.paths, evil_rice, apply=True)

    def test_import_rice_rejects_symlinks_oversized_entries_and_bad_theme_schema(self):
        import tarfile

        from poly_shell.core.state import ConfigError

        # 1. Symlink member in archive must be rejected
        sym_rice = self.root / "sym.alpora-rice"
        manifest = json.dumps({"name": "Sym"}).encode("utf-8")
        with tarfile.open(sym_rice, "w:gz") as tar:
            info = tarfile.TarInfo("rice.json")
            info.size = len(manifest)
            tar.addfile(info, io.BytesIO(manifest))
            link = tarfile.TarInfo("theme.json")
            link.type = tarfile.SYMTYPE
            link.linkname = "/etc/passwd"
            tar.addfile(link)
        with self.assertRaises(ConfigError):
            import_rice(self.paths, sym_rice, apply=True)

        # 2. Invalid theme.json schema must be rejected before writing
        bad_theme_rice = self.root / "bad-theme.alpora-rice"
        bad_theme = json.dumps({"theme": "../bad", "palette": {"accent": "not-hex"}}).encode("utf-8")
        with tarfile.open(bad_theme_rice, "w:gz") as tar:
            for name, payload in (("rice.json", manifest), ("theme.json", bad_theme)):
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
        with self.assertRaises(ConfigError):
            import_rice(self.paths, bad_theme_rice, apply=True)

        # 3. Oversized theme.json member (> MAX_THEME_BYTES) must be rejected
        big_rice = self.root / "big.alpora-rice"
        big_theme = b'{"theme":"nord","pad":"' + (b"a" * (1024 * 1024 + 64)) + b'"}'
        with tarfile.open(big_rice, "w:gz") as tar:
            for name, payload in (("rice.json", manifest), ("theme.json", big_theme)):
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
        with self.assertRaises(ConfigError):
            import_rice(self.paths, big_rice, apply=True)

        # 4. Nested control chars in theme.json must be rejected
        nested_bad_rice = self.root / "nested-bad.alpora-rice"
        nested_theme = json.dumps({"theme": "nord", "fonts": {"interface": "Noto\nEvil=1"}}).encode("utf-8")
        with tarfile.open(nested_bad_rice, "w:gz") as tar:
            for name, payload in (("rice.json", manifest), ("theme.json", nested_theme)):
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
        with self.assertRaises(ConfigError):
            import_rice(self.paths, nested_bad_rice, apply=True)

    def test_export_rice_suffix_symlink_and_custom_palette_preserved(self):
        import tarfile

        from poly_shell.core.state import ConfigError

        # 1. Symlink check must run AFTER appending .alpora-rice suffix
        target = self.root / "do_not_overwrite.txt"
        target.write_text("KEEP", encoding="utf-8")
        sym_out = self.root / "my.v1.alpora-rice"
        sym_out.symlink_to(target)
        with self.assertRaises(ConfigError):
            export_rice(self.paths, self.root / "my.v1")
        self.assertEqual(target.read_text(encoding="utf-8"), "KEEP")

        # 2. Importing known theme with custom palette preserves custom palette in appearance.json
        custom_palette = {
            "background": "#101010",
            "surface": "#1c1c1c",
            "text": "#f0f0f0",
            "muted": "#aaaaaa",
            "accent": "#ff5500",
            "secondary": "#00aa88",
            "cool": "#3366ff",
            "border": "#444444",
        }
        custom_rice = self.root / "custom-alpine.alpora-rice"
        manifest = json.dumps({"name": "Custom Alpine"}).encode("utf-8")
        theme_payload = json.dumps({"theme": "alpine", "colorsFromWallpaper": False, "palette": custom_palette}).encode("utf-8")
        with tarfile.open(custom_rice, "w:gz") as tar:
            for name, payload in (("rice.json", manifest), ("theme.json", theme_payload)):
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))

        target_root = self.root / "target_custom"
        target_paths = Paths(target_root / "config", target_root / "state", target_root / "runtime")
        import_rice(target_paths, custom_rice, apply=True)
        saved_app = json.loads((target_paths.config / "appearance.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_app["palette"]["accent"], "#ff5500")


if __name__ == "__main__":
    unittest.main()
