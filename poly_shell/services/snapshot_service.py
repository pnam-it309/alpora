"""Btrfs Snapshot and Instant System Recovery Service for ALPORA OS."""
from __future__ import annotations

import datetime
import logging
import re
import shutil
from pathlib import Path
from typing import Any

from ..adapters.base import SafeRunner
from ..contracts.hardware import SnapshotItemDTO, SnapshotOverviewDTO
from ..core.service import BaseService
from ..core.state import ConfigError, Paths

logger = logging.getLogger(__name__)
_CONFIG_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _validate_config_name(config_name: Any) -> str:
    if not isinstance(config_name, str) or ".." in config_name or not _CONFIG_NAME_RE.fullmatch(config_name):
        raise ConfigError(f"Invalid snapshot config name: {config_name!r}")
    return config_name


def _validate_description(description: Any) -> str:
    if not isinstance(description, str) or any(c in description for c in "\0\r\n|"):
        raise ConfigError("Snapshot description contains invalid characters")
    cleaned = description.strip()
    if not cleaned:
        raise ConfigError("Snapshot description cannot be empty")
    return cleaned


class SnapshotService(BaseService):
    """Domain service managing Btrfs snapshots for instant system rollbacks."""

    def __init__(self, state_dir: Path | None = None):
        super().__init__("snapshot")
        self.state_dir = state_dir or (Paths.current().state / "snapshots")
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def health_check(self) -> bool:
        """Health check returns True if snapshot engine can query state."""
        try:
            self.list_snapshots()
            return True
        except Exception as exc:
            logger.error("Snapshot health check failed: %s", exc)
            return False

    def get_state(self) -> SnapshotOverviewDTO:
        """Return the current snapshot overview DTO."""
        return self.list_snapshots()

    def is_snapper_available(self) -> bool:
        """Check if official snapper binary is installed on the system."""
        return shutil.which("snapper") is not None

    def list_snapshots(self, config_name: str = "root") -> SnapshotOverviewDTO:
        """List all available system rollback snapshots."""
        safe_config = _validate_config_name(config_name)
        snapshots: list[SnapshotItemDTO] = []
        available = self.is_snapper_available()

        if available:
            res = SafeRunner.run(["snapper", "-c", safe_config, "list", "--columns", "number,date,cleanup,description"], timeout_sec=5.0)
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].isdigit():
                        snap_id = int(parts[0])
                        date_str = parts[1]
                        desc = " ".join(parts[2:]) if len(parts) > 2 else "System State"
                        snapshots.append(
                            SnapshotItemDTO(
                                id=snap_id,
                                date=date_str,
                                description=desc,
                                cleanup="number",
                                is_current=(snap_id == 0),
                            )
                        )
                return SnapshotOverviewDTO(
                    available=True,
                    config_name=safe_config,
                    count=len(snapshots),
                    snapshots=snapshots,
                )

        # Fallback for systems/containers using mock or local snapshot metadata
        index_file = (self.state_dir / f"{safe_config}-index.txt").resolve()
        if not index_file.is_relative_to(self.state_dir.resolve()):
            raise ConfigError("Invalid snapshot index path")
        if index_file.exists():
            try:
                for line in index_file.read_text(encoding="utf-8").splitlines():
                    if not line.strip() or line.startswith("#"):
                        continue
                    parts = line.split("|")
                    if len(parts) >= 3:
                        snapshots.append(
                            SnapshotItemDTO(
                                id=int(parts[0]),
                                date=parts[1],
                                description=parts[2],
                                cleanup="number",
                                is_current=False,
                            )
                        )
            except (OSError, ValueError):
                pass

        return SnapshotOverviewDTO(
            available=available or len(snapshots) > 0,
            config_name=safe_config,
            count=len(snapshots),
            snapshots=snapshots,
        )

    def create_snapshot(self, description: str = "Manual ALPORA Backup", config_name: str = "root") -> dict[str, Any]:
        """Create a new instant rollback snapshot."""
        safe_config = _validate_config_name(config_name)
        safe_desc = _validate_description(description)
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if self.is_snapper_available():
            res = SafeRunner.run(["snapper", "-c", safe_config, "create", "-d", safe_desc, "-c", "number"], timeout_sec=10.0)
            if res.returncode == 0:
                return {
                    "success": True,
                    "date": now,
                    "description": safe_desc,
                    "message": f"Đã tạo bản snapshot '{safe_desc}' thành công qua Snapper!",
                }
            return {"success": False, "error": res.stderr or "Lỗi khi gọi snapper create."}

        # Fallback local metadata tracking
        self._ensure_dirs()
        index_file = (self.state_dir / f"{safe_config}-index.txt").resolve()
        if not index_file.is_relative_to(self.state_dir.resolve()):
            raise ConfigError("Invalid snapshot index path")
        overview = self.list_snapshots(safe_config)
        new_id = (max([s.id for s in overview.snapshots], default=0) + 1)

        with index_file.open("a", encoding="utf-8") as f:
            f.write(f"{new_id}|{now}|{safe_desc}\n")

        return {
            "success": True,
            "simulated": True,
            "id": new_id,
            "date": now,
            "description": safe_desc,
            "message": f"Snapper chưa cài đặt; đã lưu metadata snapshot #{new_id}: '{safe_desc}'.",
        }

    def delete_snapshot(self, snapshot_id: int, config_name: str = "root") -> dict[str, Any]:
        """Delete an old snapshot to reclaim space."""
        safe_config = _validate_config_name(config_name)
        if type(snapshot_id) is not int or snapshot_id < 0:
            raise ConfigError(f"Invalid snapshot ID: {snapshot_id!r}")
        if self.is_snapper_available():
            res = SafeRunner.run(["snapper", "-c", safe_config, "delete", str(snapshot_id)], timeout_sec=10.0)
            return {"success": res.returncode == 0}

        index_file = (self.state_dir / f"{safe_config}-index.txt").resolve()
        if not index_file.is_relative_to(self.state_dir.resolve()):
            raise ConfigError("Invalid snapshot index path")
        if not index_file.exists():
            return {"success": False, "error": "Không tìm thấy snapshot index"}

        lines = index_file.read_text(encoding="utf-8").splitlines()
        new_lines = [line for line in lines if not line.startswith(f"{snapshot_id}|")]
        index_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        return {"success": True, "message": f"Đã xoá snapshot #{snapshot_id}."}

