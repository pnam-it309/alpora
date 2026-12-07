"""Unit and source-contract tests for transient systemd user app launches (AppLaunch.js & Session.qml)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS_FILE = ROOT / "shell/logic/AppLaunch.js"
SHELL_DIR = ROOT / "shell"
SESSION_QML = SHELL_DIR / "core/Session.qml"


def _eval_app_launch(expr: str):
    runner = """
    const fs = require("fs");
    let code = fs.readFileSync(process.argv[1], "utf8");
    code = code.replace(/^\\s*\\.pragma\\s+library\\s*;?/m, "");
    const expr = process.argv[2];
    const fn = new Function(code + "\\nreturn (" + expr + ");");
    const out = fn();
    process.stdout.write(JSON.stringify(out));
    """
    proc = subprocess.run(
        ["node", "-e", runner, str(JS_FILE), expr],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def _unescape_unit_id(escaped: str) -> str:
    raw_bytes = bytearray()
    i = 0
    while i < len(escaped):
        if escaped[i : i + 2] == "\\x" and i + 4 <= len(escaped):
            raw_bytes.append(int(escaped[i + 2 : i + 4], 16))
            i += 4
        else:
            raw_bytes.extend(escaped[i].encode("ascii"))
            i += 1
    return raw_bytes.decode("utf-8")


class AppLaunchLogicTests(unittest.TestCase):
    def test_unit_name_and_reversible_appid_escaping(self):
        unit = _eval_app_launch('unitName("alpora", "google-chrome", ["/usr/bin/google-chrome-stable"], "a1b2c3d4")')
        self.assertEqual(unit, r"app-alpora-google\x2dchrome@a1b2c3d4.service")

        # Strip .desktop suffix when present
        unit_desktop = _eval_app_launch(
            'unitName("alpora", "org.gnome.Nautilus.desktop", ["nautilus"], "11223344")'
        )
        self.assertEqual(unit_desktop, "app-alpora-org.gnome.Nautilus@11223344.service")

        # Verify original desktop id can be read back from unit name
        m = re.fullmatch(r"app-([^-]+)-(.+)@([0-9a-f]+)\.service", unit)
        self.assertIsNotNone(m)
        assert m is not None
        self.assertEqual(m.group(1), "alpora")
        self.assertEqual(_unescape_unit_id(m.group(2)), "google-chrome")

    def test_escaping_matches_real_systemd_escape_with_slash_hex(self):
        cases_no_slash = [
            "google-chrome",
            "org.gnome.Nautilus",
            "com.visualstudio.code-oss",
            ".hidden",
            "..",
            "a.b",
            "a:b_c.d",
            "0leadingdigit",
            "_leadingunderscore",
            ":leadingcolon",
            "trailing.",
            "a+b@c d",
            "café",
            "ứng-dụng",
        ]
        systemd_escape = shutil.which("systemd-escape")
        for case in cases_no_slash:
            with self.subTest(case=case):
                got = _eval_app_launch(f"escapeAppId({json.dumps(case)})")
                self.assertEqual(_unescape_unit_id(got), case)
                if systemd_escape:
                    expected = subprocess.check_output(
                        [systemd_escape, "--", case], text=True
                    ).strip()
                    self.assertEqual(got, expected)

        # Slashes become \x2f instead of - so dashes never split the unit name
        self.assertEqual(_eval_app_launch('escapeAppId("foo/bar")'), r"foo\x2fbar")
        self.assertEqual(_eval_app_launch('escapeAppId("/.foo/bar-baz")'), r"\x2f.foo\x2fbar\x2dbaz")

    def test_fallback_id_uses_basename_with_dashes_replaced(self):
        self.assertEqual(_eval_app_launch('fallbackAppId(["xdg-open", "/tmp"])'), "xdg_open")
        self.assertEqual(_eval_app_launch('fallbackAppId(["/usr/bin/xdg-open", "https://example.org"])'), "xdg_open")
        self.assertEqual(_eval_app_launch('fallbackAppId(["/usr/local/bin/poly-shell", "update", "tui"])'), "poly_shell")
        self.assertEqual(_eval_app_launch('fallbackAppId(["hyprlock"])'), "hyprlock")
        self.assertEqual(_eval_app_launch('fallbackAppId(["/opt/bin/.my-tool"])'), r"\x2emy_tool")

    def test_rejects_launcher_name_with_dash_or_empty(self):
        for bad in ("poly-shell", "a-b", ""):
            with self.subTest(launcher=bad):
                ok = _eval_app_launch(
                    f'(() => {{ try {{ unitName({json.dumps(bad)}, "firefox", ["firefox"], "00"); return true; }} catch (_) {{ return false; }} }})()'
                )
                self.assertFalse(ok)

    def test_exact_systemd_run_argv_variants(self):
        # 1. Default slice (app.slice), no working directory
        cmd_default = _eval_app_launch(
            'buildCommand({ launcher: "alpora", appId: "firefox.desktop", argv: ["/usr/lib/firefox/firefox", "--new-window"], instanceId: "1234abcd" })'
        )
        self.assertEqual(
            cmd_default,
            [
                "systemd-run",
                "--user",
                "--slice=app.slice",
                "--collect",
                "--quiet",
                "--service-type=exec",
                "-p",
                "ExitType=cgroup",
                "--unit=app-alpora-firefox@1234abcd.service",
                "--",
                "/usr/lib/firefox/firefox",
                "--new-window",
            ],
        )

        # 2. With working directory
        cmd_wd = _eval_app_launch(
            'buildCommand({ launcher: "alpora", appId: "code", argv: ["/usr/bin/code", "."], workingDirectory: "/home/user/proj", instanceId: "deadbeef" })'
        )
        self.assertEqual(
            cmd_wd,
            [
                "systemd-run",
                "--user",
                "--slice=app.slice",
                "--collect",
                "--quiet",
                "--service-type=exec",
                "-p",
                "ExitType=cgroup",
                "--working-directory=/home/user/proj",
                "--unit=app-alpora-code@deadbeef.service",
                "--",
                "/usr/bin/code",
                ".",
            ],
        )

        # 3. Custom slice (session.slice for lock screen) + plain command fallback id
        cmd_lock = _eval_app_launch(
            'buildCommand({ launcher: "alpora", appId: "", argv: ["hyprlock"], slice: "session.slice", instanceId: "cafebabe" })'
        )
        self.assertEqual(
            cmd_lock,
            [
                "systemd-run",
                "--user",
                "--slice=session.slice",
                "--collect",
                "--quiet",
                "--service-type=exec",
                "-p",
                "ExitType=cgroup",
                "--unit=app-alpora-hyprlock@cafebabe.service",
                "--",
                "hyprlock",
            ],
        )

        # 4. Random suffix generated when instanceId omitted
        cmd_random = _eval_app_launch(
            'buildCommand({ launcher: "alpora", appId: "", argv: ["xdg-open", "/tmp"] })'
        )
        self.assertRegex(cmd_random[8], r"^--unit=app-alpora-xdg_open@[0-9a-f]{8}\.service$")

        # 5. Empty argv returns []
        self.assertEqual(_eval_app_launch('buildCommand({ launcher: "alpora", argv: [] })'), [])

    def test_qt6_qml_js_engine_compatibility(self):
        try:
            from PyQt6.QtCore import QCoreApplication
            from PyQt6.QtQml import QJSEngine
        except ImportError:
            self.skipTest("PyQt6 not installed")

        _app = QCoreApplication.instance() or QCoreApplication([])
        engine = QJSEngine()
        code = re.sub(r"^\s*\.pragma\s+library\s*;?", "", JS_FILE.read_text(encoding="utf-8"), count=1, flags=re.MULTILINE)
        res = engine.evaluate(code + '\nJSON.stringify(buildCommand({launcher: "alpora", appId: "google-chrome", argv: ["google-chrome-stable"], workingDirectory: "/tmp", instanceId: "abcd1234"}))')
        self.assertFalse(res.isError(), res.toString())
        parsed = json.loads(res.toString())
        self.assertIn(r"--unit=app-alpora-google\x2dchrome@abcd1234.service", parsed)
        self.assertIn("--working-directory=/tmp", parsed)


class AppLaunchRegressionGuardsTests(unittest.TestCase):
    def _iter_qml_files(self):
        return sorted(SHELL_DIR.rglob("*.qml"))

    def test_no_desktop_entry_execute_calls_in_qml(self):
        offenders = []
        for qml in self._iter_qml_files():
            text = qml.read_text(encoding="utf-8")
            if re.search(r"\.execute\s*\(\s*\)", text):
                offenders.append(str(qml.relative_to(ROOT)))
        self.assertEqual(offenders, [], f"DesktopEntry.execute() still used in: {offenders}")

    def test_no_terminal_or_xdg_open_through_exec_detached(self):
        offenders = []
        pattern = re.compile(r"execDetached\s*\([^;\n]*(?:xdg-open|apps\.terminal|\bterm\.concat\b)", re.MULTILINE)
        for qml in self._iter_qml_files():
            text = qml.read_text(encoding="utf-8")
            if pattern.search(text):
                offenders.append(str(qml.relative_to(ROOT)))
        self.assertEqual(offenders, [], f"Direct execDetached terminal/xdg-open launch in: {offenders}")

    def test_single_dash_free_launcher_constant_and_lock_only_session_slice(self):
        launcher_defs = []
        for qml in self._iter_qml_files():
            text = qml.read_text(encoding="utf-8")
            for m in re.finditer(r"property\s+string\s+appLauncherName\s*:\s*\"([^\"]*)\"", text):
                launcher_defs.append((qml.relative_to(ROOT).as_posix(), m.group(1)))

        self.assertEqual(len(launcher_defs), 1, f"Expected exactly one appLauncherName definition, got {launcher_defs}")
        rel_path, launcher_val = launcher_defs[0]
        self.assertEqual(rel_path, "shell/core/Session.qml")
        self.assertTrue(len(launcher_val) > 0 and "-" not in launcher_val, f"Launcher name must be dash-free: {launcher_val!r}")

        session_text = SESSION_QML.read_text(encoding="utf-8")
        slice_match = re.search(r"property\s+var\s+appSlices\s*:\s*\(\{\s*([^}]*)\s*\}\)", session_text)
        self.assertIsNotNone(slice_match, "Missing appSlices mapping in Session.qml")
        assert slice_match is not None
        entries = [item.strip() for item in slice_match.group(1).split(",") if item.strip()]
        self.assertEqual(entries, ['lock: "session.slice"'])

    def test_no_direct_hyprlock_exec_outside_session_launch_and_xdg_welcome(self):
        offenders = []
        for qml in self._iter_qml_files():
            text = qml.read_text(encoding="utf-8")
            if re.search(r"(?:IpcClient\.exec|Quickshell\.execDetached)\s*\([^;\n]*hyprlock", text):
                offenders.append(str(qml.relative_to(ROOT)))
        self.assertEqual(offenders, [], f"Direct hyprlock exec bypassing Session.launch('lock') in: {offenders}")

        power_state = (SHELL_DIR / "core/PowerState.qml").read_text(encoding="utf-8")
        self.assertIn('Session.launch("lock")', power_state)

        welcome_qml = (SHELL_DIR / "welcome.qml").read_text(encoding="utf-8")
        self.assertIn("XDG_STATE_HOME", welcome_qml)
        self.assertNotIn("mkdir -p ~/.local/state", welcome_qml)


if __name__ == "__main__":
    unittest.main()
