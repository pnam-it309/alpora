"""Shared helpers for transient systemd user services and desktop session environment."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
from collections.abc import Iterable
from pathlib import Path

SESSION_ENV_KEYS: tuple[str, ...] = (
    "WAYLAND_DISPLAY",
    "DISPLAY",
    "HYPRLAND_INSTANCE_SIGNATURE",
    "XDG_CURRENT_DESKTOP",
    "XDG_SESSION_TYPE",
    "XDG_CONFIG_HOME",
    "XDG_STATE_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
)

START_IMPORT_ENV_KEYS: tuple[str, ...] = (
    *SESSION_ENV_KEYS,
    "XCURSOR_THEME",
    "XCURSOR_SIZE",
    "QT_QPA_PLATFORM",
    "QT_QPA_PLATFORMTHEME",
)

WALLPAPER_ENV_KEYS: tuple[str, ...] = (
    "WAYLAND_DISPLAY",
    "DISPLAY",
    "XDG_RUNTIME_DIR",
)


def forward_session_env(keys: Iterable[str] = SESSION_ENV_KEYS) -> dict[str, str]:
    """Return non-empty whitelisted session variables for child user services."""
    env: dict[str, str] = {}
    for name in keys:
        value = os.environ.get(name)
        if value and "\x00" not in value and "\n" not in value and "\r" not in value:
            env[name] = value
    return env


def escape_unit_app_id(value: str) -> str:
    """Escape a desktop or helper ID for systemd transient service names."""
    out: list[str] = []
    for index, byte in enumerate(value.encode("utf-8")):
        is_ascii_alnum = (0x30 <= byte <= 0x39) or (0x41 <= byte <= 0x5A) or (0x61 <= byte <= 0x7A)
        is_safe = is_ascii_alnum or byte in (0x3A, 0x5F) or (byte == 0x2E and index > 0)
        out.append(chr(byte) if is_safe else f"\\x{byte:02x}")
    return "".join(out)


def app_unit_name(app_id: str, launcher: str = "alpora", instance_id: str | None = None) -> str:
    """Build an app-<launcher>-<escaped_id>@<instance>.service unit name."""
    cleaned = re.sub(r"\.desktop$", "", app_id.strip()) or "app"
    suffix = instance_id or uuid.uuid4().hex[:8]
    return f"app-{launcher}-{escape_unit_app_id(cleaned)}@{suffix}.service"


def build_systemd_run_command(
    unit: str,
    argv: Iterable[str],
    *,
    slice_name: str = "app.slice",
    part_of_graphical: bool = True,
    exit_type_cgroup: bool = False,
    description: str | None = None,
    env: dict[str, str] | None = None,
) -> list[str]:
    """Construct a systemd-run --user --service-type=exec command without shell interpolation."""
    command: list[str] = [
        "systemd-run",
        "--user",
        f"--slice={slice_name}",
        "--quiet",
        "--collect",
        "--service-type=exec",
        f"--unit={unit}",
    ]
    if part_of_graphical:
        command.extend(["-p", "PartOf=graphical-session.target"])
    if exit_type_cgroup:
        command.extend(["-p", "ExitType=cgroup"])
    if description:
        command.append(f"--description={description}")
    if env:
        for name, value in env.items():
            if "\x00" not in value and "\n" not in value and "\r" not in value:
                command.append(f"--setenv={name}={value}")
    command.append("--")
    command.extend(str(part) for part in argv)
    return command


def build_shell_app_env(paths, root: Path, extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Build the environment passed to auxiliary Poly Shell Quickshell windows."""
    env = forward_session_env()
    env.update(
        POLY_SHELL_ROOT=str(root),
        POLY_SHELL_STATE=str(paths.session),
        POLY_SHELL_CTL=str(root / "bin/poly-shell"),
        POLY_SHELL_ASSETS=str(root / "assets"),
        PYTHONPATH=f"{root}:{os.environ.get('PYTHONPATH', '')}".rstrip(":"),
        PATH=f"{root / 'bin'}:{Path.home() / '.local/bin'}:{os.environ.get('PATH', '')}".rstrip(":"),
    )
    if extra_env:
        env.update(extra_env)
    return env


def is_unit_active(unit: str) -> bool:
    """Return True if the named systemd --user unit is currently active."""
    if not shutil.which("systemctl"):
        return False
    res = subprocess.run(
        ["systemctl", "--user", "is-active", "--quiet", unit],
        capture_output=True,
        check=False,
        timeout=3,
    )
    return res.returncode == 0


def is_caffeine_pid_alive(pid: int) -> bool:
    """Return True if pid currently belongs to a live systemd-inhibit process."""
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="ascii", errors="ignore")
        return "systemd-inhibit" in comm
    except OSError:
        return False


def is_caffeine_active(paths) -> bool:
    """Verify caffeine state against its live unit or PID when tracked."""
    active_marker = paths.state / "caffeine.active"
    if not active_marker.exists():
        return False
    unit_marker = paths.state / "caffeine.unit"
    if unit_marker.exists():
        unit_name = unit_marker.read_text(encoding="utf-8", errors="ignore").strip() or "poly-shell-caffeine.service"
        return is_unit_active(unit_name)
    pid_file = paths.state / "caffeine.pid"
    if pid_file.exists():
        try:
            return is_caffeine_pid_alive(int(pid_file.read_text(encoding="utf-8").strip()))
        except (OSError, ValueError):
            return False
    return True
