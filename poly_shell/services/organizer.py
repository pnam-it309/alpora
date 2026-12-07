"""Local day planner and restart-safe focus timer; no external calendar account."""
import os
import time
import uuid
from copy import deepcopy
from datetime import date, datetime
from pathlib import Path

from ..core.state import ConfigError, atomic_json, read_object, state_lock

MAX_ICS_BYTES = 5 * 1024 * 1024
_BLOCKED_SYSTEM_PREFIXES = (
    "/etc", "/proc", "/sys", "/dev", "/boot",
    "/usr", "/bin", "/sbin", "/lib", "/lib64", "/var", "/root", "/run",
)


def _allowed_ipc_roots(paths) -> list[Path]:
    roots = [Path.home().resolve(), paths.state.resolve()]
    for env_key in ("XDG_DOCUMENTS_DIR", "XDG_DOWNLOAD_DIR"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            roots.append(Path(raw).expanduser().resolve())
    return roots


def _validate_ics_path(raw_path, paths, *, is_import: bool, ipc: bool) -> Path:
    if not isinstance(raw_path, str) or not raw_path.strip() or any(c in raw_path for c in "\0\r\n"):
        raise ConfigError("Invalid iCalendar file path")
    candidate = Path(raw_path.strip()).expanduser()
    if not is_import and candidate.is_symlink():
        raise ConfigError("Refusing to overwrite symlink for iCalendar export")
    resolved = candidate.resolve()
    for prefix in _BLOCKED_SYSTEM_PREFIXES:
        prefix_path = Path(prefix)
        if resolved == prefix_path or resolved.is_relative_to(prefix_path):
            raise ConfigError(f"Refusing system path for iCalendar {'import' if is_import else 'export'}")
    if ipc:
        allowed = _allowed_ipc_roots(paths)
        if not any(resolved.is_relative_to(root) for root in allowed):
            raise ConfigError("iCalendar path must reside inside user home or planner state directory")
    if is_import:
        if not resolved.exists() or not resolved.is_file():
            raise ConfigError(f"File not found: {raw_path}")
        if resolved.stat().st_size > MAX_ICS_BYTES:
            raise ConfigError(f"iCalendar file exceeds maximum size ({MAX_ICS_BYTES} bytes)")
    elif resolved.exists() and resolved.is_dir():
        raise ConfigError(f"Export target is a directory: {raw_path}")
    return resolved


def empty():
    return {"schemaVersion": 1, "events": [], "tasks": [], "note": "",
            "timer": {"duration": 1500, "remaining": 1500, "endsAt": 0}}


def text(value, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ConfigError(f"Enter text (up to {limit} characters)")
    return value.strip()


def day(value):
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError()
    except (ValueError, TypeError):
        raise ConfigError("Date must be in YYYY-MM-DD format") from None
    return value


def validate(data):
    if data.get("schemaVersion") != 1 or not isinstance(data.get("events"), list) or not isinstance(data.get("tasks"), list):
        raise ConfigError("Unknown planner schema; original file preserved")
    if not isinstance(data.get("note"), str):
        raise ConfigError("Corrupt note; original file preserved")
    identifiers = set()
    for kind in ("events", "tasks"):
        for item in data[kind]:
            if not isinstance(item, dict):
                raise ConfigError("Corrupt planner entries")
            identifier = text(item.get("id"))
            if identifier in identifiers:
                raise ConfigError("Duplicate entry identifier")
            identifiers.add(identifier)
            day(item.get("date")); text(item.get("title"))
            if kind == "events":
                clock_time(item.get("time"))
                if "remind" in item: reminder(item["remind"])
            elif type(item.get("done")) is not bool:
                raise ConfigError("Corrupt task status")
    timer = data.get("timer")
    if not isinstance(timer, dict) or type(timer.get("duration")) is not int or not 60 <= timer["duration"] <= 7200:
        raise ConfigError("Corrupted timer duration")
    if type(timer.get("remaining")) is not int or not 0 <= timer["remaining"] <= timer["duration"]:
        raise ConfigError("Corrupted timer remaining")
    if type(timer.get("endsAt")) not in (int, float) or not 0 <= timer["endsAt"] < 10**12:
        raise ConfigError("Corrupted timer endsAt")
    return data


def clock_time(value):
    try:
        if not isinstance(value, str) or datetime.strptime(value, "%H:%M").strftime("%H:%M") != value:
            raise ValueError()
    except (ValueError, TypeError):
        raise ConfigError("Time must be in HH:MM format") from None
    return value


REMINDERS = (0, 5, 10, 15, 30, 60, 1440)


def reminder(value):
    if type(value) is not int or value not in REMINDERS:
        raise ConfigError("Reminder must be 0, 5, 10, 15, 30, 60 minutes or 1 day before")
    return value


def organizer(paths, action="get", payload=None, *, now=None, ipc=False):
    now = time.time() if now is None else now
    payload = {} if payload is None else payload
    if not isinstance(payload, dict):
        raise ConfigError("Expected JSON object")
    target = paths.state / "organizer.json"
    with state_lock(paths):
        data = validate(read_object(target)) if target.exists() else empty()
        previous = deepcopy(data)
        timer = data["timer"]
        if timer["endsAt"] and timer["endsAt"] <= now:
            timer.update(endsAt=0, remaining=0)
        if action in ("task-add", "event-add"):
            kind = "tasks" if action == "task-add" else "events"
            item = {"id": uuid.uuid4().hex, "date": day(payload.get("date")), "title": text(payload.get("title"))}
            if kind == "tasks": item["done"] = False
            else:
                item["time"] = clock_time(payload.get("time"))
                if payload.get("remind") is not None: item["remind"] = reminder(payload["remind"])
            data[kind].append(item)
        elif action in ("task-toggle", "item-remove"):
            identifier = payload.get("id")
            items = data["tasks"] if action == "task-toggle" else data["tasks"] + data["events"]
            item = next((item for item in items if item["id"] == identifier), None)
            if item is None: raise ConfigError("Entry already deleted")
            if action == "task-toggle": item["done"] = not item["done"]
            else:
                for kind in ("tasks", "events"): data[kind] = [entry for entry in data[kind] if entry["id"] != identifier]
        elif action == "note":
            note = payload.get("text")
            if not isinstance(note, str) or len(note) > 100000 or "\0" in note:
                raise ConfigError("Note too long or contains invalid character")
            data["note"] = note
        elif action == "timer-start":
            if not timer["endsAt"]:
                timer["remaining"] = timer["remaining"] or timer["duration"]
                timer["endsAt"] = now + timer["remaining"]
        elif action == "timer-pause":
            if timer["endsAt"]:
                timer["remaining"] = max(0, min(timer["duration"], round(timer["endsAt"] - now)))
                timer["endsAt"] = 0
        elif action == "timer-reset": timer.update(endsAt=0, remaining=timer["duration"])
        elif action == "timer-duration":
            minutes = payload.get("minutes")
            if type(minutes) is not int or not 1 <= minutes <= 120:
                raise ConfigError("Duration must be between 1 and 120 minutes")
            timer.update(duration=minutes * 60, remaining=minutes * 60, endsAt=0)
        elif action == "import":
            file_path = payload.get("file")
            if not file_path:
                raise ConfigError("Specify iCalendar file path to import")
            src_file = _validate_ics_path(file_path, paths, is_import=True, ipc=ipc)
            content = src_file.read_text(encoding="utf-8", errors="replace")
            from .ical_sync import import_from_ics
            imp_events, imp_tasks = import_from_ics(content)
            existing_ids = {e["id"] for e in data["events"]} | {t["id"] for t in data["tasks"]}
            for e in imp_events:
                if e["id"] in existing_ids:
                    e["id"] = uuid.uuid4().hex
                existing_ids.add(e["id"])
                data["events"].append(e)
            for t in imp_tasks:
                if t["id"] in existing_ids:
                    t["id"] = uuid.uuid4().hex
                existing_ids.add(t["id"])
                data["tasks"].append(t)
            validate(data)
        elif action == "export":
            file_path = payload.get("file") or str(Path.home() / "alpora-planner.ics")
            dst_file = _validate_ics_path(file_path, paths, is_import=False, ipc=ipc)
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            from .ical_sync import export_to_ics
            ics_text = export_to_ics(data["events"], data["tasks"])
            dst_file.write_text(ics_text, encoding="utf-8")
        elif action == "sync":
            from .caldav_sync import sync_planner
            sync_planner(paths, data, payload)
            validate(data)
        elif action != "get": raise ConfigError("Unknown planner action")
        if data != previous or not target.exists(): atomic_json(target, data)
        return data
