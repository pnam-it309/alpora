"""Generic wlroots and Sway compositor communication adapter."""
from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Generator, Sequence
from typing import Any

from .base import SafeRunner
from .compositor_base import BaseCompositorAdapter


class GenericWlrootsAdapter(BaseCompositorAdapter):
    """Encapsulates interaction with generic wlroots / Sway compositors."""

    @classmethod
    def is_available(cls) -> bool:
        """Check if swaymsg, niri, or wlr-randr is available and session matches."""
        current_desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        if "sway" in current_desktop or "wlroots" in current_desktop or "niri" in current_desktop:
            return True
        return (
            SafeRunner.is_available("swaymsg")
            or SafeRunner.is_available("niri")
            or SafeRunner.is_available("wlr-randr")
        )

    @classmethod
    def swaymsg(cls, args: Sequence[str], timeout: float = 3.0, check: bool = False) -> str:
        """Execute a swaymsg command."""
        cmd = ["swaymsg", *args]
        proc = SafeRunner.run(cmd, timeout=timeout, check=check)
        return proc.stdout.strip()

    @classmethod
    def _niri_msg(cls, args: Sequence[str], timeout: float = 3.0) -> str:
        """Execute a niri msg command."""
        proc = SafeRunner.run(["niri", "msg", *args], timeout=timeout, check=False)
        return proc.stdout.strip() if proc.returncode == 0 else ""

    @classmethod
    def _monitors_from_niri(cls) -> list[dict[str, Any]]:
        output = cls._niri_msg(["-j", "outputs"])
        if not output:
            return []
        try:
            parsed = json.loads(output)
            items = list(parsed.values()) if isinstance(parsed, dict) else parsed
            if not isinstance(items, list):
                return []
            monitors = []
            for idx, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                modes = item.get("modes") or []
                current_idx = item.get("current_mode")
                mode = modes[current_idx] if isinstance(current_idx, int) and 0 <= current_idx < len(modes) else {}
                logical = item.get("logical") or {}
                monitors.append({
                    "id": item.get("id", idx),
                    "name": item.get("name", "Unknown"),
                    "width": logical.get("width", mode.get("width", 1920)),
                    "height": logical.get("height", mode.get("height", 1080)),
                    "refreshRate": float(mode.get("refresh_rate", 60000)) / 1000.0,
                    "focused": bool(item.get("focused", False)),
                })
            return monitors
        except (ValueError, TypeError):
            return []

    @classmethod
    def _monitors_from_wlr_randr(cls) -> list[dict[str, Any]]:
        proc = SafeRunner.run(["wlr-randr", "--json"], timeout=3.0, check=False)
        output = proc.stdout.strip() if proc.returncode == 0 else ""
        if not output:
            return []
        try:
            parsed = json.loads(output)
            if not isinstance(parsed, list):
                return []
            monitors = []
            for idx, item in enumerate(parsed):
                if not isinstance(item, dict):
                    continue
                modes = item.get("modes") or []
                current = next((m for m in modes if isinstance(m, dict) and m.get("current")), {})
                monitors.append({
                    "id": idx,
                    "name": item.get("name", "Unknown"),
                    "width": current.get("width", 1920),
                    "height": current.get("height", 1080),
                    "refreshRate": float(current.get("refresh", 60.0)),
                    "focused": bool(item.get("enabled", True)) and idx == 0,
                })
            return monitors
        except (ValueError, TypeError):
            return []

    @classmethod
    def _backend_order(cls) -> list[str]:
        """Order compositor backends using active session hints before falling back."""
        current_desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        if os.environ.get("NIRI_SOCKET") or "niri" in current_desktop:
            return ["niri", "swaymsg", "wlr-randr"]
        if os.environ.get("SWAYSOCK") or "sway" in current_desktop:
            return ["swaymsg", "niri", "wlr-randr"]
        return ["swaymsg", "niri", "wlr-randr"]

    @classmethod
    def _monitors_from_sway(cls) -> list[dict[str, Any]]:
        output = cls.swaymsg(["-t", "get_outputs"], timeout=3.0)
        if not output:
            return []
        try:
            parsed = json.loads(output)
            if not isinstance(parsed, list):
                return []
            monitors = []
            for item in parsed:
                monitors.append({
                    "id": item.get("id", 0),
                    "name": item.get("name", "Unknown"),
                    "width": item.get("current_mode", {}).get("width", 1920),
                    "height": item.get("current_mode", {}).get("height", 1080),
                    "refreshRate": float(item.get("current_mode", {}).get("refresh", 60000)) / 1000.0,
                    "focused": bool(item.get("focused", False)),
                })
            return monitors
        except (ValueError, TypeError):
            return []

    @classmethod
    def get_monitors(cls) -> list[dict[str, Any]]:
        """Return list of active displays via swaymsg, niri, or wlr-randr."""
        handlers = {
            "swaymsg": cls._monitors_from_sway,
            "niri": cls._monitors_from_niri,
            "wlr-randr": cls._monitors_from_wlr_randr,
        }
        for backend in cls._backend_order():
            if SafeRunner.is_available(backend):
                monitors = handlers[backend]()
                if monitors:
                    return monitors
        return []

    @classmethod
    def _workspaces_from_sway(cls) -> list[dict[str, Any]]:
        output = cls.swaymsg(["-t", "get_workspaces"], timeout=3.0)
        if not output:
            return []
        try:
            parsed = json.loads(output)
            if not isinstance(parsed, list):
                return []
            workspaces = []
            for item in parsed:
                workspaces.append({
                    "id": item.get("num", item.get("id", 1)),
                    "name": item.get("name", str(item.get("num", 1))),
                    "monitor": item.get("output", ""),
                    "active": bool(item.get("focused", False)),
                    "urgent": bool(item.get("urgent", False)),
                })
            return workspaces
        except (ValueError, TypeError):
            return []

    @classmethod
    def _workspaces_from_niri(cls) -> list[dict[str, Any]]:
        output = cls._niri_msg(["-j", "workspaces"])
        if not output:
            return []
        try:
            parsed = json.loads(output)
            if not isinstance(parsed, list):
                return []
            return [
                {
                    "id": item.get("idx", item.get("id", 1)),
                    "name": item.get("name") or str(item.get("idx", item.get("id", 1))),
                    "monitor": item.get("output", ""),
                    "active": bool(item.get("is_focused") or item.get("is_active", False)),
                    "urgent": bool(item.get("is_urgent", False)),
                }
                for item in parsed
                if isinstance(item, dict)
            ]
        except (ValueError, TypeError):
            return []

    @classmethod
    def get_workspaces(cls) -> list[dict[str, Any]]:
        """Return list of active workspaces via swaymsg or niri."""
        handlers = {
            "swaymsg": cls._workspaces_from_sway,
            "niri": cls._workspaces_from_niri,
        }
        for backend in cls._backend_order():
            handler = handlers.get(backend)
            if handler is not None and SafeRunner.is_available(backend):
                workspaces = handler()
                if workspaces:
                    return workspaces
        return []

    @classmethod
    def _clients_from_sway(cls) -> list[dict[str, Any]]:
        output = cls.swaymsg(["-t", "get_tree"], timeout=3.0)
        if not output:
            return []
        try:
            tree = json.loads(output)
            windows: list[dict[str, Any]] = []

            def _walk(node: dict[str, Any]) -> None:
                if node.get("type") in ("con", "floating_con") and node.get("name"):
                    windows.append({
                        "address": str(node.get("id", "")),
                        "title": node.get("name", ""),
                        "class_name": node.get("app_id") or node.get("window_properties", {}).get("class", ""),
                        "workspace_id": node.get("workspace_id", 0),
                        "floating": node.get("type") == "floating_con",
                        "focused": bool(node.get("focused", False)),
                    })
                for child in node.get("nodes", []) + node.get("floating_nodes", []):
                    if isinstance(child, dict):
                        _walk(child)

            if isinstance(tree, dict):
                _walk(tree)
            return windows
        except (ValueError, TypeError):
            return []

    @classmethod
    def _clients_from_niri(cls) -> list[dict[str, Any]]:
        output = cls._niri_msg(["-j", "windows"])
        if not output:
            return []
        try:
            parsed = json.loads(output)
            if not isinstance(parsed, list):
                return []
            return [
                {
                    "address": str(item.get("id", "")),
                    "title": item.get("title", ""),
                    "class_name": item.get("app_id", ""),
                    "workspace_id": item.get("workspace_id", 0),
                    "floating": bool(item.get("is_floating", False)),
                    "focused": bool(item.get("is_focused", False)),
                }
                for item in parsed
                if isinstance(item, dict)
            ]
        except (ValueError, TypeError):
            return []

    @classmethod
    def get_clients(cls) -> list[dict[str, Any]]:
        """Return list of open client windows via swaymsg or niri."""
        handlers = {
            "swaymsg": cls._clients_from_sway,
            "niri": cls._clients_from_niri,
        }
        for backend in cls._backend_order():
            handler = handlers.get(backend)
            if handler is not None and SafeRunner.is_available(backend):
                clients = handler()
                if clients:
                    return clients
        return []

    @classmethod
    def dispatch(cls, command: str, arg: str = "") -> bool:
        """Call swaymsg or niri dispatcher."""
        for backend in cls._backend_order():
            if backend == "swaymsg" and SafeRunner.is_available("swaymsg"):
                cmd = [command]
                if arg:
                    cmd.append(arg)
                proc = SafeRunner.run(["swaymsg", *cmd], timeout=3.0)
                if proc.returncode == 0:
                    return True
            elif backend == "niri" and SafeRunner.is_available("niri"):
                cmd = ["niri", "msg", "action", command]
                if arg:
                    cmd.append(arg)
                proc = SafeRunner.run(cmd, timeout=3.0)
                if proc.returncode == 0:
                    return True
        return False

    @classmethod
    def apply_monitor_layout(cls, monitors: list[dict[str, Any]]) -> list[str]:
        """Apply validated monitor specs using active wlroots backend (Sway, Niri, wlr-randr)."""
        executed: list[str] = []
        for backend in cls._backend_order():
            if not SafeRunner.is_available(backend):
                continue
            for m in monitors:
                name = str(m["name"])
                mode = f"{m['width']}x{m['height']}@{m['refresh_rate']}Hz"
                if backend == "swaymsg":
                    args = (
                        ["output", name, "disable"]
                        if m.get("disabled")
                        else ["output", name, "enable", "mode", mode, "pos", str(m["x"]), str(m["y"]), "scale", str(m["scale"])]
                    )
                    cls.swaymsg(args, timeout=3.0)
                    executed.append("swaymsg " + " ".join(args))
                elif backend == "niri":
                    if m.get("disabled"):
                        cls._niri_msg(["output", name, "off"], timeout=3.0)
                        executed.append(f"niri msg output {name} off")
                    else:
                        for sub in (
                            ["output", name, "on"],
                            ["output", name, "mode", mode],
                            ["output", name, "position", "set", str(m["x"]), str(m["y"])],
                            ["output", name, "scale", str(m["scale"])],
                        ):
                            cls._niri_msg(sub, timeout=3.0)
                            executed.append("niri msg " + " ".join(sub))
                elif backend == "wlr-randr":
                    args = (
                        ["wlr-randr", "--output", name, "--off"]
                        if m.get("disabled")
                        else ["wlr-randr", "--output", name, "--on", "--mode", f"{m['width']}x{m['height']}@{m['refresh_rate']}", "--pos", f"{m['x']},{m['y']}", "--scale", str(m["scale"])]
                    )
                    SafeRunner.run(args, timeout=3.0)
                    executed.append(" ".join(args))
            return executed
        return executed

    @classmethod
    def stream_events(
        cls,
        stop_check: Callable[[], bool] | None = None,
    ) -> Generator[tuple[str, str], None, None]:
        """Yield compositor events from Sway IPC subscribe or Niri JSON event-stream."""
        for backend in cls._backend_order():
            if backend == "swaymsg" and SafeRunner.is_available("swaymsg") and (
                os.environ.get("SWAYSOCK") or "sway" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
            ):
                proc = subprocess.Popen(
                    ["swaymsg", "-t", "subscribe", "-m", '["window","workspace","output"]'],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                try:
                    for line in (proc.stdout or ()):
                        if stop_check and stop_check():
                            break
                        raw = line.strip()
                        if not raw:
                            continue
                        try:
                            payload = json.loads(raw)
                        except ValueError:
                            continue
                        change = str(payload.get("change", ""))
                        if "container" in payload:
                            c = payload.get("container") or {}
                            app = str(c.get("app_id") or (c.get("window_properties") or {}).get("class") or c.get("name") or "")
                            if change == "focus":
                                yield ("window_focus", app)
                            else:
                                yield (f"window_{change}", app)
                        elif "current" in payload and payload.get("current"):
                            yield (f"workspace_{change}", str(payload["current"].get("name", "")))
                        else:
                            yield (f"sway_{change}", raw)
                finally:
                    proc.terminate()
                    proc.wait(timeout=2)
                return
            if backend == "niri" and SafeRunner.is_available("niri") and (
                os.environ.get("NIRI_SOCKET") or "niri" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
            ):
                proc = subprocess.Popen(
                    ["niri", "msg", "-j", "event-stream"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                try:
                    for line in (proc.stdout or ()):
                        if stop_check and stop_check():
                            break
                        raw = line.strip()
                        if not raw:
                            continue
                        try:
                            payload = json.loads(raw)
                        except ValueError:
                            continue
                        if isinstance(payload, dict) and payload:
                            ev_name, ev_data = next(iter(payload.items()))
                            if ev_name == "WindowFocusChanged":
                                yield ("niri_window_focus", str((ev_data or {}).get("id", "")))
                            elif ev_name in ("WindowOpenedOrChanged", "WindowClosed"):
                                win = (ev_data or {}).get("window") or {}
                                yield (ev_name, str(win.get("app_id") or win.get("title") or ""))
                            else:
                                yield (ev_name, raw)
                finally:
                    proc.terminate()
                    proc.wait(timeout=2)
                return
