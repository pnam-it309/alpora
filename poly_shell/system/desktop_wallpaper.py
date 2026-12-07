"""Wallpaper management helpers (swaybg static & awww/swww animated transitions)."""
from __future__ import annotations

import math
import signal
import uuid
from pathlib import Path
from typing import Any

from ..core.state import ROOT, ConfigError
from .systemd import WALLPAPER_ENV_KEYS, build_systemd_run_command, forward_session_env


def validate_transition(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if value == "fade" or (isinstance(value, dict) and value.get("type") == "fade"):
        return {"type": "fade"}
    if not isinstance(value, dict) or set(value) != {"x", "y"}:
        raise ConfigError("Invalid wallpaper origin point")
    for coordinate in value.values():
        if type(coordinate) not in (int, float) or not math.isfinite(coordinate) or not 0 <= coordinate <= 1:
            raise ConfigError("Wallpaper origin point must be inside screen")
    return value


def _resolve_animated_bins(desktop_mod: Any) -> tuple[str | None, str | None]:
    def executable(name: str) -> str | None:
        local = Path.home() / ".local/bin" / name
        return desktop_mod.shutil.which(name) or (str(local) if local.is_file() else None)

    return executable("awww") or executable("swww"), executable("awww-daemon") or executable("swww-daemon")


def _send_animated(desktop_mod: Any, client: str, image_path: str | Path, origin: dict[str, Any] | None = None) -> None:
    transition_type = "none"
    if origin:
        if isinstance(origin, dict) and origin.get("type") == "fade":
            transition_type = "fade"
        elif isinstance(origin, dict) and "x" in origin:
            transition_type = "grow"
    args = [client, "img", str(image_path), "--resize", "crop", "--transition-type", transition_type]
    if transition_type == "grow" and origin is not None:
        # Explicit decimals distinguish relative coordinates from pixel values.
        args += [
            "--transition-pos",
            f"{origin['x']:.6f},{origin['y']:.6f}",
            "--invert-y",
            "--transition-duration",
            "1.4",
            "--transition-fps",
            "60",
            "--transition-bezier",
            "0.22,0.8,0.22,1",
        ]
    elif transition_type == "fade":
        args += ["--transition-duration", "0.25", "--transition-fps", "60"]
    desktop_mod.command(args)


def _stop_swaybg(desktop_mod: Any, previous: Any) -> None:
    for value in previous.stdout.split():
        try:
            desktop_mod.os.kill(int(value), signal.SIGTERM)
        except ProcessLookupError:
            pass


def apply_animated_wallpaper(
    desktop_mod: Any,
    paths: Any,
    image: Path,
    saved: dict[str, Any],
    transition: dict[str, Any] | None,
    seed: str | Path | None = None,
) -> None:
    client, daemon = _resolve_animated_bins(desktop_mod)
    if not client or not daemon:
        raise ConfigError("awww (or swww) required for wallpaper animation")
    started = False
    if desktop_mod.command([client, "query"], check=False).returncode:
        launch = build_systemd_run_command(
            "poly-shell-animated-wallpaper",
            [daemon, "--no-cache"],
            slice_name="session.slice",
            part_of_graphical=True,
            env=forward_session_env(WALLPAPER_ENV_KEYS),
        )
        desktop_mod.command(launch)
        started = True
        for _ in range(40):
            if not desktop_mod.command([client, "query"], check=False).returncode:
                break
            desktop_mod.time.sleep(0.05)
        else:
            desktop_mod.command(["systemctl", "--user", "stop", "poly-shell-animated-wallpaper"], check=False)
            raise ConfigError("Failed to start wallpaper animation")
    old_image = seed or saved.get("image")
    uid_str = str(desktop_mod.os.getuid()) if hasattr(desktop_mod.os, "getuid") else "1000"
    previous = desktop_mod.command(["pgrep", "-u", uid_str, "-x", "swaybg"], check=False)
    try:
        if (started or seed is not None) and old_image and Path(old_image).is_file():
            _send_animated(desktop_mod, client, old_image)
        _send_animated(desktop_mod, client, image, transition)
        desktop_mod.atomic_json(paths.config / "wallpaper.json", {"image": str(image), "renderer": "animated"})
    except Exception:
        if started:
            desktop_mod.command(["systemctl", "--user", "stop", "poly-shell-animated-wallpaper"], check=False)
        elif old_image and Path(old_image).is_file():
            _send_animated(desktop_mod, client, old_image)
        raise
    _stop_swaybg(desktop_mod, previous)


def apply_wallpaper(
    desktop_mod: Any,
    paths: Any,
    image: str | Path | None = None,
    *,
    reset: bool = False,
    quiet: bool = False,
    transition: Any = None,
    seed: str | Path | None = None,
) -> None:
    transition = validate_transition(transition)
    preference = paths.config / "wallpaper.json"
    previous_saved = desktop_mod.read_object(preference) if preference.exists() else {}
    saved = desktop_mod.read_object(preference) if preference.exists() and not reset and image is None else {}
    resolved = Path(image or saved.get("image") or ROOT / "assets/wallpapers/alpine-dawn.png").expanduser().resolve()
    if resolved.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp") or not resolved.is_file():
        raise ConfigError("Select an existing PNG, JPG, or WebP image")
    if not resolved.exists():
        raise ConfigError(f"Wallpaper is missing: {resolved}")
    if transition is not None or previous_saved.get("renderer") == "animated":
        from ..core.state import settings_for

        if settings_for(paths).get("reducedMotion"):
            transition = None
        try:
            apply_animated_wallpaper(desktop_mod, paths, resolved, previous_saved, transition, seed)
            return
        except ConfigError:
            # Fallback to static wallpaper when animated renderer (awww/swww) is not available
            pass
    uid_str = str(desktop_mod.os.getuid()) if hasattr(desktop_mod.os, "getuid") else "1000"
    previous = desktop_mod.command(["pgrep", "-u", uid_str, "-x", "swaybg"], check=False)
    # A detached child still belongs to the settings service's cgroup. Give the
    # renderer its own session.slice unit so closing settings cannot kill it
    # and app-tier OOM pressure targets apps before desktop chrome.
    unit = "poly-shell-wallpaper-" + uuid.uuid4().hex
    launch = build_systemd_run_command(
        unit,
        ["swaybg", "-i", str(resolved), "-m", "fill"],
        slice_name="session.slice",
        part_of_graphical=True,
        description="Poly Shell Wallpaper",
        env=forward_session_env(WALLPAPER_ENV_KEYS),
    )
    desktop_mod.command(launch)
    try:
        desktop_mod.time.sleep(0.25)
        active = desktop_mod.command(["systemctl", "--user", "is-active", "--quiet", unit], check=False)
        if active.returncode:
            raise ConfigError(
                "Failed to start wallpaper; previous background preserved. "
                "Details: journalctl --user -u " + unit
            )
        desktop_mod.atomic_json(preference, {"image": str(resolved)})
    except Exception:
        desktop_mod.command(["systemctl", "--user", "stop", unit], check=False)
        raise
    _stop_swaybg(desktop_mod, previous)
    if not quiet:
        print(f"Static wallpaper: {resolved}")
