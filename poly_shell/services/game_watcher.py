"""Automatic Game Mode watcher driven by running game process detection."""
from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..contracts.base import ShellEventEnvelope
from ..core.state import Paths, atomic_json, read_object
from .game_mode import KNOWN_GAME_PATTERNS, GameModeService

logger = logging.getLogger(__name__)


class GameWatcher:
    """Monitors running processes for KNOWN_GAME_PATTERNS and manages auto Game Mode."""

    def __init__(
        self,
        gamemode_service: GameModeService,
        paths: Paths | None = None,
        ipc_server: Any = None,
    ):
        self.gamemode_service = gamemode_service
        self.paths = paths or Paths.current()
        self.ipc_server = ipc_server
        self._auto_owned = False
        self._active_game = ""
        self._enabled = self._load_enabled()

    def _config_path(self) -> Path:
        return self.paths.state / "gamemode_auto.json"

    def _load_enabled(self) -> bool:
        path = self._config_path()
        if not path.exists():
            return True
        try:
            data = read_object(path)
            return bool(data.get("enabled", True))
        except Exception:
            return True

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        self._enabled = bool(enabled)
        try:
            self.paths.state.mkdir(parents=True, exist_ok=True)
            atomic_json(self._config_path(), {"enabled": self._enabled})
        except OSError as exc:
            logger.warning("Failed persisting gamemode_auto setting: %s", exc)
        if not self._enabled and self._auto_owned:
            self.gamemode_service.disable()
            self._auto_owned = False
            self._active_game = ""
            self._broadcast(False, "")
        return self.get_status()

    def get_status(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "auto_owned": self._auto_owned,
            "active_game": self._active_game,
            "game_mode_active": self.gamemode_service.get_state().enabled,
        }

    def detect_running_game(self, proc_root: Path = Path("/proc")) -> str | None:
        """Scan /proc entries for known game executables or launchers."""
        if not proc_root.exists():
            return None
        try:
            for entry in proc_root.iterdir():
                if not entry.name.isdigit():
                    continue
                comm_path = entry / "comm"
                cmdline_path = entry / "cmdline"
                text_parts = []
                try:
                    if comm_path.exists():
                        text_parts.append(comm_path.read_text(encoding="utf-8", errors="ignore").strip().lower())
                    if cmdline_path.exists():
                        raw_cmd = cmdline_path.read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="ignore")
                        text_parts.append(raw_cmd.lower())
                except OSError:
                    continue
                haystack = " ".join(text_parts)
                for pattern in KNOWN_GAME_PATTERNS:
                    if pattern in haystack:
                        return pattern
        except OSError:
            pass
        return None

    def _broadcast(self, active: bool, game: str) -> None:
        if not self.ipc_server or not getattr(self.ipc_server, "is_running", False):
            return
        try:
            self.ipc_server.broadcast(
                ShellEventEnvelope(
                    domain="gamemode",
                    event="gamemode.updated",
                    data={"active": active, "auto": True, "game": game},
                )
            )
        except Exception:
            pass

    def poll_once(self, proc_root: Path = Path("/proc")) -> bool:
        """Evaluate running games once; returns True if Game Mode state transitioned."""
        if not self._enabled:
            return False

        matched = self.detect_running_game(proc_root=proc_root)
        is_active = self.gamemode_service.get_state().enabled

        if matched and not is_active:
            if self.gamemode_service.enable(matched):
                self._auto_owned = True
                self._active_game = matched
                self._broadcast(True, matched)
                return True
        elif not matched and self._auto_owned and is_active:
            self.gamemode_service.disable()
            self._auto_owned = False
            self._active_game = ""
            self._broadcast(False, "")
            return True
        return False

    def run_loop(self, stop_wait: Callable[[float], bool], is_running: Callable[[], bool]) -> None:
        """Background loop polling at a gentle 5-second cadence."""
        while is_running():
            try:
                self.poll_once()
            except Exception as exc:
                logger.debug("GameWatcher poll failed: %s", exc)
            if stop_wait(5.0):
                break
