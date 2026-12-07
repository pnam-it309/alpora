"""Extended IPC route registrations for PolyShellDaemon.

Keeps daemon.py compact while wiring Memory, Snapshot delete, Wellbeing,
FileInspector, TaskManager, Monitors, Rice, and Widget SDK RPCs.
"""
from __future__ import annotations

import logging
from typing import Any

from ..services.file_inspector import FileInspectorService
from ..services.monitor_service import MonitorService
from ..services.wellbeing import WellbeingTracker
from .state import ConfigError, Paths

logger = logging.getLogger(__name__)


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
    if event_name in ("window_focus", "workspace_focus", "niri_window_focus"):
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

    # File Inspector endpoint
    ipc_server.register_handler(
        "files.inspect",
        lambda p: FileInspectorService.inspect(
            str(p.get("path", "")),
            bool(p.get("compute_hashes", True)),
        ),
    )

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

        out = export_rice(
            Paths.current(),
            str(p.get("output", "my-desktop.alpora-rice")),
            name=str(p.get("name", "ALPORA Rice")),
            author=str(p.get("author", "ALPORA User")),
            description=str(p.get("description", "ALPORA Desktop Rice")),
        )
        return {"success": True, "path": str(out)}

    def _rice_import(p: dict[str, Any]) -> dict[str, Any]:
        from .rice_package import import_rice

        res = import_rice(Paths.current(), str(p.get("file", "")), apply=bool(p.get("apply", True)))
        return {"success": True, **res}

    ipc_server.register_handler("rice.export", _rice_export)
    ipc_server.register_handler("rice.import", _rice_import)

    # Widget SDK endpoints
    def _widget_manager():
        from .widget_manager import WidgetManager

        return WidgetManager(user_dir=Paths.current().config / "widgets")

    ipc_server.register_handler("widget.list", lambda _p: _widget_manager().scan_widgets(include_invalid=False))
    ipc_server.register_handler(
        "widget.install",
        lambda p: {"success": True, "widget": _widget_manager().install_widget(str(p.get("path", "")), force=bool(p.get("force", False)))},
    )
    ipc_server.register_handler(
        "widget.remove",
        lambda p: {"success": True, "removed": _widget_manager().remove_widget(str(p.get("id", "")))},
    )
    ipc_server.register_handler(
        "widget.create",
        lambda p: {"success": True, "path": str(_widget_manager().create_widget(str(p.get("id", "")), name=str(p.get("name", ""))))},
    )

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
