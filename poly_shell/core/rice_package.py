"""1-Click Rice package creation, inspection, and application (.alpora-rice)."""
from __future__ import annotations

import json
import re
import shutil
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

from .state import ConfigError, Paths, atomic_json, read_object, update_session

RICE_SCHEMA_VERSION = 1
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_THEME_BYTES = 1024 * 1024
MAX_WALLPAPER_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 40 * 1024 * 1024
_THEME_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_ALLOWED_WP_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})


def _validate_archive_members(tar: tarfile.TarFile) -> None:
    total_size = 0
    for member in tar.getmembers():
        if member.issym() or member.islnk() or member.ischr() or member.isblk() or member.isfifo():
            raise ConfigError(f"Unsafe special archive member: {member.name!r}")
        if member.size < 0:
            raise ConfigError(f"Invalid negative member size: {member.name!r}")
        total_size += member.size
        if total_size > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise ConfigError("Rice archive uncompressed size exceeds limit")


def _read_tar_member_bytes(tar: tarfile.TarFile, member: tarfile.TarInfo, max_bytes: int) -> bytes:
    if not member.isfile():
        raise ConfigError(f"Unsafe non-regular archive member: {member.name!r}")
    if member.size < 0 or member.size > max_bytes:
        raise ConfigError(f"Archive member {member.name!r} exceeds maximum allowed size")
    stream = tar.extractfile(member)
    if stream is None:
        raise ValueError(f"Unable to read {member.name} from archive")
    data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ConfigError(f"Archive member {member.name!r} exceeds maximum allowed size")
    return data


def _check_no_control_chars(node: Any) -> None:
    if isinstance(node, str):
        if any(c in node for c in "\0\r\n"):
            raise ConfigError("Control character not allowed in theme.json string values")
    elif isinstance(node, list):
        for item in node:
            _check_no_control_chars(item)
    elif isinstance(node, dict):
        for key, val in node.items():
            if not isinstance(key, str) or any(c in key for c in "\0\r\n"):
                raise ConfigError("Invalid key in theme.json")
            _check_no_control_chars(val)


def _validate_theme_payload(raw_bytes: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Invalid theme.json in rice package: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("theme.json must be a JSON object")
    ident = data.get("theme", data.get("id"))
    if not isinstance(ident, str) or not _THEME_ID_RE.fullmatch(ident):
        raise ConfigError("theme.json must contain a valid 'theme' or 'id' identifier")
    if "schemaVersion" in data and (type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1):
        raise ConfigError("Unsupported theme.json schemaVersion")
    if "colorsFromWallpaper" in data and type(data["colorsFromWallpaper"]) is not bool:
        raise ConfigError("theme.json colorsFromWallpaper must be a boolean")
    if "palette" in data:
        palette = data["palette"]
        if not isinstance(palette, dict) or not palette:
            raise ConfigError("theme.json palette must be a non-empty object")
        for key, val in palette.items():
            if not isinstance(key, str) or not _THEME_ID_RE.fullmatch(key):
                raise ConfigError("Invalid palette key in theme.json")
            if not isinstance(val, str) or not _HEX_COLOR_RE.fullmatch(val):
                raise ConfigError(f"Invalid hex color for palette.{key} in theme.json")
    if "swatches" in data:
        swatches = data["swatches"]
        if not isinstance(swatches, list) or any(
            not isinstance(c, str) or not _HEX_COLOR_RE.fullmatch(c) for c in swatches
        ):
            raise ConfigError("Invalid swatches array in theme.json")
    _check_no_control_chars(data)
    return data


def _apply_imported_theme(paths: Paths, theme_data: dict[str, Any]) -> None:
    """Persist and activate imported theme metadata without failing in headless environments."""
    from ..theming import themes

    ident = str(theme_data.get("theme") or theme_data.get("id") or "alpine")
    auto_colors = bool(theme_data.get("colorsFromWallpaper", True))
    is_known = ident in themes.IDS or (paths.config / "themes" / f"{ident}.json").is_file()
    if is_known:
        try:
            themes.apply_theme(paths, ident, automatic=auto_colors, activate=False)
            custom_palette = theme_data.get("palette")
            if isinstance(custom_palette, dict):
                app_path = paths.config / "appearance.json"
                existing = read_object(app_path) if app_path.exists() else {}
                appearance = dict(existing) if isinstance(existing, dict) else {}
                appearance["palette"] = custom_palette
                atomic_json(app_path, appearance)
                try:
                    update_session(paths)
                except (ConfigError, OSError):
                    pass
            if paths.config == Paths.current().config:
                doc = themes.load_theme(paths, ident)
                palette = custom_palette or doc.get("palette")
                if isinstance(palette, dict):
                    try:
                        themes.runtime_border(palette)
                    except (ConfigError, OSError):
                        pass
                    themes.notify_toolkit(paths, palette, doc.get("iconTheme", "Poly-Alpine"))
            return
        except (ConfigError, OSError):
            pass

    app_path = paths.config / "appearance.json"
    existing = read_object(app_path) if app_path.exists() else {}
    appearance = dict(existing) if isinstance(existing, dict) else {}
    appearance.update({
        "schemaVersion": 1,
        "theme": ident,
        "colorsFromWallpaper": auto_colors,
    })
    if "palette" in theme_data:
        appearance["palette"] = theme_data["palette"]
    atomic_json(app_path, appearance)
    try:
        update_session(paths)
    except (ConfigError, OSError):
        pass


def export_rice(
    paths: Paths,
    output_path: Path | str,
    name: str = "custom-rice",
    author: str = "ALPORA User",
    description: str = "ALPORA Desktop Rice Package",
) -> Path:
    """Bundle active theme, wallpaper, and configuration into an .alpora-rice archive."""
    for label, text in (("output_path", str(output_path)), ("name", name), ("author", author), ("description", description)):
        if any(c in text for c in "\0\r\n"):
            raise ConfigError(f"Control character not allowed in {label}")
    out = Path(output_path).expanduser()
    if not out.name.endswith(".alpora-rice") and not out.name.endswith(".tar.gz"):
        out = Path(f"{out}.alpora-rice")
    if out.is_symlink():
        raise ConfigError(f"Refusing to overwrite symlink for rice export: {out}")

    out.parent.mkdir(parents=True, exist_ok=True)
    if hasattr(paths, "runtime") and paths.runtime:
        paths.runtime.mkdir(parents=True, exist_ok=True)
        temp_dir = Path(tempfile.mkdtemp(prefix="rice-export-", dir=paths.runtime))
    else:
        temp_dir = Path(tempfile.mkdtemp(prefix="rice-export-"))

    try:
        manifest: dict[str, Any] = {
            "schemaVersion": RICE_SCHEMA_VERSION,
            "name": name,
            "author": author,
            "description": description,
            "timestamp": int(time.time()),
            "has_wallpaper": False,
            "theme": "alpine",
            "files": [],
        }

        # Check theme setting (prefer live appearance.json, fall back to theme.json)
        theme_candidates = []
        if hasattr(paths, "config"):
            theme_candidates = [paths.config / "appearance.json", paths.config / "theme.json"]
        for theme_file in theme_candidates:
            if theme_file.exists():
                try:
                    theme_data = json.loads(theme_file.read_text(encoding="utf-8"))
                    if isinstance(theme_data, dict):
                        manifest["theme"] = theme_data.get("theme", theme_data.get("id", "alpine"))
                        shutil.copy2(theme_file, temp_dir / "theme.json")
                        manifest["files"].append("theme.json")
                        break
                except (json.JSONDecodeError, OSError):
                    pass

        # Check wallpaper setting (canonical config/wallpaper.json {"image": ...}, fallback state/wallpaper.json)
        wp_candidates = []
        if hasattr(paths, "config"):
            wp_candidates.append(paths.config / "wallpaper.json")
        if hasattr(paths, "state"):
            wp_candidates.append(paths.state / "wallpaper.json")
        for wallpaper_file in wp_candidates:
            if wallpaper_file.exists():
                try:
                    wp_data = json.loads(wallpaper_file.read_text(encoding="utf-8"))
                    raw_wp = wp_data.get("image") or wp_data.get("path") or ""
                    if not isinstance(raw_wp, str) or not raw_wp.strip():
                        continue
                    current_wp = Path(raw_wp).expanduser().resolve()
                    if (
                        current_wp.exists()
                        and current_wp.is_file()
                        and current_wp.suffix.lower() in _ALLOWED_WP_SUFFIXES
                    ):
                        target_wp = temp_dir / f"wallpaper{current_wp.suffix.lower()}"
                        shutil.copy2(current_wp, target_wp)
                        manifest["has_wallpaper"] = True
                        manifest["wallpaper_file"] = target_wp.name
                        manifest["files"].append(target_wp.name)
                        break
                except (json.JSONDecodeError, OSError):
                    pass

        # Write manifest
        (temp_dir / "rice.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        # Create tarball
        with tarfile.open(out, "w:gz") as tar:
            for item in temp_dir.iterdir():
                tar.add(item, arcname=item.name)

        return out
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def inspect_rice(archive_path: Path | str) -> dict[str, Any]:
    """Inspect and return manifest data of an .alpora-rice bundle."""
    archive = Path(archive_path).expanduser()
    if archive.is_symlink():
        raise ConfigError(f"Refusing symlinked rice archive: {archive}")
    if not archive.exists() or not archive.is_file():
        raise FileNotFoundError(f"Rice archive not found: {archive}")

    with tarfile.open(archive, "r:gz") as tar:
        _validate_archive_members(tar)
        try:
            member = tar.getmember("rice.json")
        except KeyError as exc:
            raise ValueError("Corrupt archive: missing rice.json manifest") from exc

        raw_manifest = _read_tar_member_bytes(tar, member, MAX_MANIFEST_BYTES)
        try:
            manifest = json.loads(raw_manifest.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConfigError(f"Corrupt archive: invalid rice.json manifest: {exc}") from exc
        if not isinstance(manifest, dict):
            raise ConfigError("Corrupt archive: rice.json must be a JSON object")
        manifest["archive_size_bytes"] = archive.stat().st_size
        return manifest


def import_rice(paths: Paths, archive_path: Path | str, apply: bool = True) -> dict[str, Any]:
    """Extract and optionally apply a rice archive."""
    archive = Path(archive_path).expanduser()
    manifest = inspect_rice(archive)

    if not apply:
        return {"status": "preview", "manifest": manifest}

    paths.config.mkdir(parents=True, exist_ok=True)
    paths.state.mkdir(parents=True, exist_ok=True)

    applied_wp: Path | None = None
    with tarfile.open(archive, "r:gz") as tar:
        _validate_archive_members(tar)
        # Extract and validate theme
        try:
            theme_member = tar.getmember("theme.json")
            raw_theme = _read_tar_member_bytes(tar, theme_member, MAX_THEME_BYTES)
            theme_data = _validate_theme_payload(raw_theme)
            atomic_json(paths.config / "theme.json", theme_data)
            _apply_imported_theme(paths, theme_data)
        except KeyError:
            pass

        # Extract wallpaper safely (prevent path traversal via manifest wallpaper_file)
        wp_name = manifest.get("wallpaper_file")
        if isinstance(wp_name, str) and wp_name.strip():
            safe_wp_name = Path(wp_name).name
            if safe_wp_name in ("", ".", "..") or safe_wp_name != wp_name.strip():
                raise ConfigError(f"Unsafe wallpaper filename in rice package: {wp_name!r}")
            if Path(safe_wp_name).suffix.lower() not in _ALLOWED_WP_SUFFIXES:
                raise ConfigError(f"Unsupported wallpaper format in rice package: {safe_wp_name!r}")
            try:
                wp_member = tar.getmember(safe_wp_name)
                wp_bytes = _read_tar_member_bytes(tar, wp_member, MAX_WALLPAPER_BYTES)
                wp_dir = (paths.state / "wallpapers").resolve()
                wp_dir.mkdir(parents=True, exist_ok=True)
                dest_wp = (wp_dir / safe_wp_name).resolve()
                if not dest_wp.is_relative_to(wp_dir) or (wp_dir / safe_wp_name).is_symlink():
                    raise ConfigError(f"Unsafe wallpaper destination path: {wp_name!r}")
                dest_wp.write_bytes(wp_bytes)
                atomic_json(paths.config / "wallpaper.json", {"image": str(dest_wp)})
                applied_wp = dest_wp
            except KeyError:
                pass

    if applied_wp is not None and paths.config == Paths.current().config:
        try:
            from ..system.desktop import wallpaper as apply_wallpaper

            apply_wallpaper(paths, str(applied_wp))
        except (ConfigError, OSError):
            pass

    return {"status": "applied", "manifest": manifest}
