"""Unit tests for poly_shell.lock_media."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from poly_shell.lock_media import (
    MAX_ART_BYTES,
    TRANSPARENT_1X1_PNG,
    default_art_path,
    get_art,
    get_artist,
    get_controls,
    get_title,
)


class LockMediaTests(unittest.TestCase):
    def test_transparent_png_bytes(self):
        self.assertTrue(TRANSPARENT_1X1_PNG.startswith(b"\x89PNG\r\n\x1a\n"))

    @patch("poly_shell.lock_media.get_status", return_value="Playing")
    @patch("poly_shell.lock_media.subprocess.run")
    def test_get_title_playing(self, mock_run, mock_status):
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "Starboy (feat. Daft Punk)\n"
        mock_run.return_value = mock_proc
        self.assertEqual(get_title(), "Starboy (feat. Daft Punk)")

    @patch("poly_shell.lock_media.get_status", return_value="Playing")
    @patch("poly_shell.lock_media.subprocess.run")
    def test_get_title_truncated(self, mock_run, mock_status):
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "A" * 50 + "\n"
        mock_run.return_value = mock_proc
        title = get_title(max_len=20)
        self.assertEqual(len(title), 20)
        self.assertTrue(title.endswith("…"))

    @patch("poly_shell.lock_media.get_status", return_value="")
    def test_get_title_stopped_empty(self, mock_status):
        self.assertEqual(get_title(), "")

    @patch("poly_shell.lock_media.get_status", return_value="Playing")
    @patch("poly_shell.lock_media.subprocess.run")
    def test_get_artist_playing(self, mock_run, mock_status):
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "The Weeknd\n"
        mock_run.return_value = mock_proc
        self.assertEqual(get_artist(), "The Weeknd")

    @patch("poly_shell.lock_media.get_status")
    def test_get_controls(self, mock_status):
        mock_status.return_value = "Playing"
        self.assertIn("󰏤", get_controls())

        mock_status.return_value = "Paused"
        self.assertIn("󰐊", get_controls())

        mock_status.return_value = "Stopped"
        self.assertEqual(get_controls(), "")

        mock_status.return_value = ""
        self.assertEqual(get_controls(), "")

    def test_get_art_fallback_transparent(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "lock-art.png"
            with patch("poly_shell.lock_media.get_status", return_value=""):
                path_str = get_art(target)
                self.assertEqual(path_str, str(target))
                self.assertTrue(target.is_file())
                self.assertEqual(target.read_bytes(), TRANSPARENT_1X1_PNG)

    def test_get_art_local_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sample_art = Path(tmpdir) / "sample_cover.jpg"
            sample_art.write_bytes(b"FAKE_IMAGE_DATA_12345")
            target = Path(tmpdir) / "lock-art.png"

            with patch("poly_shell.lock_media.get_status", return_value="Playing"):
                with patch("poly_shell.lock_media.subprocess.run") as mock_run:
                    mock_proc = MagicMock()
                    mock_proc.returncode = 0
                    mock_proc.stdout = f"file://{sample_art.as_posix()}\n"
                    mock_run.return_value = mock_proc

                    path_str = get_art(target)
                    self.assertEqual(path_str, str(target))
                    self.assertEqual(target.read_bytes(), b"FAKE_IMAGE_DATA_12345")

    def test_default_art_path_avoids_shared_tmp(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = Path(tmpdir) / "runtime"
            state = Path(tmpdir) / "state"
            runtime.mkdir(mode=0o700)
            with patch.dict("os.environ", {"XDG_RUNTIME_DIR": str(runtime), "XDG_STATE_HOME": str(state)}, clear=False):
                art_path = default_art_path()
                self.assertTrue(art_path.is_relative_to(runtime))
                self.assertNotIn("/tmp/alpora-lock-art", str(art_path))

            with patch.dict("os.environ", {"XDG_RUNTIME_DIR": "", "XDG_STATE_HOME": str(state)}, clear=False):
                fallback_path = default_art_path()
                self.assertTrue(fallback_path.is_relative_to(state))
                self.assertNotIn("/tmp/alpora-lock-art", str(fallback_path))

    def test_get_art_rejects_cleartext_http_oversized_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dest = base / "art.png"
            evil_target = base / "victim.txt"
            evil_target.write_bytes(b"UNCHANGED")
            dest.symlink_to(evil_target)

            # Cleartext HTTP URL must fall back to atomic transparent PNG without following dest symlink
            with patch("poly_shell.lock_media.get_status", return_value="Playing"), \
                 patch("poly_shell.lock_media.subprocess.run", return_value=MagicMock(returncode=0, stdout="http://insecure.example/art.png\n")), \
                 patch("poly_shell.lock_media.urllib.request.urlopen") as mock_open:
                get_art(dest)
                mock_open.assert_not_called()
            self.assertEqual(evil_target.read_bytes(), b"UNCHANGED")
            self.assertFalse(dest.is_symlink())
            self.assertEqual(dest.read_bytes(), TRANSPARENT_1X1_PNG)

            # Oversized local artwork rejected
            big = base / "huge.png"
            big.write_bytes(b"X" * (MAX_ART_BYTES + 1))
            with patch("poly_shell.lock_media.get_status", return_value="Playing"), \
                 patch("poly_shell.lock_media.subprocess.run", return_value=MagicMock(returncode=0, stdout=f"file://{big.as_posix()}\n")):
                get_art(dest)
            self.assertEqual(dest.read_bytes(), TRANSPARENT_1X1_PNG)


if __name__ == "__main__":
    unittest.main()
