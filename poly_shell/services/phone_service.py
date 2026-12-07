"""Phone ecosystem service integrating KDE Connect for device pairing, notifications, and clipboard sync."""
from __future__ import annotations

import logging
import os
import re
import stat
import threading
import time
from pathlib import Path
from typing import Any, ClassVar

from ..adapters.base import SafeRunner
from ..contracts.hardware import PhoneDeviceDTO, PhoneStateDTO
from ..core.service import BaseService
from ..core.state import ConfigError, Paths

logger = logging.getLogger(__name__)
_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
_BLOCKED_SYSTEM_PREFIXES = (
    "/etc", "/proc", "/sys", "/dev", "/boot",
    "/usr", "/bin", "/sbin", "/lib", "/lib64", "/var", "/root", "/run",
)


def _validate_device_id(device_id: Any) -> str:
    if not isinstance(device_id, str) or ".." in device_id or not _DEVICE_ID_RE.fullmatch(device_id):
        raise ConfigError(f"Invalid KDE Connect device ID: {device_id!r}")
    return device_id


class PhoneService(BaseService):
    """Provides mobile phone ecosystem features (battery, ring phone, clipboard sharing)."""

    _cached_devices: ClassVar[list[PhoneDeviceDTO]] = []
    _devices_cached_at: float = 0.0
    _cache_lock: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self, paths: Paths | None = None):
        super().__init__("phone")
        self.paths = paths or Paths.current()

    def health_check(self) -> bool:
        """Returns True if kdeconnect-cli is available on the system."""
        return SafeRunner.is_available("kdeconnect-cli")

    @staticmethod
    def _read_battery(dev_id: str) -> tuple[int | None, bool]:
        safe_id = _validate_device_id(dev_id)
        res = SafeRunner.run(["kdeconnect-cli", "-d", safe_id, "--battery"], timeout=2.0)
        if res.returncode != 0 or not res.stdout:
            return None, False
        text = res.stdout.strip()
        match = re.search(r"(\d{1,3})\s*%", text)
        level = min(100, int(match.group(1))) if match else None
        is_charging = "charg" in text.lower()
        return level, is_charging

    def get_devices(self, force_refresh: bool = False) -> list[PhoneDeviceDTO]:
        """Lists paired and reachable phone devices via kdeconnect-cli with TTL caching."""
        if not self.health_check():
            return []

        now = time.monotonic()
        with self._cache_lock:
            if not force_refresh and (now - self._devices_cached_at) < 2.0:
                return list(self._cached_devices)

        res = SafeRunner.run(["kdeconnect-cli", "-l"], timeout=3.0)
        devices: list[PhoneDeviceDTO] = []

        if res.returncode == 0 and res.stdout.strip():
            for raw_line in res.stdout.strip().splitlines():
                line = raw_line.strip()
                # Format: "- DeviceName: 12345678abcdef (reachable)" or "- DeviceName: 123456 (paired and reachable)"
                if not line.startswith("-") or ":" not in line:
                    continue
                name_part, rest = line[1:].split(":", 1)
                name = name_part.strip()
                rest = rest.strip()
                status_str = ""
                if "(" in rest and rest.endswith(")"):
                    dev_part, status_part = rest.split("(", 1)
                    dev_id = dev_part.strip()
                    status_str = status_part[:-1].strip().lower()
                else:
                    dev_id = rest

                if name and dev_id and ".." not in dev_id and _DEVICE_ID_RE.fullmatch(dev_id):
                    is_reachable = "reachable" in status_str
                    is_trusted = "paired" in status_str or is_reachable
                    battery, is_charging = self._read_battery(dev_id) if is_reachable else (None, False)

                    devices.append(
                        PhoneDeviceDTO(
                            id=dev_id,
                            name=name,
                            is_reachable=is_reachable,
                            is_trusted=is_trusted,
                            battery=battery,
                            is_charging=is_charging,
                        )
                    )

        with self._cache_lock:
            self._cached_devices = devices
            self._devices_cached_at = now
        return devices

    def get_active_device(self) -> PhoneDeviceDTO | None:
        """Returns the first reachable phone device, or the first paired device."""
        devices = self.get_devices()
        for dev in devices:
            if dev.is_reachable:
                return dev
        return devices[0] if devices else None

    def get_state(self) -> PhoneStateDTO:
        """Returns a snapshot DTO of the phone ecosystem status."""
        devices = self.get_devices()
        active = self.get_active_device()
        return PhoneStateDTO(
            available=self.health_check(),
            devices=devices,
            active_device_id=active.id if active else None,
        )

    def _resolve_device_id(self, device_id: str | None) -> str | None:
        if device_id is not None:
            return _validate_device_id(device_id)
        active = self.get_active_device()
        return _validate_device_id(active.id) if active else None

    def _validate_send_path(self, file_path: str | Path) -> Path:
        raw = str(file_path) if isinstance(file_path, Path) else file_path
        if not isinstance(raw, str) or not raw.strip() or any(c in raw for c in "\0\r\n") or raw.strip().startswith("-"):
            raise ConfigError(f"Invalid file path for phone transfer: {file_path!r}")
        resolved = Path(raw.strip()).expanduser().resolve()
        for prefix in _BLOCKED_SYSTEM_PREFIXES:
            prefix_path = Path(prefix)
            if resolved == prefix_path or resolved.is_relative_to(prefix_path):
                raise ConfigError(f"Refusing to send system file: {file_path}")
        allowed_roots = [Path.home().resolve(), self.paths.state.resolve(), self.paths.config.resolve()]
        cfg_parent = self.paths.config.parent.resolve()
        # Exclude system directories and world-writable temp roots (e.g. mode 0o1777).
        try:
            is_world_writable = bool(cfg_parent.exists() and (cfg_parent.stat().st_mode & stat.S_IWOTH))
        except OSError:
            is_world_writable = True
        if cfg_parent not in (Path("/"), Path("/var"), Path("/etc")) and not is_world_writable:
            allowed_roots.append(cfg_parent)
        for env_key in ("XDG_DOCUMENTS_DIR", "XDG_DOWNLOAD_DIR", "XDG_PICTURES_DIR", "XDG_VIDEOS_DIR"):
            val = os.environ.get(env_key, "").strip()
            if val:
                allowed_roots.append(Path(val).expanduser().resolve())
        if not any(resolved.is_relative_to(root) for root in allowed_roots):
            raise ConfigError(f"Refusing to send file outside user directories: {file_path}")
        return resolved

    def ring_device(self, device_id: str | None = None) -> bool:
        """Rings the specified phone (or active phone) to help locate it."""
        if not self.health_check():
            logger.warning("kdeconnect-cli not found. Cannot ring device.")
            return False

        dev_id = self._resolve_device_id(device_id)
        if not dev_id:
            logger.warning("No paired or reachable phone found to ring.")
            return False

        res = SafeRunner.run(["kdeconnect-cli", "--device", dev_id, "--ring"], timeout=3.0)
        return res.returncode == 0

    def send_ping(self, device_id: str | None = None, message: str = "ALPORA Connected") -> bool:
        """Sends a ping test notification to the phone."""
        if not isinstance(message, str) or "\0" in message:
            raise ConfigError("Invalid ping message")
        if not self.health_check():
            return False

        dev_id = self._resolve_device_id(device_id)
        if not dev_id:
            return False

        res = SafeRunner.run(["kdeconnect-cli", "--device", dev_id, "--ping-msg", message], timeout=3.0)
        return res.returncode == 0

    def share_clipboard(self, text: str | None = None, device_id: str | None = None) -> bool:
        """Syncs given text (or current desktop clipboard) to the phone."""
        if text is not None and (not isinstance(text, str) or "\0" in text):
            raise ConfigError("Invalid clipboard text")
        if not self.health_check():
            return False

        dev_id = self._resolve_device_id(device_id)
        if not dev_id:
            return False

        content = text
        if content is None and SafeRunner.is_available("wl-paste"):
            res = SafeRunner.run(["wl-paste", "--no-newline"], timeout=2.0)
            if res.returncode == 0:
                content = res.stdout

        if not content:
            logger.warning("Clipboard is empty; nothing to share.")
            return False

        res = SafeRunner.run(["kdeconnect-cli", "--device", dev_id, "--share-text", str(content)], timeout=3.0)
        return res.returncode == 0

    def send_file(self, file_path: str | Path, device_id: str | None = None) -> bool:
        """Shares a file wirelessly to the paired phone."""
        if not self.health_check():
            return False

        path = self._validate_send_path(file_path)
        if not path.is_file():
            logger.warning("Target file %s does not exist.", path)
            return False

        dev_id = self._resolve_device_id(device_id)
        if not dev_id:
            return False

        res = SafeRunner.run(["kdeconnect-cli", "--device", dev_id, "--share", str(path)], timeout=5.0)
        return res.returncode == 0

