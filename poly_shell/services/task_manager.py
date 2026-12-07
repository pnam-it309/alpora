"""Linux process, performance, and services manager for ALPORA Mini Task Manager.

Optimized with single-pass /proc/[pid]/stat parser, TTL cache and Circuit Breaker isolation.
"""
from __future__ import annotations

import getpass
import os
import re
import signal
from pathlib import Path
from typing import Any

from ..adapters.base import SafeRunner
from ..core.resilience import TTLCache
from ..core.state import ConfigError
from ..system.running_apps import PROTECTED_NAMES, _ancestor_pids, _read_process
from .developer_metrics import _cpu_model, _cpu_percent, _cpu_temperature, _gpu, _memory

_proc_cache = TTLCache(ttl=1.0, maxsize=8)
_PAGE_SIZE_KB = os.sysconf("SC_PAGE_SIZE") // 1024 if hasattr(os, "sysconf") else 4
_USER_CACHE: dict[int, str] = {}
_SYSTEM_AUTOSTART_DIR = Path("/etc/xdg/autostart")
_DESKTOP_BASENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,127}\.desktop$")
_ALLOWED_SIGNALS = frozenset({signal.SIGHUP.value, signal.SIGINT.value, signal.SIGKILL.value, signal.SIGTERM.value})


def _user_autostart_dir() -> Path:
    xdg_config = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_config).expanduser() if xdg_config else (Path.home() / ".config")
    return base / "autostart"


def _read_uptime_seconds() -> float:
    try:
        raw = Path("/proc/uptime").read_text(encoding="ascii").split()
        return max(1.0, float(raw[0]))
    except (OSError, ValueError, IndexError):
        return 1.0


def _get_mem_total() -> int:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 16 * 1024 * 1024  # Fallback 16GB in kB


def _resolve_username(uid: int) -> str:
    if uid not in _USER_CACHE:
        try:
            import pwd
            _USER_CACHE[uid] = pwd.getpwuid(uid).pw_name
        except Exception:
            _USER_CACHE[uid] = str(uid)
    return _USER_CACHE[uid]


def get_processes(sort_by: str = "cpu", limit: int = 80) -> list[dict[str, Any]]:
    """Scan /proc with single-pass stat parsing and TTL cache optimization."""
    cache_key = f"procs_{sort_by}_{limit}"
    cached = _proc_cache.get(cache_key)
    if cached is not None:
        return cached

    processes: list[dict[str, Any]] = []
    proc_dir = Path("/proc")
    if not proc_dir.exists():
        return processes

    mem_total_kb = _get_mem_total()

    STATE_LABELS = {
        "R": "Running",
        "S": "Sleeping",
        "D": "Disk Sleep",
        "Z": "Zombie",
        "T": "Stopped",
        "I": "Idle",
    }

    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            # Single-pass read on stat: contains pid, comm, state, utime, stime, rss
            stat_text = (entry / "stat").read_text(encoding="ascii", errors="replace")
            # Comm can contain spaces or parenthesis: e.g. "1234 (Web Content) S ..."
            l_paren = stat_text.find("(")
            r_paren = stat_text.rfind(")")
            if l_paren == -1 or r_paren == -1:
                continue

            name = stat_text[l_paren + 1 : r_paren][:32]
            rest = stat_text[r_paren + 2 :].split()
            if len(rest) < 22:
                continue

            state_code = rest[0]
            status_label = STATE_LABELS.get(state_code, state_code)
            utime = int(rest[11])
            stime = int(rest[12])
            num_threads = int(rest[17])
            starttime = int(rest[19])
            rss_pages = int(rest[21])

            # Memory metrics
            rss_kb = rss_pages * _PAGE_SIZE_KB
            mem_mb = round(rss_kb / 1024.0, 1)
            mem_pct = round(100.0 * rss_kb / mem_total_kb, 1) if mem_total_kb else 0.0

            # Real average CPU percentage since process start
            hz = float(os.sysconf("SC_CLK_TCK"))
            uptime_sec = _read_uptime_seconds()
            total_cpu_sec = (utime + stime) / hz
            elapsed_sec = max(0.1, uptime_sec - (starttime / hz))
            cpu_pct = round(min(100.0, (100.0 * total_cpu_sec) / elapsed_sec), 1)

            # Owner UID from entry stat
            uid = entry.stat().st_uid
            user_name = _resolve_username(uid)

            processes.append({
                "pid": pid,
                "name": name,
                "status": status_label,
                "user": user_name,
                "memory_mb": mem_mb,
                "memory_percent": mem_pct,
                "cpu_percent": cpu_pct,
                "threads": num_threads,
                "cmdline": f"[{name}]",
            })
        except (OSError, ValueError, IndexError):
            continue

    if sort_by == "memory":
        processes.sort(key=lambda p: p["memory_mb"], reverse=True)
    else:
        processes.sort(key=lambda p: (p["cpu_percent"], p["memory_mb"]), reverse=True)

    result = processes[:limit]
    _proc_cache.set(cache_key, result)
    return result


def kill_process(pid: int, sig: int = 15) -> bool:
    """Terminate or kill a process by PID with safety checks."""
    if type(pid) is not int or pid <= 1:
        raise ConfigError("Cannot terminate system critical process (PID <= 1)")
    if type(sig) is not int or sig not in _ALLOWED_SIGNALS:
        raise ConfigError(f"Unsupported signal {sig!r}; allowed signals: {sorted(_ALLOWED_SIGNALS)}")
    if pid == os.getpid() or pid in _ancestor_pids(os.getpid()):
        raise ConfigError("Cannot terminate protected session process")
    proc = _read_process(pid)
    if proc is not None:
        if proc.get("protected") or proc.get("name", "").lower() in PROTECTED_NAMES or proc.get("exe", "").lower() in PROTECTED_NAMES:
            raise ConfigError(f"Cannot terminate protected process: {proc.get('name', pid)}")
        if hasattr(os, "getuid") and proc.get("uid") != os.getuid():
            raise ConfigError(f"Permission denied to terminate PID {pid}")
    try:
        os.kill(pid, sig)
        _proc_cache.clear()
        return True
    except ProcessLookupError as exc:
        raise ConfigError(f"Process {pid} not found") from exc
    except PermissionError as exc:
        res = SafeRunner.run(["kill", f"-{sig}", str(pid)])
        if res.returncode == 0:
            _proc_cache.clear()
            return True
        raise ConfigError(f"Permission denied to terminate PID {pid}") from exc


def get_performance_data() -> dict[str, Any]:
    """Gather real-time CPU, RAM and GPU telemetry for Task Manager performance tab."""
    cpu = _cpu_percent()
    mem = _memory()
    gpu = _gpu()
    return {
        "cpu_percent": cpu if cpu is not None else 0.0,
        "cpu_model": _cpu_model(),
        "cpu_temp": _cpu_temperature(),
        "memory_used_mb": mem.get("used_mb", 0) if mem else 0,
        "memory_total_mb": mem.get("total_mb", 0) if mem else 0,
        "memory_percent": (mem.get("percent") or 0.0) if mem else 0.0,
        "gpu": gpu or {"vendor": "Integrated", "model": "Generic GPU", "driver": "Mesa", "usagePercent": 0},
    }


def get_startup_items() -> list[dict[str, Any]]:
    """Scan user and system autostart entries."""
    items: list[dict[str, Any]] = []
    autostart_dirs = [
        _user_autostart_dir(),
        _SYSTEM_AUTOSTART_DIR,
    ]
    seen_names = set()
    for d in autostart_dirs:
        if not d.exists():
            continue
        for f in d.glob("*.desktop"):
            if f.name in seen_names:
                continue
            seen_names.add(f.name)
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
                name = f.stem
                comment = ""
                hidden = False
                for line in text.splitlines():
                    if line.startswith("Name=") and not name:
                        name = line.split("=", 1)[1].strip()
                    elif line.startswith("Comment="):
                        comment = line.split("=", 1)[1].strip()
                    elif line.startswith("Hidden="):
                        hidden = line.split("=", 1)[1].strip().lower() == "true"
                items.append({
                    "name": name,
                    "file": f.name,
                    "path": str(f),
                    "comment": comment,
                    "enabled": not hidden,
                })
            except OSError:
                continue
    return items


def toggle_startup_item(name: str, enabled: bool) -> bool:
    """Enable or disable an autostart desktop entry inside XDG user autostart."""
    if not isinstance(name, str) or not name.strip() or any(c in name for c in "\0\r\n\\") or ".." in name:
        raise ConfigError(f"Invalid startup item name: {name!r}")
    raw = name.strip()
    user_autostart = _user_autostart_dir()
    if "/" in raw:
        candidate = Path(raw)
        allowed_parents = {
            user_autostart.resolve(strict=False),
            _SYSTEM_AUTOSTART_DIR.resolve(strict=False),
        }
        if candidate.parent.resolve(strict=False) not in allowed_parents:
            raise ConfigError(f"Startup item path outside autostart directories: {name!r}")
        basename = candidate.name
    else:
        basename = raw

    desktop_name = basename if basename.endswith(".desktop") else f"{basename}.desktop"
    if ".." in desktop_name or not _DESKTOP_BASENAME_RE.fullmatch(desktop_name):
        raise ConfigError(f"Invalid desktop entry filename: {desktop_name!r}")

    user_autostart.mkdir(parents=True, exist_ok=True)
    raw_target = user_autostart / desktop_name
    if raw_target.is_symlink():
        raise ConfigError(f"Refusing to modify symlinked startup entry: {desktop_name!r}")
    target = raw_target.resolve()
    if not target.is_relative_to(user_autostart.resolve()):
        raise ConfigError(f"Unsafe startup entry target: {desktop_name!r}")

    if not target.exists():
        system_src = _SYSTEM_AUTOSTART_DIR / desktop_name
        if (
            system_src.exists()
            and not system_src.is_symlink()
            and system_src.resolve().is_relative_to(_SYSTEM_AUTOSTART_DIR.resolve())
        ):
            content = system_src.read_text(encoding="utf-8", errors="replace")
        else:
            content = f"[Desktop Entry]\nType=Application\nName={target.stem}\nExec={target.stem}\n"
    else:
        content = target.read_text(encoding="utf-8", errors="replace")

    lines = [line for line in content.splitlines() if not line.startswith("Hidden=")]
    lines.append(f"Hidden={'false' if enabled else 'true'}")
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def get_user_sessions() -> list[dict[str, Any]]:
    """Get active login sessions via loginctl or who."""
    sessions: list[dict[str, Any]] = []
    res = SafeRunner.run(["loginctl", "list-sessions", "--no-legend"])
    if res.returncode == 0 and res.stdout.strip():
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 3:
                sessions.append({
                    "session_id": parts[0],
                    "uid": parts[1],
                    "user": parts[2],
                    "seat": parts[3] if len(parts) > 3 else "",
                    "tty": parts[4] if len(parts) > 4 else "",
                })
    if not sessions:
        user = getpass.getuser()
        sessions.append({
            "session_id": "1",
            "uid": str(os.getuid()) if hasattr(os, "getuid") else "1000",
            "user": user,
            "seat": "seat0",
            "tty": os.environ.get("XDG_VTNR", "tty1"),
        })
    return sessions


def get_process_details(limit: int = 100) -> list[dict[str, Any]]:
    """Detailed process listing with PID, user, memory, status and full command."""
    return get_processes(sort_by="cpu", limit=limit)


def get_services() -> list[dict[str, Any]]:
    """List managed user systemd services."""
    services: list[dict[str, Any]] = []
    res = SafeRunner.run(["systemctl", "--user", "list-units", "--type=service", "--no-legend"])
    if res.returncode == 0:
        for line in res.stdout.splitlines():
            parts = line.split(None, 4)
            if len(parts) >= 4:
                unit = parts[0]
                load = parts[1]
                active = parts[2]
                sub = parts[3]
                desc = parts[4] if len(parts) > 4 else ""
                services.append({
                    "unit": unit,
                    "load": load,
                    "active": active,
                    "sub": sub,
                    "description": desc,
                    "running": active == "active" and sub == "running",
                })
    return services


def control_service(unit: str, action: str) -> bool:
    """Start, stop, restart or reload a user systemd service."""
    if action not in ("start", "stop", "restart", "reload"):
        raise ConfigError(f"Invalid service action: {action}")
    if not re.match(r"^[a-zA-Z0-9_\-\.@]+$", unit):
        raise ConfigError(f"Invalid service unit name: {unit}")
    res = SafeRunner.run(["systemctl", "--user", action, unit])
    if res.returncode != 0:
        raise ConfigError(f"Failed to {action} {unit}: {res.stderr.strip()}")
    return True
