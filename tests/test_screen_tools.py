"""Regression tests for scripts/screen-tools.sh XDG runtime PID handling."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "screen-tools.sh"


class ScreenToolsTests(unittest.TestCase):
    def test_no_hardcoded_tmp_recorder_pid(self):
        content = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("/tmp/alpora-recorder.pid", content)
        self.assertIn("XDG_RUNTIME_DIR", content)
        self.assertIn("/alpora", content)
        self.assertIn("recorder.pid", content)

    def test_record_start_and_stop_use_xdg_runtime_dir_pid_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            runtime_dir = root / "runtime"
            runtime_dir.mkdir(mode=0o700)
            videos_dir = root / "Videos"
            videos_dir.mkdir()

            # Stub xdg-user-dir, slurp, wf-recorder, notify-send
            (fake_bin / "xdg-user-dir").write_text(f"#!/usr/bin/env bash\necho '{videos_dir}'\n", encoding="utf-8")
            (fake_bin / "slurp").write_text("#!/usr/bin/env bash\necho '0,0 100x100'\n", encoding="utf-8")
            (fake_bin / "wf-recorder").write_text(
                "#!/usr/bin/env python3\nimport signal, sys, time\nsignal.signal(signal.SIGINT, lambda *_: sys.exit(0))\ntime.sleep(30)\n",
                encoding="utf-8",
            )
            (fake_bin / "notify-send").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            for tool in fake_bin.iterdir():
                tool.chmod(0o755)

            env = {
                "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
                "HOME": str(root),
                "XDG_RUNTIME_DIR": str(runtime_dir),
            }
            start = subprocess.run(
                ["bash", str(SCRIPT), "record-start"],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(start.returncode, 0, start.stderr)
            pid_file = runtime_dir / "alpora" / "recorder.pid"
            self.assertTrue(pid_file.is_file())
            self.assertFalse(Path("/tmp/alpora-recorder.pid").exists())

            stop = subprocess.run(
                ["bash", str(SCRIPT), "record-stop"],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(stop.returncode, 0, stop.stderr)
            self.assertFalse(pid_file.exists())

            # Corrupt/negative PID file must not block record-start
            pid_file.parent.mkdir(parents=True, exist_ok=True)
            pid_file.write_text("-1", encoding="utf-8")
            restart = subprocess.run(
                ["bash", str(SCRIPT), "record-start"],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(restart.returncode, 0, restart.stderr)
            self.assertTrue(pid_file.read_text(encoding="utf-8").strip().isdigit())
            subprocess.run(["bash", str(SCRIPT), "record-stop"], env=env, capture_output=True, timeout=5, check=False)


if __name__ == "__main__":
    unittest.main()
