"""Master daemon orchestrating IPC server, system services, and compositor streams."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

from ..adapters import GenericWlrootsAdapter, HyprlandAdapter, get_compositor_adapter
from ..contracts.base import ShellEventEnvelope
from ..services.audio_service import AudioService
from ..services.clipboard_service import ClipboardService
from ..services.dev_toolbox import DevToolboxService
from ..services.game_mode import GameModeService
from ..services.memory_service import MemoryService
from ..services.metrics_service import MetricsService
from ..services.network_service import NetworkService
from ..services.phone_service import PhoneService
from ..services.power_service import PowerService
from ..services.privacy_service import PrivacyService
from ..services.security_service import SecurityService
from ..services.snapshot_service import SnapshotService
from ..services.storage_service import StorageService
from ..services.game_watcher import GameWatcher
from ..services.wellbeing import WellbeingTracker
from .daemon_routes import _extract_app_class, register_extended_routes
from .ipc_server import IPCServer
from .service import ServiceRegistry
from .state import Paths

logger = logging.getLogger(__name__)


class PolyShellDaemon:
    """Core long-running supervisor for desktop shell services and event distribution."""

    def __init__(self, socket_path: Path | None = None, registry: ServiceRegistry | None = None):
        self.socket_path = socket_path
        self.ipc_server = IPCServer(socket_path=socket_path)
        self.registry = registry if registry is not None else ServiceRegistry()
        self._running = False
        self._stop_event = threading.Event()
        self._event_thread: threading.Thread | None = None

        # Setup standard domain services
        self.audio_service = AudioService()
        self.network_service = NetworkService()
        self.power_service = PowerService()
        self.metrics_service = MetricsService()
        self.clipboard_service = ClipboardService()
        self.gamemode_service = GameModeService()
        self.game_watcher = GameWatcher(self.gamemode_service, Paths.current(), ipc_server=self.ipc_server)
        self.memory_service = MemoryService()
        self.phone_service = PhoneService()
        self.security_service = SecurityService(socket_path=socket_path)
        self.storage_service = StorageService()
        self.dev_toolbox_service = DevToolboxService()
        self.snapshot_service = SnapshotService()
        self.privacy_service = PrivacyService()
        self.wellbeing_tracker = WellbeingTracker(Paths.current())

        self.registry.register(self.audio_service)
        self.registry.register(self.network_service)
        self.registry.register(self.power_service)
        self.registry.register(self.metrics_service)
        self.registry.register(self.clipboard_service)
        self.registry.register(self.gamemode_service)
        self.registry.register(self.memory_service)
        self.registry.register(self.phone_service)
        self.registry.register(self.security_service)
        self.registry.register(self.storage_service)
        self.registry.register(self.dev_toolbox_service)
        self.registry.register(self.snapshot_service)
        self.registry.register(self.privacy_service)

        self._setup_ipc_handlers()

    def _setup_ipc_handlers(self) -> None:
        """Register RPC routes on the IPC server."""
        # Compositor endpoints (zero-fork queries routed through active compositor adapter)
        self.ipc_server.register_handler("compositor.workspaces", lambda _p: get_compositor_adapter().get_workspaces())
        self.ipc_server.register_handler("compositor.clients", lambda _p: get_compositor_adapter().get_clients())
        self.ipc_server.register_handler("compositor.monitors", lambda _p: get_compositor_adapter().get_monitors())
        self.ipc_server.register_handler(
            "compositor.dispatch",
            lambda p: get_compositor_adapter().dispatch(p.get("dispatcher", ""), p.get("arg", "")),
        )

        # Audio endpoints
        self.ipc_server.register_handler("audio.state", lambda _p: self.audio_service.get_state().to_dict())
        self.ipc_server.register_handler(
            "audio.set_volume",
            lambda p: self.audio_service.set_volume(int(p.get("percent", 50))),
        )
        self.ipc_server.register_handler("audio.toggle_mute", lambda _p: self.audio_service.toggle_mute())

        # Network endpoints
        self.ipc_server.register_handler("network.state", lambda _p: self.network_service.get_state().to_dict())
        self.ipc_server.register_handler(
            "network.set_wifi",
            lambda p: self.network_service.set_wifi(bool(p.get("enabled", True))),
        )

        # Power endpoints
        self.ipc_server.register_handler("power.state", lambda _p: self.power_service.get_state().to_dict())
        self.ipc_server.register_handler("power.toggle_caffeine", lambda _p: self.power_service.toggle_caffeine())

        # Metrics endpoints
        self.ipc_server.register_handler("metrics.snapshot", lambda _p: self.metrics_service.get_snapshot())

        # Clipboard endpoints
        self.ipc_server.register_handler("clipboard.state", lambda _p: self.clipboard_service.get_state().to_dict())
        self.ipc_server.register_handler("clipboard.items", lambda _p: self.clipboard_service.get_items())
        self.ipc_server.register_handler(
            "clipboard.action",
            lambda p: self.clipboard_service.perform_action(str(p.get("action", "")), str(p.get("id", ""))),
        )

        # Process / Running Apps endpoints (zero python interpreter spawn)
        try:
            from ..system.running_apps import snapshot as proc_snapshot
            from ..system.running_apps import terminate as proc_terminate
            self.ipc_server.register_handler("apps.snapshot", lambda p: proc_snapshot(p.get("windows", [])))
            self.ipc_server.register_handler(
                "apps.signal",
                lambda p: proc_terminate(int(p.get("pid", 0)), int(p.get("start_ticks", 0)), str(p.get("sig", "TERM"))),
            )
        except ImportError:
            pass

        # Game Mode endpoints
        self.ipc_server.register_handler("gamemode.state", lambda _p: self.gamemode_service.get_state().to_dict())
        self.ipc_server.register_handler("gamemode.enable", lambda p: self.gamemode_service.enable(p.get("game")))
        self.ipc_server.register_handler("gamemode.disable", lambda _p: self.gamemode_service.disable())
        self.ipc_server.register_handler("gamemode.toggle", lambda p: self.gamemode_service.toggle(p.get("game")))
        self.ipc_server.register_handler("gamemode.hoyo", lambda p: self.gamemode_service.get_hoyoverse_preset(p.get("game", "zzz")))

        # Phone Ecosystem endpoints
        self.ipc_server.register_handler("phone.state", lambda _p: self.phone_service.get_state().to_dict())
        self.ipc_server.register_handler("phone.devices", lambda _p: [d.to_dict() for d in self.phone_service.get_devices()])
        self.ipc_server.register_handler("phone.ring", lambda p: self.phone_service.ring_device(p.get("device_id")))
        self.ipc_server.register_handler("phone.ping", lambda p: self.phone_service.send_ping(p.get("device_id"), p.get("message", "ALPORA Ping")))
        self.ipc_server.register_handler("phone.share_clipboard", lambda p: self.phone_service.share_clipboard(p.get("text"), p.get("device_id")))
        self.ipc_server.register_handler("phone.send_file", lambda p: self.phone_service.send_file(p.get("file_path", ""), p.get("device_id")))

        # Security & Hardening endpoints
        self.ipc_server.register_handler("security.audit", lambda _p: self.security_service.audit().to_dict())
        self.ipc_server.register_handler("security.hardening", lambda _p: self.security_service.get_hardening_commands())

        # Storage Guard & CleanGuard endpoints
        self.ipc_server.register_handler("storage.overview", lambda _p: self.storage_service.get_overview().to_dict())
        self.ipc_server.register_handler("storage.clean", lambda p: self.storage_service.clean(p.get("targets")).to_dict())
        self.ipc_server.register_handler(
            "storage.move",
            lambda p: self.storage_service.move_directory_library(p.get("source", ""), p.get("target", "")),
        )

        # Developer CLI Hub endpoints
        self.ipc_server.register_handler("dev.status", lambda _p: self.dev_toolbox_service.get_status().to_dict())
        self.ipc_server.register_handler("dev.install", lambda p: self.dev_toolbox_service.install_tool(p.get("tool", "")))
        self.ipc_server.register_handler("dev.remove", lambda p: self.dev_toolbox_service.remove_tool(p.get("tool", "")))
        self.ipc_server.register_handler("dev.doctor", lambda _p: self.dev_toolbox_service.doctor())

        # Snapshot & Instant Recovery endpoints
        self.ipc_server.register_handler("snapshot.list", lambda p: self.snapshot_service.list_snapshots(p.get("config", "root")).to_dict())
        self.ipc_server.register_handler("snapshot.create", lambda p: self.snapshot_service.create_snapshot(p.get("description", "Manual Backup")))

        # Application Privacy & Sandboxing endpoints
        self.ipc_server.register_handler("privacy.audit", lambda _p: self.privacy_service.audit().to_dict())
        self.ipc_server.register_handler("privacy.isolate", lambda p: self.privacy_service.isolate_app(p.get("app", "")))
        self.ipc_server.register_handler(
            "privacy.set_permission",
            lambda p: self.privacy_service.set_permission(p.get("app", ""), p.get("permission", ""), bool(p.get("allowed", True))),
        )

        # System health and status
        self.ipc_server.register_handler("system.health", lambda _p: self.registry.health_report())
        self.ipc_server.register_handler(
            "system.status",
            lambda _p: {
                "running": self._running,
                "clients": self.ipc_server.client_count,
                "services": list(self.registry.all().keys()),
                "timestamp": time.time(),
            },
        )

        # Window & Cascade endpoints
        try:
            from ..services.window_service import (
                cascade_floating_windows,
                toggle_floating_smart,
            )
            self.ipc_server.register_handler("window.cascade", lambda _p: {"cascaded": cascade_floating_windows()})
            self.ipc_server.register_handler("window.float_toggle", lambda _p: {"toggled": toggle_floating_smart()})
        except ImportError:
            pass

        # Desktop Quick Settings controls & status (zero-fork adapter)
        try:
            from ..system.desktop import control as desktop_control
            from ..system.desktop import status as desktop_status
            from .state import Paths

            def _handle_desktop_control(p: dict[str, Any]) -> Any:
                action = str(p.get("action", "status"))
                res = desktop_control(Paths.current(), action, p.get("value"))
                if action != "status":
                    self.ipc_server.broadcast(ShellEventEnvelope(domain="desktop", event="desktop.updated", data=res if isinstance(res, dict) else {}))
                return res

            self.ipc_server.register_handler("desktop.control", _handle_desktop_control)
            self.ipc_server.register_handler(
                "desktop.status",
                lambda _p: desktop_status(Paths.current()),
            )
        except ImportError:
            pass

        # Widgets Weather endpoint (zero-fork weather query)
        try:
            from ..system.widgets import weather as get_weather
            from .state import Paths
            self.ipc_server.register_handler(
                "widgets.weather",
                lambda _p: get_weather(Paths.current()),
            )
        except ImportError:
            pass

        # Organizer / Day planner endpoints (zero-fork calendar, tasks, notes)
        try:
            from ..services.organizer import organizer
            from .state import Paths

            def _handle_organizer_request(p: dict[str, Any]) -> Any:
                action = str(p.get("action", "get"))
                res = organizer(Paths.current(), action, p.get("payload"), ipc=True)
                if action != "get":
                    self.ipc_server.broadcast(ShellEventEnvelope(domain="organizer", event="organizer.updated", data=res if isinstance(res, dict) else {}))
                return res

            self.ipc_server.register_handler("organizer.request", _handle_organizer_request)
        except ImportError:
            pass

        # Timeline endpoints (zero-fork theme timeline)
        try:
            from ..theming.timeline import timeline_control
            from .state import Paths

            def _handle_timeline_set(p: dict[str, Any]) -> Any:
                res = timeline_control(Paths.current(), "set", p.get("payload", {}))
                self.ipc_server.broadcast(ShellEventEnvelope(domain="timeline", event="timeline.updated", data=res if isinstance(res, dict) else {}))
                return res

            self.ipc_server.register_handler(
                "timeline.get",
                lambda _p: timeline_control(Paths.current(), "get", {}),
            )
            self.ipc_server.register_handler("timeline.set", _handle_timeline_set)
        except ImportError:
            pass

        # Arcade high-scores
        try:
            from ..services.arcade_service import get_arcade_data, record_score
            from .state import Paths

            def _handle_arcade_record(p: dict[str, Any]) -> dict[str, Any]:
                game = str(p.get("game", ""))
                is_new, high_score = record_score(Paths.current(), game, int(p.get("score", 0)))
                res: dict[str, Any] = {
                    "game": game,
                    "is_new_high_score": is_new,
                    "high_score": high_score,
                }
                self.ipc_server.broadcast(
                    ShellEventEnvelope(domain="arcade", event="arcade.updated", data=res)
                )
                return res

            self.ipc_server.register_handler("arcade.scores", lambda _p: get_arcade_data(Paths.current()))
            self.ipc_server.register_handler("arcade.record", _handle_arcade_record)
        except ImportError:
            pass

        # Notification Center & History endpoints
        try:
            from .notification_history import NotificationHistory
            from .state import Paths
            self.notification_history = NotificationHistory(
                storage_path=Paths.current().state / "notification-history.json",
                ipc_server=self.ipc_server,
            )
            self.notification_history.register_ipc_handlers(self.ipc_server)
        except Exception as exc:
            logger.debug("NotificationHistory initialization skipped: %s", exc)

        # Bluetooth management endpoints
        try:
            from ..services.bluetooth_service import BluetoothService

            self.ipc_server.register_handler("bluetooth.status", lambda _p: BluetoothService.get_status())
            self.ipc_server.register_handler("bluetooth.devices", lambda _p: BluetoothService.list_devices())
            self.ipc_server.register_handler(
                "bluetooth.scan",
                lambda p: BluetoothService.scan_async(bool(p.get("enable", True)), ipc_server=self.ipc_server),
            )
            self.ipc_server.register_handler(
                "bluetooth.pair",
                lambda p: BluetoothService.pair_async(str(p.get("mac", "")), p.get("pin"), ipc_server=self.ipc_server),
            )
            self.ipc_server.register_handler("bluetooth.trust", lambda p: BluetoothService.trust(str(p.get("mac", ""))))
            self.ipc_server.register_handler("bluetooth.connect", lambda p: BluetoothService.connect(str(p.get("mac", ""))))
            self.ipc_server.register_handler("bluetooth.disconnect", lambda p: BluetoothService.disconnect(str(p.get("mac", ""))))
        except Exception as exc:
            logger.debug("BluetoothService initialization skipped: %s", exc)

        register_extended_routes(self, self.ipc_server)

    def start(self) -> None:
        """Start all services, IPC server, and compositor event watcher."""
        if self._running:
            return
        self._running = True
        self._stop_event.clear()

        for service in self.registry.all().values():
            service.start()

        self.ipc_server.start()

        self._event_thread = threading.Thread(
            target=self._hyprland_event_loop,
            name="Hyprland-Socket2-Watcher",
            daemon=True,
        )
        self._event_thread.start()
        self._game_watcher_thread = threading.Thread(
            target=lambda: self.game_watcher.run_loop(self._stop_event.wait, lambda: self._running),
            name="Auto-GameMode-Watcher",
            daemon=True,
        )
        self._game_watcher_thread.start()
        logger.info("PolyShellDaemon initialized and running")

    def stop(self) -> None:
        """Gracefully terminate daemon and all child workers."""
        if not self._running:
            return
        self._running = False
        self._stop_event.set()

        if self._event_thread and self._event_thread.is_alive():
            self._event_thread.join(timeout=2.0)
        if hasattr(self, "_game_watcher_thread") and self._game_watcher_thread.is_alive():
            self._game_watcher_thread.join(timeout=2.0)

        self.ipc_server.stop()

        self.registry.shutdown_all()

        logger.info("PolyShellDaemon stopped")

    def _handle_compositor_event(self, event_name: str, event_data: str) -> None:
        app_class = _extract_app_class(event_name, event_data)
        if app_class:
            self.wellbeing_tracker.record_switch(app_class)
        envelope = ShellEventEnvelope(
            domain="compositor",
            event=event_name,
            data={"raw": event_data},
        )
        self.ipc_server.broadcast(envelope)

    def _hyprland_event_loop(self) -> None:
        """Watch active compositor stream (Hyprland Socket2, Sway IPC, or Niri event-stream)."""
        backoff = 0.5
        while self._running:
            adapter = get_compositor_adapter()
            if adapter is HyprlandAdapter and HyprlandAdapter.is_available():
                stream = HyprlandAdapter.stream_events(stop_check=lambda: not self._running)
            elif GenericWlrootsAdapter.is_available():
                stream = GenericWlrootsAdapter.stream_events(stop_check=lambda: not self._running)
            else:
                self._stop_event.wait(1.0)
                continue

            try:
                for event_name, event_data in stream:
                    if not self._running:
                        break
                    backoff = 0.5  # Reset backoff on successful event stream
                    self._handle_compositor_event(event_name, event_data)
            except Exception as exc:
                logger.debug("Compositor event stream disconnected: %s", exc)

            if not self._running:
                break

            self._stop_event.wait(backoff)
            backoff = min(backoff * 1.5, 5.0)  # Exponential backoff up to 5s

