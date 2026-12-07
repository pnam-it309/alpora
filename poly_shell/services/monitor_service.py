"""Monitor layout management and persistence service for Hyprland, Sway, and Niri."""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from ..adapters import GenericWlrootsAdapter, HyprlandAdapter, get_compositor_adapter
from ..adapters.base import SafeRunner
from ..core.state import ConfigError, Paths, atomic_json

logger = logging.getLogger(__name__)

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def validate_monitor_spec(m: dict[str, Any]) -> dict[str, Any]:
    """Validate and sanitize a single monitor specification."""
    if not isinstance(m, dict):
        raise ConfigError("Monitor spec must be a dictionary")
    name = str(m.get("name", "")).strip()
    if not name or not SAFE_NAME_RE.match(name):
        raise ConfigError(f"Invalid monitor name: {name}")

    try:
        width = int(m.get("width", 1920))
        height = int(m.get("height", 1080))
        if width <= 0 or height <= 0 or width > 16384 or height > 16384:
            raise ValueError()
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"Invalid resolution for monitor {name}") from exc

    try:
        raw_hz = m.get("refreshRate", m.get("refresh_rate", 60.0))
        refresh_rate = round(float(raw_hz), 2)
        if refresh_rate <= 0 or refresh_rate > 500:
            raise ValueError()
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"Invalid refresh rate for monitor {name}") from exc

    try:
        x = int(m.get("x", 0))
        y = int(m.get("y", 0))
        if abs(x) > 65536 or abs(y) > 65536:
            raise ValueError()
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"Invalid position for monitor {name}") from exc

    try:
        scale = round(float(m.get("scale", 1.0)), 2)
        if scale < 0.25 or scale > 5.0:
            raise ValueError()
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"Invalid scale for monitor {name}") from exc

    disabled = bool(m.get("disabled", False))
    return {
        "name": name,
        "width": width,
        "height": height,
        "refresh_rate": refresh_rate,
        "x": x,
        "y": y,
        "scale": scale,
        "disabled": disabled,
    }


class MonitorService:
    """Service to arrange, apply, and persist multi-monitor configurations."""

    def __init__(self, paths: Paths | None = None):
        self.paths = paths or Paths.current()

    def apply_and_persist(self, monitors: list[dict[str, Any]]) -> dict[str, Any]:
        """Apply monitor layout dynamically via active compositor and persist to config files."""
        if not isinstance(monitors, list) or not monitors:
            raise ConfigError("Monitors list cannot be empty")

        validated = [validate_monitor_spec(m) for m in monitors]
        commands_run: list[str] = []
        adapter = get_compositor_adapter()

        if adapter is HyprlandAdapter:
            # 1. Apply to running Hyprland compositor
            for m in validated:
                if m["disabled"]:
                    arg = f"{m['name']},disable"
                else:
                    arg = f"{m['name']},{m['width']}x{m['height']}@{m['refresh_rate']},{m['x']}x{m['y']},{m['scale']}"
                cmd = ["hyprctl", "keyword", "monitor", arg]
                SafeRunner.run(cmd, timeout=3.0)
                commands_run.append(f"hyprctl keyword monitor {arg}")

            # 1b. Apply workspace affinity if multiple active monitors exist
            active_monitors = [m for m in validated if not m["disabled"]]
            if len(active_monitors) >= 2:
                ws_commands = self.apply_workspace_rules(active_monitors)
                commands_run.extend(ws_commands)

            # 2. Persist to Hyprland files
            persisted_files = self.persist_configs(validated)
        else:
            commands_run = GenericWlrootsAdapter.apply_monitor_layout(validated)
            persisted_files = self._persist_wlroots_configs(validated)

        return {
            "success": True,
            "applied_count": len(validated),
            "commands": commands_run,
            "persisted_files": persisted_files,
            "message": f"Successfully applied and persisted {len(validated)} display(s).",
        }

    def _persist_wlroots_configs(self, monitors: list[dict[str, Any]]) -> list[str]:
        """Persist monitor layout for non-Hyprland wlroots sessions (Sway/Niri)."""
        persisted: list[str] = []
        state_out = self.paths.state / "monitors.json"
        try:
            self.paths.state.mkdir(parents=True, exist_ok=True)
            atomic_json(state_out, {"monitors": monitors})
            persisted.append(str(state_out))
        except OSError as exc:
            logger.warning("Failed to write %s: %s", state_out, exc)

        if os.environ.get("SWAYSOCK") or "sway" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower():
            sway_dir = self.paths.config.parent / "sway" / "config.d"
            sway_out = sway_dir / "99-alpora-outputs.conf"
            try:
                sway_dir.mkdir(parents=True, exist_ok=True)
                lines = ["# ALPORA Monitor Configuration (Auto-generated)\n"]
                for m in monitors:
                    if m["disabled"]:
                        lines.append(f"output {m['name']} disable\n")
                    else:
                        lines.append(
                            f"output {m['name']} mode {m['width']}x{m['height']}@{m['refresh_rate']}Hz "
                            f"pos {m['x']} {m['y']} scale {m['scale']}\n"
                        )
                sway_out.write_text("".join(lines), encoding="utf-8")
                persisted.append(str(sway_out))
            except OSError as exc:
                logger.warning("Failed to write %s: %s", sway_out, exc)

        if os.environ.get("NIRI_SOCKET") or "niri" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower():
            niri_dir = self.paths.config.parent / "niri"
            niri_out = niri_dir / "outputs.kdl"
            try:
                niri_dir.mkdir(parents=True, exist_ok=True)
                lines = ["// ALPORA Monitor Configuration (Auto-generated)\n"]
                for m in monitors:
                    if m["disabled"]:
                        lines.append(f'output "{m["name"]}" {{\n    off\n}}\n')
                    else:
                        lines.append(
                            f'output "{m["name"]}" {{\n'
                            f'    mode "{m["width"]}x{m["height"]}@{m["refresh_rate"]}"\n'
                            f"    scale {m['scale']}\n"
                            f"    position x={m['x']} y={m['y']}\n"
                            f"}}\n"
                        )
                niri_out.write_text("".join(lines), encoding="utf-8")
                persisted.append(str(niri_out))
            except OSError as exc:
                logger.warning("Failed to write %s: %s", niri_out, exc)
        return persisted

    def apply_workspace_rules(self, active_monitors: list[dict[str, Any]]) -> list[str]:
        """Apply workspace to monitor bindings for multi-monitor setups."""
        commands: list[str] = []
        if len(active_monitors) < 2:
            return commands
        m1 = active_monitors[0]["name"]
        m2 = active_monitors[1]["name"]

        for ws in range(1, 6):
            SafeRunner.run(["hyprctl", "keyword", "workspace", f"{ws},monitor:{m1}"], timeout=2.0)
            commands.append(f"hyprctl keyword workspace {ws},monitor:{m1}")

        for ws in range(6, 11):
            SafeRunner.run(["hyprctl", "keyword", "workspace", f"{ws},monitor:{m2}"], timeout=2.0)
            commands.append(f"hyprctl keyword workspace {ws},monitor:{m2}")

        return commands

    def persist_configs(self, monitors: list[dict[str, Any]]) -> list[str]:
        """Write monitor configurations to XDG-neutral Hyprland config files."""
        persisted: list[str] = []
        xdg_config = self.paths.config.parent

        # A. <XDG_CONFIG_HOME>/hypr/config/monitors.lua
        lua_target = xdg_config / "hypr" / "config" / "monitors.lua"
        try:
            lua_target.parent.mkdir(parents=True, exist_ok=True)
            lua_lines = ["-- ALPORA Monitor Configuration (Auto-generated)\n"]
            for m in monitors:
                if m["disabled"]:
                    lua_lines.append(f'hl.monitor({{ output = "{m["name"]}", mode = "disable" }})\n')
                else:
                    lua_lines.append(
                        f"hl.monitor({{\n"
                        f'  output = "{m["name"]}",\n'
                        f'  mode = "{m["width"]}x{m["height"]}@{m["refresh_rate"]}Hz",\n'
                        f'  position = "{m["x"]}x{m["y"]}",\n'
                        f"  scale = {m['scale']},\n"
                        f"}})\n"
                    )
            lua_target.write_text("".join(lua_lines), encoding="utf-8")
            persisted.append(str(lua_target))
        except OSError as exc:
            logger.warning("Failed to write monitors.lua: %s", exc)

        # B. <XDG_CONFIG_HOME>/hypr/hyprland.conf (only if present in user's XDG config)
        conf_targets = [
            xdg_config / "hypr" / "hyprland.conf",
        ]
        conf_monitor_lines = []
        for m in monitors:
            if m["disabled"]:
                conf_monitor_lines.append(f"monitor = {m['name']}, disable\n")
            else:
                conf_monitor_lines.append(
                    f"monitor = {m['name']}, {m['width']}x{m['height']}@{m['refresh_rate']}, {m['x']}x{m['y']}, {m['scale']}\n"
                )

        for conf_file in conf_targets:
            if conf_file.exists():
                try:
                    content = conf_file.read_text(encoding="utf-8")
                    # Replace existing monitor lines or append if none
                    lines = content.splitlines(keepends=True)
                    new_lines = []
                    inserted = False
                    for line in lines:
                        if line.strip().startswith("monitor = ") or line.strip().startswith("monitor="):
                            if not inserted:
                                new_lines.extend(conf_monitor_lines)
                                inserted = True
                        else:
                            new_lines.append(line)
                    if not inserted:
                        new_lines.append("\n# ALPORA Display Configuration\n")
                        new_lines.extend(conf_monitor_lines)
                    conf_file.write_text("".join(new_lines), encoding="utf-8")
                    persisted.append(str(conf_file))
                except OSError as exc:
                    logger.warning("Failed to update %s: %s", conf_file, exc)

        return persisted
