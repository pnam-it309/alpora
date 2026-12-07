"""Persistent ring buffer and IPC event dispatcher for notification history."""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..contracts.base import BaseDTO, ShellEventEnvelope
from .state import Paths

logger = logging.getLogger(__name__)


@dataclass
class NotificationItem(BaseDTO):
    """Standardized representation of an individual notification record."""

    id: str | int
    app_name: str = "System"
    summary: str = ""
    body: str = ""
    urgency: str = "normal"  # "low", "normal", "critical"
    timestamp: float = field(default_factory=time.time)
    app_icon: str = ""
    category: str = ""
    actions: dict[str, str] = field(default_factory=dict)
    read: bool = False
    archived: bool = True

    @classmethod
    def sanitize(cls, data: dict[str, Any]) -> NotificationItem:
        """Instantiate item ensuring safe defaults and string conversions."""
        raw_id = data.get("id")
        if raw_id is None or str(raw_id).strip() == "":
            raw_id = f"notif_{int(time.time() * 1000)}_{os.getpid()}"

        urgency = str(data.get("urgency", "normal")).lower()
        if urgency not in ("low", "normal", "critical"):
            urgency = "normal"

        actions = data.get("actions", {})
        if not isinstance(actions, dict):
            actions = {}

        return cls(
            id=raw_id,
            app_name=str(data.get("app_name") or data.get("appName") or data.get("app-name") or "System"),
            summary=str(data.get("summary") or ""),
            body=str(data.get("body") or ""),
            urgency=urgency,
            timestamp=float(data.get("timestamp") or time.time()),
            app_icon=str(data.get("app_icon") or data.get("appIcon") or data.get("app-icon") or ""),
            category=str(data.get("category") or ""),
            actions=actions,
            read=bool(data.get("read", False)),
            archived=bool(data.get("archived", True)),
        )


class NotificationHistory:
    """Thread-safe ring buffer with disk persistence and IPC event broadcasting."""

    DEFAULT_MAX_SIZE = 100

    def __init__(
        self,
        storage_path: str | Path | None = None,
        max_size: int = DEFAULT_MAX_SIZE,
        ipc_server: Any | None = None,
    ) -> None:
        self.max_size = max(1, int(max_size))
        self.storage_path = Path(storage_path) if storage_path else (Paths.current().state / "notification-history.json")
        self.ipc_server = ipc_server
        self._lock = threading.RLock()
        self._buffer: deque[dict[str, Any]] = deque(maxlen=self.max_size)
        self._hidden_ids: set[str] = set()
        self._hidden_fingerprints: dict[str, str] = {}
        self.load()

    @staticmethod
    def _item_fingerprint(item: dict[str, Any]) -> str:
        return json.dumps(
            [
                str(item.get("app_name") or ""),
                str(item.get("summary") or ""),
                str(item.get("body") or ""),
            ],
            ensure_ascii=False,
        )

    def load(self) -> None:
        """Load history from disk, migrating older hidden ID maps if present."""
        with self._lock:
            self._buffer.clear()
            self._hidden_ids.clear()
            self._hidden_fingerprints.clear()
            if not self.storage_path.exists():
                return
            try:
                content = self.storage_path.read_text(encoding="utf-8")
                if not content.strip():
                    return
                data = json.loads(content)
                if isinstance(data, dict):
                    raw_hidden = data.get("hidden", [])
                    if isinstance(raw_hidden, list):
                        self._hidden_ids = {str(item) for item in raw_hidden}
                    raw_fps = data.get("hidden_fingerprints", {})
                    if isinstance(raw_fps, dict):
                        self._hidden_fingerprints = {str(k): str(v) for k, v in raw_fps.items()}

                    raw_items = data.get("items", [])
                    if isinstance(raw_items, list):
                        for item_data in raw_items:
                            if isinstance(item_data, dict):
                                sanitized = NotificationItem.sanitize(item_data).to_dict()
                                self._buffer.append(sanitized)
                elif isinstance(data, list):
                    for item_data in data:
                        if isinstance(item_data, dict):
                            sanitized = NotificationItem.sanitize(item_data).to_dict()
                            self._buffer.append(sanitized)
            except Exception as exc:
                logger.warning("Failed loading notification history from %s: %s", self.storage_path, exc)

    def save(self) -> bool:
        """Atomically persist ring buffer and hidden IDs to disk."""
        with self._lock:
            try:
                self.storage_path.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "version": 1,
                    "max_size": self.max_size,
                    "updated_at": time.time(),
                    "hidden": sorted(self._hidden_ids),
                    "hidden_fingerprints": self._hidden_fingerprints,
                    "items": list(self._buffer),
                }
                serialized = json.dumps(payload, indent=2, ensure_ascii=False)
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    dir=str(self.storage_path.parent),
                    delete=False,
                    encoding="utf-8",
                ) as temp_file:
                    temp_name = temp_file.name
                    try:
                        temp_file.write(serialized)
                        temp_file.flush()
                        os.fsync(temp_file.fileno())
                    except Exception:
                        if os.path.exists(temp_name):
                            os.unlink(temp_name)
                        raise
                try:
                    os.replace(temp_name, str(self.storage_path))
                    return True
                except Exception:
                    if os.path.exists(temp_name):
                        os.unlink(temp_name)
                    raise
            except Exception as exc:
                logger.error("Failed saving notification history to %s: %s", self.storage_path, exc)
                return False

    def add(self, notification: NotificationItem | dict[str, Any]) -> dict[str, Any]:
        """Add notification to ring buffer, evicting oldest if max_size is exceeded."""
        with self._lock:
            raw_dict = notification.to_dict() if isinstance(notification, NotificationItem) else notification
            sanitized = NotificationItem.sanitize(raw_dict).to_dict()
            str_id = str(sanitized["id"])

            # Deduplicate by removing existing notification with identical ID
            self._hidden_ids.discard(str_id)
            self._hidden_fingerprints.pop(str_id, None)
            self._buffer = deque(
                [item for item in self._buffer if str(item.get("id")) != str_id],
                maxlen=self.max_size,
            )
            self._buffer.append(sanitized)
            self.save()

            self._broadcast(
                "add",
                {"item": sanitized, "summary": self.get_summary()},
            )
            return sanitized

    def get_history(
        self,
        limit: int | None = None,
        app: str | None = None,
        unread_only: bool = False,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve recent notifications ordered newest first, with optional filters."""
        with self._lock:
            items = list(reversed(self._buffer))
            if app:
                target_app = app.strip().lower()
                items = [i for i in items if i.get("app_name", "").lower() == target_app]
            if unread_only:
                items = [i for i in items if not i.get("read", False)]
            if query:
                q = query.strip().lower()
                items = [
                    i for i in items
                    if q in i.get("summary", "").lower()
                    or q in i.get("body", "").lower()
                    or q in i.get("app_name", "").lower()
                    or q in str(i.get("id", "")).lower()
                ]
            if limit is not None and limit > 0:
                items = items[:limit]
            return items

    def get_grouped_by_app(self, limit_per_app: int | None = None) -> dict[str, list[dict[str, Any]]]:
        """Group notifications by application name, ordered newest first."""
        with self._lock:
            groups: dict[str, list[dict[str, Any]]] = {}
            for item in reversed(self._buffer):
                app = item.get("app_name") or "System"
                if app not in groups:
                    groups[app] = []
                if limit_per_app is None or len(groups[app]) < limit_per_app:
                    groups[app].append(item)
            return groups

    def clear(self, app: str | None = None) -> int:
        """Clear all notifications or only those originating from a specific application."""
        with self._lock:
            initial_count = len(self._buffer)
            if app is None:
                for item in self._buffer:
                    sid = str(item.get("id"))
                    self._hidden_ids.add(sid)
                    self._hidden_fingerprints[sid] = self._item_fingerprint(item)
                self._buffer.clear()
                cleared_count = initial_count
            else:
                target_app = app.strip().lower()
                retained_list: list[dict[str, Any]] = []
                for item in self._buffer:
                    if item.get("app_name", "").lower() == target_app:
                        sid = str(item.get("id"))
                        self._hidden_ids.add(sid)
                        self._hidden_fingerprints[sid] = self._item_fingerprint(item)
                    else:
                        retained_list.append(item)
                retained = deque(retained_list, maxlen=self.max_size)
                cleared_count = initial_count - len(retained)
                self._buffer = retained

            self.save()
            self._broadcast(
                "clear",
                {"app": app, "cleared_count": cleared_count, "summary": self.get_summary()},
            )
            return cleared_count

    def sync_items(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Merge externally observed notifications (e.g., Mako) without resurrecting hidden IDs."""
        with self._lock:
            existing_by_id: dict[str, dict[str, Any]] = {str(i.get("id")): i for i in self._buffer}
            added = 0
            changed = False
            for raw in items:
                if not isinstance(raw, dict):
                    continue
                sanitized = NotificationItem.sanitize(raw).to_dict()
                str_id = str(sanitized["id"])
                if str_id in self._hidden_ids:
                    recorded_fp = self._hidden_fingerprints.get(str_id)
                    if recorded_fp is None or recorded_fp == self._item_fingerprint(sanitized):
                        continue
                    self._hidden_ids.discard(str_id)
                    self._hidden_fingerprints.pop(str_id, None)
                prev = existing_by_id.get(str_id)
                if prev is not None:
                    if (
                        prev.get("summary") == sanitized["summary"]
                        and prev.get("body") == sanitized["body"]
                        and prev.get("app_name") == sanitized["app_name"]
                    ):
                        continue
                    self._buffer = deque(
                        [i for i in self._buffer if str(i.get("id")) != str_id],
                        maxlen=self.max_size,
                    )
                    self._buffer.append(sanitized)
                    existing_by_id[str_id] = sanitized
                    changed = True
                else:
                    self._buffer.append(sanitized)
                    existing_by_id[str_id] = sanitized
                    added += 1
                    changed = True

            if changed:
                self.save()
                self._broadcast(
                    "sync",
                    {"added": added, "summary": self.get_summary()},
                )
            return {"success": True, "added": added, "summary": self.get_summary()}

    def dismiss(self, notification_id: str | int) -> bool:
        """Dismiss single notification from history by ID."""
        with self._lock:
            str_id = str(notification_id)
            initial_count = len(self._buffer)
            removed_items = [i for i in self._buffer if str(i.get("id")) == str_id]
            self._buffer = deque(
                [i for i in self._buffer if str(i.get("id")) != str_id],
                maxlen=self.max_size,
            )
            removed = len(self._buffer) < initial_count
            if removed:
                self._hidden_ids.add(str_id)
                if removed_items:
                    self._hidden_fingerprints[str_id] = self._item_fingerprint(removed_items[-1])
                self.save()
                self._broadcast(
                    "dismiss",
                    {"id": notification_id, "summary": self.get_summary()},
                )
            return removed

    def mark_as_read(
        self,
        notification_id: str | int | None = None,
        app: str | None = None,
    ) -> int:
        """Mark single, per-app, or all notifications as read."""
        with self._lock:
            str_id = str(notification_id) if notification_id is not None else None
            app_lower = app.strip().lower() if app else None
            updated = 0
            for item in self._buffer:
                matches_id = str_id is None or str(item.get("id")) == str_id
                matches_app = app_lower is None or item.get("app_name", "").lower() == app_lower
                if matches_id and matches_app and not item.get("read", False):
                    item["read"] = True
                    updated += 1
            if updated > 0:
                self.save()
                self._broadcast(
                    "mark_read",
                    {"id": notification_id, "app": app, "updated": updated, "summary": self.get_summary()},
                )
            return updated

    def get_summary(self) -> dict[str, Any]:
        """Calculate counts for total, unread, critical, and per-app distribution."""
        with self._lock:
            app_counts: dict[str, int] = {}
            unread_count = 0
            critical_count = 0
            for item in self._buffer:
                app = item.get("app_name") or "System"
                app_counts[app] = app_counts.get(app, 0) + 1
                if not item.get("read", False):
                    unread_count += 1
                if item.get("urgency") == "critical":
                    critical_count += 1

            return {
                "total": len(self._buffer),
                "unread": unread_count,
                "critical": critical_count,
                "app_counts": app_counts,
                "apps": sorted(app_counts.keys()),
            }

    def _broadcast(self, action: str, data: dict[str, Any]) -> None:
        """Broadcast real-time push event to connected IPC socket clients."""
        if not self.ipc_server or not getattr(self.ipc_server, "is_running", False):
            return
        envelope = ShellEventEnvelope(
            domain="notifications",
            event="notifications.updated",
            data={"action": action, **data},
        )
        try:
            self.ipc_server.broadcast(envelope)
        except Exception as exc:
            logger.debug("Push broadcast notifications.updated failed: %s", exc)

    def register_ipc_handlers(self, ipc_server: Any) -> None:
        """Register Zero-Fork JSON-RPC endpoints on IPCServer."""
        self.ipc_server = ipc_server

        def _handle_list(p: dict[str, Any]) -> dict[str, Any]:
            return {
                "notifications": self.get_history(
                    limit=p.get("limit"),
                    app=p.get("app"),
                    unread_only=bool(p.get("unread_only", False)),
                    query=p.get("query"),
                ),
                "summary": self.get_summary(),
            }

        def _handle_grouped(p: dict[str, Any]) -> dict[str, Any]:
            return {
                "groups": self.get_grouped_by_app(limit_per_app=p.get("limit_per_app")),
                "summary": self.get_summary(),
            }

        def _handle_add(p: dict[str, Any]) -> dict[str, Any]:
            item = p.get("notification") if isinstance(p.get("notification"), dict) else p
            return {"success": True, "item": self.add(item)}

        def _handle_clear(p: dict[str, Any]) -> dict[str, Any]:
            return {"success": True, "cleared": self.clear(app=p.get("app"))}

        def _handle_dismiss(p: dict[str, Any]) -> dict[str, Any]:
            return {"success": self.dismiss(notification_id=p.get("id"))}

        def _handle_mark_read(p: dict[str, Any]) -> dict[str, Any]:
            return {"success": True, "count": self.mark_as_read(notification_id=p.get("id"), app=p.get("app"))}

        def _handle_sync(p: dict[str, Any]) -> dict[str, Any]:
            raw_items = p.get("items")
            return self.sync_items(raw_items if isinstance(raw_items, list) else [])

        ipc_server.register_handler("notifications.list", _handle_list)
        ipc_server.register_handler("notifications.grouped", _handle_grouped)
        ipc_server.register_handler("notifications.add", _handle_add)
        ipc_server.register_handler("notifications.clear", _handle_clear)
        ipc_server.register_handler("notifications.dismiss", _handle_dismiss)
        ipc_server.register_handler("notifications.mark_read", _handle_mark_read)
        ipc_server.register_handler("notifications.sync", _handle_sync)
        ipc_server.register_handler("notifications.summary", lambda _p: self.get_summary())


_notification_history_singleton: NotificationHistory | None = None
_singleton_lock = threading.Lock()


def get_notification_history(
    storage_path: str | Path | None = None,
    max_size: int = NotificationHistory.DEFAULT_MAX_SIZE,
    ipc_server: Any | None = None,
) -> NotificationHistory:
    """Retrieve or initialize global NotificationHistory instance."""
    global _notification_history_singleton
    with _singleton_lock:
        if _notification_history_singleton is None:
            _notification_history_singleton = NotificationHistory(
                storage_path=storage_path,
                max_size=max_size,
                ipc_server=ipc_server,
            )
        elif ipc_server and not _notification_history_singleton.ipc_server:
            _notification_history_singleton.ipc_server = ipc_server
        return _notification_history_singleton
