import argparse
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poly_shell.wine_apps import (
    KNOWN_PRESETS,
    create_desktop_entry,
    download_file,
    find_installed_exe,
    generate_vietnamese_font_reg,
    get_wine_prefix,
)

from poly_shell.commands.exe_cmd import handle_exe
from poly_shell.core.state import ConfigError


class TestWineApps(unittest.TestCase):
    def test_known_presets_structure(self):
        self.assertIn("zalo", KNOWN_PRESETS)
        self.assertIn("ultraviewer", KNOWN_PRESETS)
        self.assertIn("notepadpp", KNOWN_PRESETS)

        zalo = KNOWN_PRESETS["zalo"]
        self.assertEqual(zalo["name"], "Zalo")
        self.assertTrue(zalo["url"].startswith("http"))
        self.assertIn("InstantMessaging", zalo["categories"])

    def test_get_wine_prefix_sanitization(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"XDG_DATA_HOME": tmpdir}):
                prefix = get_wine_prefix("Zalo App 2026!")
                self.assertTrue(prefix.exists())
                self.assertIn("zaloapp2026", str(prefix).lower())

    def test_generate_vietnamese_font_reg(self):
        reg = generate_vietnamese_font_reg()
        self.assertIn("Windows Registry Editor Version 5.00", reg)
        self.assertIn('"Tahoma"="Noto Sans"', reg)
        self.assertIn('"Segoe UI"="Noto Sans"', reg)
        self.assertIn('"Arial"="Liberation Sans"', reg)

    def test_create_desktop_entry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"XDG_DATA_HOME": tmpdir}):
                desktop = create_desktop_entry(
                    name="Test App",
                    exec_cmd="poly-shell exe run /test/app.exe",
                    icon="test-icon",
                    categories="Utility;Office;"
                )
                self.assertTrue(desktop.exists())
                content = desktop.read_text(encoding="utf-8")
                self.assertIn("Name=Test App", content)
                self.assertIn("Exec=poly-shell exe run /test/app.exe", content)
                self.assertIn("Icon=test-icon", content)
                self.assertIn("Categories=Utility;Office;", content)

    def test_find_installed_exe(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            target = root / "drive_c" / "Program Files" / "Zalo" / "Zalo.exe"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"dummy")

            found = find_installed_exe(root, ["drive_c/Program Files*/Zalo/Zalo.exe"])
            self.assertEqual(found, target)

            not_found = find_installed_exe(root, ["drive_c/NonExistent/*.exe"])
            self.assertIsNone(not_found)

    def test_cli_exe_list(self):
        args = argparse.Namespace(exe_action="list")
        res = handle_exe(args)
        self.assertEqual(res, 0)

    @patch("poly_shell.commands.exe_cmd.download_file")
    def test_cli_exe_download_preset(self, mock_dl):
        with tempfile.TemporaryDirectory() as tmpdir:
            args = argparse.Namespace(
                exe_action="download",
                target="zalo",
                output=tmpdir
            )
            res = handle_exe(args)
            self.assertEqual(res, 0)
            mock_dl.assert_called_once()
            called_url = mock_dl.call_args[0][0]
            self.assertEqual(called_url, KNOWN_PRESETS["zalo"]["url"])

    def test_cli_exe_run_nonexistent_file(self):
        args = argparse.Namespace(
            exe_action="run",
            path="/nonexistent/app.exe",
            prefix=None,
            extra_args=[]
        )
        res = handle_exe(args)
        self.assertEqual(res, 1)

    def test_download_file_requires_https_and_enforces_size_cap(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "app.exe"
            for bad_url in ("http://example.com/a.exe", "file:///etc/passwd", "https://example.com/a\n.exe"):
                with self.assertRaises(ConfigError):
                    download_file(bad_url, dest)

            class _FakeStream:
                def __init__(self):
                    self.headers = {"Content-Length": "2048"}
                    self._calls = 0

                def geturl(self):
                    return "https://example.com/a.exe"

                def read(self, _n):
                    self._calls += 1
                    return b"x" * 1024 if self._calls <= 2 else b""

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            with patch("urllib.request.urlopen", return_value=_FakeStream()):
                with self.assertRaises(ConfigError):
                    download_file("https://example.com/a.exe", dest, max_bytes=512)
            self.assertFalse(dest.exists())

            import urllib.request

            from poly_shell.system.wine_apps import _HttpsOnlyRedirectHandler

            handler = _HttpsOnlyRedirectHandler()
            req = urllib.request.Request("https://example.com/a.exe")
            with self.assertRaises(ConfigError):
                handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/evil.exe")

    def test_create_desktop_entry_rejects_newline_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"XDG_DATA_HOME": tmpdir}):
                with self.assertRaises(ConfigError):
                    create_desktop_entry(name="App\nExec=evil", exec_cmd="wine a.exe")
                with self.assertRaises(ConfigError):
                    create_desktop_entry(name="App", exec_cmd="wine a.exe\rEvil=1")
                with self.assertRaises(ConfigError):
                    create_desktop_entry(name="App", exec_cmd="wine a.exe", filename="../../evil.desktop")
                with self.assertRaises(ConfigError):
                    create_desktop_entry(name="App", exec_cmd="wine a.exe", filename="sub/evil.desktop")
                desktop = create_desktop_entry(name="My/Unsafe Name", exec_cmd="wine a.exe")
                self.assertEqual(desktop.parent, Path(tmpdir) / "applications")
                self.assertTrue(desktop.is_file())
                long_desktop = create_desktop_entry(name="A" * 300, exec_cmd="wine a.exe")
                self.assertLessEqual(len(long_desktop.name), 128)
                self.assertTrue(long_desktop.is_file())


if __name__ == "__main__":
    unittest.main()
