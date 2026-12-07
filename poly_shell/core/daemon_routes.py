"""Extended IPC route registrations for PolyShellDaemon.

Keeps daemon.py compact while wiring Memory, Snapshot delete, Wellbeing,
FileInspector, TaskManager, Monitors, Rice, and Widget SDK RPCs.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from ..contracts.base import ShellEventEnvelope
from ..services.file_inspector import FileInspectorService
from ..services.monitor_service import MonitorService
from ..services.wellbeing import WellbeingTracker
from .state import ConfigError, Paths

logger = logging.getLogger(__name__)
_BLOCKED_SYSTEM_PREFIXES = (
    "/etc",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/var",
    "/root",
    "/run",
)


def _allowed_ipc_user_roots(paths: Paths) -> list[Path]:
    roots = [
        Path.home().resolve(),
        paths.config.resolve(),
        paths.state.resolve(),
    ]
    for env_key in ("XDG_DATA_HOME", "XDG_DOCUMENTS_DIR", "XDG_DOWNLOAD_DIR", "XDG_PICTURES_DIR"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            roots.append(Path(raw).expanduser().resolve())
    return roots


def _validate_ipc_user_path(raw_path: str, paths: Paths, *, default_base: Path | None = None) -> Path:
    if not isinstance(raw_path, str) or not raw_path.strip() or any(c in raw_path for c in "\x00\r\n"):
        raise ConfigError("Invalid path")
    cleaned = raw_path.strip()
    candidate = Path(cleaned).expanduser()
    if not candidate.is_absolute() and default_base is not None:
        candidate = default_base / candidate
    if ".." in candidate.parts:
        raise ConfigError(f"Path traversal '..' is not allowed: {raw_path!r}")
    if candidate.is_symlink():
        raise ConfigError(f"Refusing symlinked path over IPC: {raw_path!r}")
    resolved = candidate.resolve(strict=False)
    for prefix in _BLOCKED_SYSTEM_PREFIXES:
        prefix_path = Path(prefix)
        if resolved == prefix_path or resolved.is_relative_to(prefix_path):
            raise ConfigError(f"Refusing system path over IPC: {resolved}")
    allowed = _allowed_ipc_user_roots(paths)
    if not any(resolved == root or resolved.is_relative_to(root) for root in allowed):
        raise ConfigError(f"Path must reside inside user home or XDG directories: {resolved}")
    return resolved


def _broadcast_widget_updated(ipc_server: Any, action: str, data: dict[str, Any]) -> None:
    if not ipc_server or not getattr(ipc_server, "is_running", False):
        return
    try:
        ipc_server.broadcast(
            ShellEventEnvelope(
                domain="widget",
                event="widget.updated",
                data={"action": action, **data},
            )
        )
    except Exception:
        pass


def _handle_tasks_tab(tab: str) -> Any:
    from ..services import task_manager

    dispatch = {
        "processes": task_manager.get_processes,
        "performance": task_manager.get_performance_data,
        "startup": task_manager.get_startup_items,
        "users": task_manager.get_user_sessions,
        "details": task_manager.get_process_details,
        "services": task_manager.get_services,
    }
    fn = dispatch.get(tab)
    return fn() if fn is not None else {}


def _extract_app_class(event_name: str, event_data: str) -> str:
    """Extract focused application identifier from Hyprland/Sway/Niri window focus events."""
    if event_name == "activewindow":
        # Format from Hyprland socket2: "app_class,window_title"
        return event_data.split(",", 1)[0].strip()
    if event_name in ("window_focus", "niri_window_focus"):
        return event_data.strip()
    return ""


def register_extended_routes(daemon: Any, ipc_server: Any) -> None:
    """Register extended domain IPC endpoints on the daemon IPC server."""
    # Memory Shield & zRAM endpoints
    ipc_server.register_handler("memory.status", lambda _p: daemon.memory_service.get_overview().to_dict())
    ipc_server.register_handler("memory.drop", lambda _p: daemon.memory_service.drop_caches())
    ipc_server.register_handler("memory.eco", lambda _p: daemon.memory_service.eco_optimize_workspaces())
    ipc_server.register_handler(
        "memory.zram",
        lambda _p: {
            "zram_config": daemon.memory_service.get_zram_config(),
            "sysctl": daemon.memory_service.get_performance_sysctl(),
        },
    )

    # Snapshot deletion endpoint (in addition to list/create)
    def _snapshot_delete(p: dict[str, Any]) -> dict[str, Any]:
        raw_id = p.get("id", -1)
        if isinstance(raw_id, bool) or not isinstance(raw_id, int):
            try:
                raw_id = int(str(raw_id).strip())
            except ValueError as exc:
                raise ConfigError(f"Invalid snapshot ID: {raw_id!r}") from exc
        return daemon.snapshot_service.delete_snapshot(raw_id, str(p.get("config", "root")))

    ipc_server.register_handler("snapshot.delete", _snapshot_delete)

    # Digital Wellbeing endpoints
    ipc_server.register_handler(
        "wellbeing.summary",
        lambda p: daemon.wellbeing_tracker.get_summary(str(p.get("date", ""))),
    )

    # File Inspector endpoint (bounded walk + IPC containment + 50MB hash cap)
    def _files_inspect(p: dict[str, Any]) -> dict[str, Any]:
        paths = Paths.current()
        safe_path = _validate_ipc_user_path(p.get("path"), paths)
        return FileInspectorService.inspect(
            str(safe_path),
            compute_hashes=bool(p.get("compute_hashes", True)),
            max_depth=6,
            max_items=10000,
            max_hash_bytes=50 * 1024 * 1024,
            allowed_roots=_allowed_ipc_user_roots(paths),
        )

    ipc_server.register_handler("files.inspect", _files_inspect)

    # Monitor layout endpoints
    def _monitor_list(_p: dict[str, Any]) -> list[dict[str, Any]]:
        from ..adapters import get_compositor_adapter

        monitors = get_compositor_adapter().get_monitors()
        return [m.to_dict() if hasattr(m, "to_dict") else dict(m) for m in monitors]

    def _monitor_apply(p: dict[str, Any]) -> dict[str, Any]:
        service = MonitorService(Paths.current())
        return service.apply_and_persist(p.get("monitors", []))

    ipc_server.register_handler("monitor.list", _monitor_list)
    ipc_server.register_handler("monitor.apply", _monitor_apply)

    # Task Manager zero-fork endpoints
    def _tasks_kill(p: dict[str, Any]) -> dict[str, Any]:
        from ..services import task_manager

        pid = int(p.get("pid", 0))
        sig = int(p.get("sig", 15))
        return {"success": bool(task_manager.kill_process(pid, sig=sig)), "pid": pid}

    def _tasks_service(p: dict[str, Any]) -> dict[str, Any]:
        from ..services import task_manager

        unit = str(p.get("unit", ""))
        act = str(p.get("action", ""))
        return {"success": bool(task_manager.control_service(unit, act)), "unit": unit, "action": act}

    def _tasks_startup(p: dict[str, Any]) -> dict[str, Any]:
        from ..services import task_manager

        item = str(p.get("file", ""))
        enabled = bool(p.get("enabled", True))
        return {"success": bool(task_manager.toggle_startup_item(item, enabled)), "item": item, "enabled": enabled}

    ipc_server.register_handler("tasks.tab", lambda p: _handle_tasks_tab(str(p.get("tab", "processes"))))
    ipc_server.register_handler("tasks.kill", _tasks_kill)
    ipc_server.register_handler("tasks.service", _tasks_service)
    ipc_server.register_handler("tasks.startup_toggle", _tasks_startup)

    # Rice package endpoints
    def _rice_export(p: dict[str, Any]) -> dict[str, Any]:
        from .rice_package import export_rice

        paths = Paths.current()
        safe_out = _validate_ipc_user_path(
            p.get("output", "my-desktop.alpora-rice"),
            paths,
            default_base=Path.home(),
        )
        out = export_rice(
            paths,
            safe_out,
            name=str(p.get("name", "ALPORA Rice")),
            author=str(p.get("author", "ALPORA User")),
            description=str(p.get("description", "ALPORA Desktop Rice")),
        )
        return {"success": True, "path": str(out)}

    def _rice_import(p: dict[str, Any]) -> dict[str, Any]:
        from .rice_package import import_rice

        paths = Paths.current()
        safe_file = _validate_ipc_user_path(p.get("file"), paths)
        res = import_rice(paths, safe_file, apply=bool(p.get("apply", True)))
        return {"success": True, **res}

    ipc_server.register_handler("rice.export", _rice_export)
    ipc_server.register_handler("rice.import", _rice_import)

    # Widget SDK endpoints
    def _widget_manager():
        from .widget_manager import WidgetManager

        return WidgetManager(user_dir=Paths.current().config / "widgets")

    def _widget_install(p: dict[str, Any]) -> dict[str, Any]:
        safe_src = _validate_ipc_user_path(p.get("path"), Paths.current())
        widget = _widget_manager().install_widget(safe_src, force=bool(p.get("force", False)))
        _broadcast_widget_updated(ipc_server, "install", {"id": widget.get("id", "")})
        return {"success": True, "widget": widget}

    def _widget_remove(p: dict[str, Any]) -> dict[str, Any]:
        widget_id = str(p.get("id", ""))
        removed = _widget_manager().remove_widget(widget_id)
        _broadcast_widget_updated(ipc_server, "remove", {"id": widget_id})
        return {"success": True, "removed": removed}

    def _widget_create(p: dict[str, Any]) -> dict[str, Any]:
        widget_id = str(p.get("id", ""))
        created_path = str(_widget_manager().create_widget(widget_id, name=str(p.get("name", ""))))
        _broadcast_widget_updated(ipc_server, "create", {"id": widget_id, "path": created_path})
        return {"success": True, "path": created_path}

    ipc_server.register_handler("widget.list", lambda _p: _widget_manager().scan_widgets(include_invalid=False))
    ipc_server.register_handler("widget.install", _widget_install)
    ipc_server.register_handler("widget.remove", _widget_remove)
    ipc_server.register_handler("widget.create", _widget_create)

    # CalDAV configuration & status endpoints
    def _caldav_status(_p: dict[str, Any]) -> dict[str, Any]:
        from ..services.caldav_sync import get_caldav_status

        return get_caldav_status(Paths.current())

    def _caldav_save(p: dict[str, Any]) -> dict[str, Any]:
        from ..services.caldav_sync import save_caldav_config

        return save_caldav_config(
            Paths.current(),
            str(p.get("url", "")),
            str(p.get("username", "")),
            str(p.get("password", "")),
            allow_insecure_http=bool(p.get("allow_insecure_http", False)),
        )

    ipc_server.register_handler("caldav.status", _caldav_status)
    ipc_server.register_handler("caldav.save", _caldav_save)

    # Auto Game Mode watcher endpoints
    def _gamemode_auto(p: dict[str, Any]) -> dict[str, Any]:
        if "enabled" in p:
            return daemon.game_watcher.set_enabled(bool(p.get("enabled")))
        return daemon.game_watcher.get_status()

    ipc_server.register_handler("gamemode.auto", _gamemode_auto)

    # Audio card profile endpoints (Bluetooth A2DP / HSP / PipeWire profiles)
    def _audio_cards(_p: dict[str, Any]) -> dict[str, Any]:
        from ..services.audio_service import AudioService

        return {"cards": AudioService().list_card_profiles()}

    def _audio_set_card_profile(p: dict[str, Any]) -> dict[str, Any]:
        from ..services.audio_service import AudioService

        card = str(p.get("card", "")).strip()
        profile = str(p.get("profile", "")).strip()
        ok = AudioService().set_card_profile(card, profile)
        if not ok:
            raise ConfigError(f"Failed to set profile {profile!r} on audio card {card!r}")
        return {"success": True, "card": card, "profile": profile}

    ipc_server.register_handler("audio.cards", _audio_cards)
    ipc_server.register_handler("audio.set_card_profile", _audio_set_card_profile)


def ensure_wellbeing_tracker(daemon: Any) -> WellbeingTracker:
    """Lazily initialize WellbeingTracker on daemon when needed."""
    if getattr(daemon, "wellbeing_tracker", None) is None:
        daemon.wellbeing_tracker = WellbeingTracker(Paths.current())
    return daemon.wellbeing_tracker
