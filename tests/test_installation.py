"""Exercise the real installer under a clean HOME, never the current session."""
import configparser
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipIf(os.name == 'nt', 'Installer tests require POSIX execution')
class CleanInstallationTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory(prefix='poly clean install ')
        self.addCleanup(temporary.cleanup)
        self.home=Path(temporary.name)
        self.env=dict(os.environ,HOME=str(self.home),XDG_CONFIG_HOME=str(self.home/'config'),
                      XDG_STATE_HOME=str(self.home/'state'),XDG_DATA_HOME=str(self.home/'data'),
                      XDG_RUNTIME_DIR=str(self.home/'runtime'))
        for name in ('HYPRLAND_INSTANCE_SIGNATURE','WAYLAND_DISPLAY','DISPLAY'):self.env.pop(name,None)

    def install(self):
        return subprocess.run([str(ROOT/'bin/poly-shell'),'install'],env=self.env,capture_output=True,text=True,timeout=8)

    def test_first_install_and_repeat_preserve_unrelated_files_under_spaced_home(self):
        sentinel=self.home/'config/unrelated';sentinel.parent.mkdir(parents=True);sentinel.write_text('keep me')
        before=None
        for _ in range(2):
            result=self.install();self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual((self.home/'.local/bin/poly-shell').resolve(),ROOT/'bin/poly-shell')
            self.assertEqual((self.home/'.local/bin/alpora-fetch').resolve(),ROOT/'bin/alpora-fetch')
            self.assertEqual((self.home/'config/quickshell/poly-shell').resolve(),ROOT/'shell')
            unit=(self.home/'config/systemd/user/poly-shell.service').read_text()
            self.assertIn('ExecStart="'+str(self.home/'.local/bin/poly-shell')+'" run',unit)
            desktop=(self.home/'data/applications/poly-shell-settings.desktop').read_text()
            self.assertIn(str(ROOT/'bin/poly-shell'),desktop)
            self.assertEqual(sentinel.read_text(),'keep me')
            card=subprocess.run([str(self.home/'.local/bin/alpora-fetch'),'--once'],
                                env=self.env,cwd=self.home,capture_output=True,text=True,timeout=3)
            self.assertEqual(card.returncode,0,card.stderr)
            self.assertIn('A L P O R A',card.stdout)
            if before is not None:self.assertEqual(unit,before)
            before=unit

    def test_existing_unrelated_launcher_is_refused_and_preserved(self):
        for name in ('poly-shell','alpora-fetch'):
            with self.subTest(name=name):
                target=self.home/'.local/bin'/name
                target.parent.mkdir(parents=True,exist_ok=True);target.write_text('personal launcher')
                result=self.install()
                self.assertNotEqual(result.returncode,0)
                self.assertIn('Refusing to overwrite',result.stderr)
                self.assertEqual(target.read_text(),'personal launcher')
                self.assertFalse((self.home/'config/systemd/user/poly-shell.service').exists())
                target.unlink()

    def test_settings_launcher_conflict_is_detected_before_any_installation_writes(self):
        target=self.home/'data/applications/poly-shell-settings.desktop'
        target.parent.mkdir(parents=True);target.write_text('personal desktop entry')
        result=self.install()
        self.assertNotEqual(result.returncode,0)
        self.assertIn('Existing settings launcher differs',result.stderr)
        self.assertEqual(target.read_text(),'personal desktop entry')
        self.assertFalse((self.home/'.local/bin').exists())
        self.assertFalse((self.home/'config/systemd').exists())
        self.assertFalse((self.home/'config/quickshell').exists())

    def _parse_unit(self, text: str) -> configparser.ConfigParser:
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str
        parser.read_string(text)
        return parser

    def _env_for_home(self, home: Path) -> dict[str, str]:
        env = dict(
            os.environ,
            HOME=str(home),
            XDG_CONFIG_HOME=str(home / "config"),
            XDG_STATE_HOME=str(home / "state"),
            XDG_DATA_HOME=str(home / "data"),
            XDG_RUNTIME_DIR=str(home / "runtime"),
        )
        for name in ("HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY"):
            env.pop(name, None)
        return env

    def _install_in(self, home: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(ROOT / "bin/poly-shell"), "install"],
            env=self._env_for_home(home),
            capture_output=True,
            text=True,
            timeout=8,
        )

    def _frozen_first_release_unit(self, launcher: Path) -> str:
        # Frozen literal of the exact unit written by the initial release (084e9b6b).
        escaped = str(launcher).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
        return (
            "[Unit]\n"
            "Description=Poly Shell desktop panel\n"
            "PartOf=graphical-session.target\n"
            "After=graphical-session.target\n"
            "StartLimitIntervalSec=30\n"
            "StartLimitBurst=3\n"
            "\n"
            "[Service]\n"
            "Type=simple\n"
            f'ExecStart="{escaped}" run\n'
            "Restart=on-failure\n"
            "RestartSec=2\n"
            "TimeoutStopSec=5\n"
            "KillMode=control-group\n"
            "StandardOutput=journal\n"
            "StandardError=journal\n"
            "SyslogIdentifier=poly-shell\n"
        )

    def _frozen_previous_release_unit(self, launcher: Path) -> str:
        # Frozen literal of the exact unit written by the release before Slice=session.slice.
        return (
            self._frozen_first_release_unit(launcher)
            + "\n[Install]\nWantedBy=graphical-session.target\n"
        )

    def _frozen_slice_only_release_unit(self, launcher: Path) -> str:
        # Frozen literal of the unit right after Slice=session.slice and before OOMPolicy=continue.
        return self._frozen_previous_release_unit(launcher).replace(
            "Type=simple\n",
            "Type=simple\nSlice=session.slice\n",
            1,
        )

    def test_fresh_install_writes_session_slice_in_service_section(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        unit_text_content = (self.home / "config/systemd/user/poly-shell.service").read_text(encoding="utf-8")
        parsed = self._parse_unit(unit_text_content)
        self.assertEqual(parsed["Service"]["Slice"], "session.slice")
        self.assertEqual(parsed["Service"]["OOMPolicy"], "continue")
        for auxiliary in ("alpora-shell.service", "alpora-watchdog.service"):
            aux_parsed = self._parse_unit((self.home / "config/systemd/user" / auxiliary).read_text(encoding="utf-8"))
            self.assertEqual(aux_parsed["Service"]["Slice"], "session.slice")

    def test_previous_release_units_are_upgraded_to_session_slice(self):
        for label, builder in (
            ("first_release", self._frozen_first_release_unit),
            ("previous_release", self._frozen_previous_release_unit),
            ("slice_only_release", self._frozen_slice_only_release_unit),
        ):
            with self.subTest(release=label):
                case_home = self.home / f"upgrade {label}"
                case_home.mkdir()
                launcher = case_home / ".local/bin/poly-shell"
                old_unit = builder(launcher)
                expected_unit = self._frozen_previous_release_unit(launcher).replace(
                    "Type=simple\n",
                    "Type=simple\nSlice=session.slice\nOOMPolicy=continue\n",
                    1,
                )
                unit_path = case_home / "config/systemd/user/poly-shell.service"
                unit_path.parent.mkdir(parents=True, exist_ok=True)
                unit_path.write_text(old_unit, encoding="utf-8")
                result = self._install_in(case_home)
                self.assertEqual(result.returncode, 0, result.stderr)
                upgraded = unit_path.read_text(encoding="utf-8")
                self.assertNotEqual(upgraded, old_unit)
                self.assertEqual(upgraded, expected_unit)
                parsed = self._parse_unit(upgraded)
                self.assertEqual(parsed["Service"]["Slice"], "session.slice")
                self.assertEqual(parsed["Service"]["OOMPolicy"], "continue")
                self.assertEqual(parsed["Service"]["ExecStart"], f'"{launcher}" run')

    def test_hand_edited_previous_release_unit_is_refused_and_preserved(self):
        launcher = self.home / ".local/bin/poly-shell"
        cases = (
            ("first_release_edited", self._frozen_first_release_unit(launcher) + "Environment=CUSTOM=1\n"),
            ("previous_release_edited", self._frozen_previous_release_unit(launcher) + "# hand edit\n"),
            (
                "previous_release_service_edited",
                self._frozen_previous_release_unit(launcher).replace("RestartSec=2\n", "RestartSec=5\n"),
            ),
            ("different_launcher", self._frozen_previous_release_unit(Path("/other/home/.local/bin/poly-shell"))),
        )
        for label, edited_unit in cases:
            with self.subTest(case=label):
                unit_path = self.home / "config/systemd/user/poly-shell.service"
                unit_path.parent.mkdir(parents=True, exist_ok=True)
                unit_path.write_text(edited_unit, encoding="utf-8")
                result = self.install()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Existing service differs", result.stderr)
                self.assertEqual(unit_path.read_text(encoding="utf-8"), edited_unit)
                self.assertFalse((self.home / ".local/bin").exists())
                self.assertFalse((self.home / "config/quickshell").exists())

    def test_non_regular_or_unreadable_unit_is_refused_before_any_writes(self):
        # Broken symlink to existing dir, broken symlink to missing dir, valid symlink to
        # external prior-release file, non-UTF-8 file, and directory must all be refused cleanly.
        cases = ("broken_symlink_existing_dir", "broken_symlink_missing_dir", "valid_symlink", "non_utf8", "directory")
        for case in cases:
            with self.subTest(case=case):
                case_home = self.home / f"bad-{case}"
                case_home.mkdir()
                unit_path = case_home / "config/systemd/user/poly-shell.service"
                unit_path.parent.mkdir(parents=True, exist_ok=True)
                external_target = self.home / f"external-{case}.service"
                old_external_text = self._frozen_previous_release_unit(case_home / ".local/bin/poly-shell")

                if case == "broken_symlink_existing_dir":
                    unit_path.symlink_to(external_target)
                elif case == "broken_symlink_missing_dir":
                    unit_path.symlink_to(self.home / "missing-dir/poly-shell.service")
                elif case == "valid_symlink":
                    external_target.write_text(old_external_text, encoding="utf-8")
                    unit_path.symlink_to(external_target)
                elif case == "non_utf8":
                    unit_path.write_bytes(b"\xff\xfe\x00binary")
                elif case == "directory":
                    unit_path.mkdir()

                result = self._install_in(case_home)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Existing service differs", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse((case_home / ".local/bin").exists())
                self.assertFalse((case_home / "config/quickshell").exists())

                if case == "broken_symlink_existing_dir":
                    self.assertFalse(external_target.exists())
                elif case == "valid_symlink":
                    self.assertEqual(external_target.read_text(encoding="utf-8"), old_external_text)
                elif case == "non_utf8":
                    self.assertEqual(unit_path.read_bytes(), b"\xff\xfe\x00binary")

    def test_upgrade_aborts_without_modifying_old_unit_when_later_target_conflicts(self):
        launcher = self.home / ".local/bin/poly-shell"
        old_unit = self._frozen_previous_release_unit(launcher)
        unit_path = self.home / "config/systemd/user/poly-shell.service"
        unit_path.parent.mkdir(parents=True, exist_ok=True)
        unit_path.write_text(old_unit, encoding="utf-8")

        desktop = self.home / "data/applications/poly-shell-settings.desktop"
        desktop.parent.mkdir(parents=True, exist_ok=True)
        desktop.write_text("personal desktop entry", encoding="utf-8")

        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Existing settings launcher differs", result.stderr)
        self.assertEqual(unit_path.read_text(encoding="utf-8"), old_unit)
        self.assertFalse((self.home / ".local/bin").exists())

    def test_special_character_home_previous_release_unit_is_upgraded(self):
        special_home = self.home / 'weird%user\\name"home'
        special_home.mkdir()
        launcher = special_home / ".local/bin/poly-shell"
        old_unit = self._frozen_previous_release_unit(launcher)
        unit_path = special_home / "config/systemd/user/poly-shell.service"
        unit_path.parent.mkdir(parents=True, exist_ok=True)
        unit_path.write_text(old_unit, encoding="utf-8")

        result = self._install_in(special_home)
        self.assertEqual(result.returncode, 0, result.stderr)
        upgraded = unit_path.read_text(encoding="utf-8")
        self.assertEqual(
            upgraded,
            old_unit.replace("Type=simple\n", "Type=simple\nSlice=session.slice\nOOMPolicy=continue\n", 1),
        )

    def test_settings_desktop_symlink_or_non_utf8_is_refused_before_writes(self):
        desktop = self.home / "data/applications/poly-shell-settings.desktop"
        desktop.parent.mkdir(parents=True, exist_ok=True)
        external = self.home / "external.desktop"
        desktop.symlink_to(external)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Existing settings launcher differs", result.stderr)
        self.assertFalse(external.exists())
        self.assertFalse((self.home / ".local/bin").exists())

    def test_pkgbuild_includes_fast_ipc_and_all_systemd_units(self):
        pkgbuild = (ROOT / "packaging/aur/PKGBUILD").read_text(encoding="utf-8")
        self.assertIn("fast_ipc_client.c", pkgbuild)
        self.assertIn("poly-ipc-fast", pkgbuild)
        for unit in (
            "poly-shell.service",
            "alpora-shell.service",
            "alpora-watchdog.service",
            "alpora-session.target",
        ):
            self.assertIn(unit, pkgbuild)

    def test_get_sh_has_no_stow_adopt_or_ignored_git_errors(self):
        script = (ROOT / "install/get.sh").read_text(encoding="utf-8")
        self.assertNotIn("--adopt", script)
        self.assertNotIn("fetch origin \"$branch\" --depth=1 || true", script)
        self.assertNotIn("checkout \"$branch\" || true", script)
        self.assertNotIn("reset --hard \"origin/$branch\" || true", script)
        self.assertIn("validate_branch_name", script)
        self.assertIn("backup_stow_conflicts", script)

    def test_get_sh_branch_validation_and_shallow_update_harness(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            (src / "dotfiles/poly-shell/.config/poly-shell").mkdir(parents=True)
            (src / "bin").mkdir()
            (src / "install").mkdir()
            (src / "scripts").mkdir()
            (src / "shell").mkdir()
            (src / "dotfiles/poly-shell/.config/poly-shell/settings.json").write_text("{}", encoding="utf-8")
            (src / "bin/poly-shell").write_text("#!/bin/sh\n", encoding="utf-8")
            (src / "bin/alpora-fetch").write_text("#!/bin/sh\n", encoding="utf-8")
            (src / "install/x.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            (src / "scripts/x.sh").write_text("#!/bin/sh\n", encoding="utf-8")

            subprocess.run(["git", "-C", str(src), "init", "-q", "-b", "main"], check=True)
            subprocess.run(["git", "-C", str(src), "config", "user.email", "t@e.com"], check=True)
            subprocess.run(["git", "-C", str(src), "config", "user.name", "t"], check=True)
            subprocess.run(["git", "-C", str(src), "add", "."], check=True)
            subprocess.run(["git", "-C", str(src), "commit", "-qm", "init"], check=True)
            subprocess.run(["git", "-C", str(src), "checkout", "-qb", "dev"], check=True)
            (src / "dotfiles/poly-shell/.config/poly-shell/settings.json").write_text('{"v":2}', encoding="utf-8")
            subprocess.run(["git", "-C", str(src), "commit", "-am", "dev", "-q"], check=True)
            subprocess.run(["git", "-C", str(src), "checkout", "-q", "main"], check=True)
            subprocess.run(["git", "clone", "--bare", "-q", str(src), str(root / "remote.git")], check=True)

            script = (ROOT / "install/get.sh").read_text(encoding="utf-8").replace('main "$@"', "")
            harness = root / "harness.sh"
            harness.write_text(script, encoding="utf-8")

            test_cmd = f"""
set -euo pipefail
source "{harness}"
for bad in "" "-u" "foo.lock" "a/.hidden" "a/b.lock/c" "@" "a..b" "a//b" "a@{{0}}"; do
    if validate_branch_name "$bad"; then
        echo "accepted bad branch: $bad" >&2
        exit 1
    fi
done
validate_branch_name "main"
validate_branch_name "release/v1.3.0"

cd "{root}"
export HOME="{root / 'home'}"
export XDG_CONFIG_HOME="$HOME/.config"
export ALPORA_DIR="{root / 'installed'}"
export ALPORA_REPO_URL="file://{root / 'remote.git'}"
mkdir -p "$HOME/.config/poly-shell"
echo "custom" > "$HOME/.config/poly-shell/settings.json"

ALPORA_BRANCH=main setup_repository
ALPORA_BRANCH=dev setup_repository
test "$(git -C "$ALPORA_DIR" rev-parse --abbrev-ref HEAD)" = "dev"
if command -v stow >/dev/null 2>&1; then
    stow_dotfiles
    test -L "$HOME/.config/poly-shell/settings.json"
    test "$(find "$HOME/.config/alpora-backups" -name settings.json | wc -l)" -eq 1
fi
"""
            res = subprocess.run(["bash", "-c", test_cmd], capture_output=True, text=True, timeout=20)
            self.assertEqual(res.returncode, 0, res.stdout + "\n" + res.stderr)
