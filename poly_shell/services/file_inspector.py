"""File and Directory Properties Inspector for ALPORA Desktop."""
from __future__ import annotations

import datetime
import hashlib
import logging
import mimetypes
import os
import stat
from pathlib import Path
from typing import Any

from .storage_service import _format_bytes

logger = logging.getLogger(__name__)


def compute_file_hashes(path: Path, max_bytes: int = 500 * 1024 * 1024) -> dict[str, str]:
    """Calculate SHA-256 and BLAKE2b-128 hashes in streaming 64KB blocks."""
    if not path.is_file():
        return {}
    if path.stat().st_size > max_bytes:
        return {"note": f"File vượt quá {_format_bytes(max_bytes)}, bỏ qua tính hash tự động"}

    sha256 = hashlib.sha256()
    blake2b = hashlib.blake2b(digest_size=16)
    try:
        with open(path, "rb") as f:
            while chunk := f.read(65536):
                sha256.update(chunk)
                blake2b.update(chunk)
        return {
            "sha256": sha256.hexdigest(),
            "blake2b": blake2b.hexdigest(),
        }
    except OSError as exc:
        return {"error": str(exc)}


_BLOCKED_PREFIXES = (
    Path("/proc"),
    Path("/sys"),
    Path("/dev"),
    Path("/boot"),
    Path("/root"),
)
_BLOCKED_EXACT = (
    Path("/etc/shadow"),
    Path("/etc/gshadow"),
    Path("/etc/sudoers"),
)


class FileInspectorService:
    """Provides comprehensive file/folder properties matching and exceeding Windows Properties dialog."""

    @staticmethod
    def inspect(
        target_path: str,
        compute_hashes: bool = True,
        *,
        max_depth: int = 8,
        max_items: int = 25000,
        max_hash_bytes: int = 500 * 1024 * 1024,
        allowed_roots: list[Path] | None = None,
    ) -> dict[str, Any]:
        """Inspect file or directory metadata, sizes, permissions and checksums."""
        if not isinstance(target_path, str) or not target_path.strip() or any(c in target_path for c in "\x00\r\n"):
            return {"exists": False, "error": "Invalid target path"}
        raw_path = Path(target_path.strip()).expanduser()
        if ".." in raw_path.parts:
            return {"exists": False, "error": "Path traversal '..' is not allowed"}
        path = raw_path.resolve()
        if path == Path("/"):
            return {"exists": False, "error": "Refusing to inspect filesystem root '/'"}
        if any(path == p or path.is_relative_to(p) for p in _BLOCKED_PREFIXES) or path in _BLOCKED_EXACT:
            return {"exists": False, "error": f"Refusing sensitive system path: {path}"}
        if allowed_roots is not None:
            resolved_roots = [r.resolve() for r in allowed_roots]
            if not any(path == root or path.is_relative_to(root) for root in resolved_roots):
                return {"exists": False, "error": f"Path outside allowed directories: {path}"}
        if not path.exists():
            return {"exists": False, "error": f"Không tìm thấy tệp hoặc thư mục: {path}"}

        st = path.stat()
        mode = st.st_mode
        is_dir = path.is_dir()

        mime, _ = mimetypes.guess_type(str(path))
        if is_dir:
            file_type = "Folder / Directory"
        else:
            file_type = mime or ("Executable Binary" if (mode & stat.S_IXUSR) else "Document / File")

        # Permissions representation
        perm_octal = oct(stat.S_IMODE(mode))
        perm_human = stat.filemode(mode)

        # Timestamps
        ctime = datetime.datetime.fromtimestamp(st.st_ctime).strftime("%Y-%m-%d %H:%M:%S")
        mtime = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")

        # Bounded recursive size calculation for directory
        total_size = st.st_size
        item_count = 0
        truncated = False
        if is_dir:
            total_size = 0
            try:
                for dirpath, dirnames, filenames in os.walk(str(path), followlinks=False):
                    depth = len(Path(dirpath).relative_to(path).parts)
                    if depth >= max_depth:
                        dirnames[:] = []
                    for fname in filenames:
                        item_count += 1
                        if item_count > max_items:
                            item_count = max_items
                            truncated = True
                            break
                        try:
                            total_size += os.lstat(os.path.join(dirpath, fname)).st_size
                        except OSError:
                            pass
                    if truncated:
                        dirnames[:] = []
                        break
            except OSError:
                pass

        hashes = compute_file_hashes(path, max_bytes=max_hash_bytes) if (not is_dir and compute_hashes) else {}

        return {
            "exists": True,
            "name": path.name,
            "path": str(path),
            "parent_dir": str(path.parent),
            "is_dir": is_dir,
            "file_type": file_type,
            "size_bytes": total_size,
            "size_human": _format_bytes(total_size),
            "item_count": item_count if is_dir else 1,
            "truncated": truncated,
            "created_at": ctime,
            "modified_at": mtime,
            "permissions_octal": perm_octal,
            "permissions_human": perm_human,
            "hashes": hashes,
            "is_executable": bool(mode & stat.S_IXUSR),
            "is_hidden": path.name.startswith("."),
        }

