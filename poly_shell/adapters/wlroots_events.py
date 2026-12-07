"""Event-stream parsers and generators for Sway and Niri compositors."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Generator, Sequence
from typing import Any

from .base import SafeRunner


def map_niri_event(
    ev_name: str,
    ev_data: Any,
    raw: str,
    niri_windows: dict[str, str],
    fetch_clients: Callable[[], list[dict[str, Any]]],
) -> tuple[str, str]:
    """Normalize Niri JSON event-stream entry and resolve window app_id on focus."""
    data = ev_data if isinstance(ev_data, dict) else {}
    if ev_name == "WindowsChanged":
        niri_windows.clear()
        for win in data.get("windows") or []:
            if isinstance(win, dict) and win.get("id") is not None:
                app = str(win.get("app_id") or win.get("title") or "").strip()
                if app:
                    niri_windows[str(win["id"])] = app
        return (ev_name, raw)
    if ev_name == "WindowOpenedOrChanged":
        win = data.get("window") or {}
        app = str(win.get("app_id") or win.get("title") or "").strip()
        if isinstance(win, dict) and win.get("id") is not None and app:
            niri_windows[str(win["id"])] = app
        return (ev_name, app)
    if ev_name == "WindowClosed":
        win = data.get("window") or {}
        win_id = win.get("id") if isinstance(win, dict) and win.get("id") is not None else data.get("id")
        cached = niri_windows.pop(str(win_id), "") if win_id is not None else ""
        app = str((win.get("app_id") or win.get("title") or "") if isinstance(win, dict) else "").strip()
        return (ev_name, app or cached)
    if ev_name == "WindowFocusChanged":
        win_id = data.get("id")
        if win_id is None:
            return ("niri_window_focus", "")
        direct_app = str(data.get("app_id") or "").strip()
        if direct_app:
            niri_windows[str(win_id)] = direct_app
            return ("niri_window_focus", direct_app)
        key = str(win_id)
        if key not in niri_windows:
            for client in fetch_clients():
                addr = str(client.get("address") or "")
                app = str(client.get("class_name") or client.get("title") or "").strip()
                if addr and app:
                    niri_windows[addr] = app
        return ("niri_window_focus", niri_windows.get(key, ""))
    return (ev_name, raw)


def _stream_sway_events(stop_check: Callable[[], bool] | None = None) -> Generator[tuple[str, str], None, None]:
    proc = subprocess.Popen(
        ["swaymsg", "-t", "subscribe", "-m", '["window","workspace","output"]'],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        for line in proc.stdout or ():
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
                yield ("window_focus" if change == "focus" else f"window_{change}", app)
            elif "current" in payload and payload.get("current"):
                yield (f"workspace_{change}", str(payload["current"].get("name", "")))
            elif change == "unspecified":
                yield ("sway_output", raw)
            else:
                yield (f"sway_{change}", raw)
    finally:
        proc.terminate()
        proc.wait(timeout=2)


def _stream_niri_events(
    fetch_clients: Callable[[], list[dict[str, Any]]],
    stop_check: Callable[[], bool] | None = None,
) -> Generator[tuple[str, str], None, None]:
    niri_windows: dict[str, str] = {}
    proc = subprocess.Popen(
        ["niri", "msg", "-j", "event-stream"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        for line in proc.stdout or ():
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
                yield map_niri_event(ev_name, ev_data, raw, niri_windows, fetch_clients)
    finally:
        proc.terminate()
        proc.wait(timeout=2)


def stream_wlroots_events(
    backend_order: Sequence[str],
    fetch_niri_clients: Callable[[], list[dict[str, Any]]],
    stop_check: Callable[[], bool] | None = None,
) -> Generator[tuple[str, str], None, None]:
    """Yield compositor events from Sway IPC subscribe or Niri JSON event-stream."""
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    for backend in backend_order:
        if (
            backend == "swaymsg"
            and SafeRunner.is_available("swaymsg")
            and (os.environ.get("SWAYSOCK") or "sway" in desktop)
        ):
            yield from _stream_sway_events(stop_check)
            return
        if (
            backend == "niri"
            and SafeRunner.is_available("niri")
            and (os.environ.get("NIRI_SOCKET") or "niri" in desktop)
        ):
            yield from _stream_niri_events(fetch_niri_clients, stop_check)
            return
