"""Small adapters for desktop tools without QML service bindings."""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from ..adapters.base import SafeRunner
from ..core.state import (
    ConfigError,
    atomic_json,
    read_object,
    settings_for,
    state_lock,
    update_session,
    validate_font_name,
    validate_touchpad_payload,
)
from .desktop_wallpaper import apply_animated_wallpaper, apply_wallpaper
from .desktop_wallpaper import validate_transition as validate_transition
from .network_controls import connect_wifi, hotspot_status, set_hotspot
from .radios_power import power_status, radio_status, set_airplane, set_profile
from .systemd import (
    WALLPAPER_ENV_KEYS,
    build_systemd_run_command,
    forward_session_env,
    is_caffeine_active,
    is_caffeine_pid_alive,
)

ALLOWED_COMMAND_BINARIES = {
    "brightnessctl",
    "bluetoothctl",
    "rfkill",
    "makoctl",
    "hyprsunset",
    "hyprctl",
    "nmcli",
    "pgrep",
    "swaybg",
    "wpctl",
    "powerprofilesctl",
    "systemctl",
    "systemd-run",
    "awww",
    "swww",
    "ip",
}


def command(args, *, check=True):
    if not isinstance(args, (list, tuple)) or not args:
        raise ConfigError("Invalid command arguments: must be non-empty sequence")
    binary = str(args[0])
    if binary not in ALLOWED_COMMAND_BINARIES:
        raise ConfigError(f"Unauthorized command binary: {binary}")
    clean_args = []
    for arg in args:
        s = str(arg)
        if "\x00" in s or "\r" in s or "\n" in s:
            raise ConfigError("Invalid control character in command argument")
        clean_args.append(s)
    result = SafeRunner.run(clean_args, timeout=5.0)
    if check and result.returncode:
        raise ConfigError((result.stderr or result.stdout).strip() or f"{binary} failed")
    return result


def backlight_device(root=Path("/sys/class/backlight")):
    for path in sorted(root.iterdir()) if root.exists() else []:
        try:
            maximum = int((path / "max_brightness").read_text())
            current = int((path / "brightness").read_text())
            if maximum > 0:
                return path.name, max(0, min(100, round(current / maximum * 100)))
        except (OSError, ValueError):
            continue
    return None, 0


def status(paths):
    device, hw_brightness = backlight_device()
    dnd = command(["makoctl", "mode"], check=False) if shutil.which("makoctl") else None
    preference = paths.state / "desktop.json"
    saved = read_object(preference) if preference.exists() else {}
    has_hw = bool(device and shutil.which("brightnessctl"))
    sw_brightness = saved.get("softwareBrightness", saved.get("brightness", 100))
    brightness = hw_brightness if has_hw else sw_brightness
    return {
        "brightnessAvailable": True,
        "brightnessType": "hardware" if has_hw else "software",
        "brightness": brightness,
        "dndAvailable": bool(dnd and dnd.returncode == 0),
        "dnd": bool(dnd and "do-not-disturb" in dnd.stdout.split()),
        "nightLightAvailable": bool(shutil.which("hyprsunset")),
        "nightLight": bool(saved.get("nightLight", False)),
        **power_status(command),
        **radio_status(),
        **hotspot_status(paths, run_command=command),
        "airplaneManaged": (paths.state / "airplane-restore.json").exists(),
        "caffeineAvailable": True,
        "caffeine": is_caffeine_active(paths),
        "gameMode": (paths.state / "gamemode.active").exists(),
        "phoneAvailable": bool(shutil.which("kdeconnect-cli")),
        "locale": read_object(paths.config / "settings.json").get("locale", "en")
        if (paths.config / "settings.json").exists()
        else "en",
    }


def set_night_light(paths, enabled):
    if not shutil.which("hyprsunset"):
        raise ConfigError("Night Light requires hyprsunset")
    # The process starts with identity colors. Its IPC can then change temperature.
    alive = command(["pgrep", "-u", str(os.getuid()), "-x", "hyprsunset"], check=False)
    if alive.returncode:
        paths.state.mkdir(parents=True, exist_ok=True)
        if shutil.which("systemd-run"):
            env = forward_session_env((*WALLPAPER_ENV_KEYS, "HYPRLAND_INSTANCE_SIGNATURE"))
            command(
                build_systemd_run_command(
                    "poly-shell-hyprsunset",
                    ["hyprsunset", "--identity"],
                    slice_name="session.slice",
                    part_of_graphical=True,
                    description="ALPORA Night Light Daemon",
                    env=env,
                )
            )
        else:
            with (paths.state / "hyprsunset.log").open("a") as log:
                subprocess.Popen(["hyprsunset", "--identity"], stdout=log, stderr=log, start_new_session=True)
        for _ in range(25):
            response = command(["hyprctl", "hyprsunset", "profile"], check=False)
            if response.returncode == 0 and "error" not in response.stdout.lower():
                break
            time.sleep(0.05)
    args = ["hyprctl", "hyprsunset", "temperature", "4500"] if enabled else ["hyprctl", "hyprsunset", "identity"]
    response = command(args)
    if any(word in response.stdout.lower() for word in ("error", "not found", "couldn't")):
        raise ConfigError(response.stdout.strip())
    atomic_json(paths.state / "desktop.json", {"nightLight": enabled})


def set_caffeine(paths, enabled):
    active_marker = paths.state / "caffeine.active"
    pid_file = paths.state / "caffeine.pid"
    unit_marker = paths.state / "caffeine.unit"
    unit_name = "poly-shell-caffeine.service"
    paths.state.mkdir(parents=True, exist_ok=True)
    if enabled:
        if not active_marker.exists():
            active_marker.touch()
        inhibit_cmd = [
            "systemd-inhibit",
            "--what=idle:sleep",
            "--who=ALPORA",
            "--why=Caffeine active",
            "sleep",
            "infinity",
        ]
        already_alive = is_caffeine_active(paths) and (unit_marker.exists() or pid_file.exists())
        if not already_alive and shutil.which("systemd-inhibit"):
            if shutil.which("systemd-run"):
                try:
                    command(
                        build_systemd_run_command(
                            unit_name,
                            inhibit_cmd,
                            slice_name="session.slice",
                            part_of_graphical=True,
                            exit_type_cgroup=True,
                            description="ALPORA Caffeine Idle Inhibitor",
                        )
                    )
                    unit_marker.write_text(unit_name, encoding="utf-8")
                    pid_file.unlink(missing_ok=True)
                    return True
                except Exception:
                    pass
            try:
                proc = subprocess.Popen(
                    inhibit_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
                )
                pid_file.write_text(str(proc.pid), encoding="utf-8")
            except Exception:
                pass
        return True

    active_marker.unlink(missing_ok=True)
    if unit_marker.exists():
        stored_unit = unit_marker.read_text(encoding="utf-8", errors="ignore").strip() or unit_name
        command(["systemctl", "--user", "stop", stored_unit], check=False)
        unit_marker.unlink(missing_ok=True)
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            if is_caffeine_pid_alive(pid):
                os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        pid_file.unlink(missing_ok=True)
    return False


def restore_desktop(paths):
    """Reapply our saved Night Light preference when the shell starts."""
    preference = paths.state / "desktop.json"
    if preference.exists() and read_object(preference).get("nightLight") is True:
        with state_lock(paths):
            set_night_light(paths, True)


VALID_CONTROL_ACTIONS = {
    "status": "status",
    "brightness": "brightness",
    "bluetooth": "bluetooth",
    "dnd": "dnd",
    "nightlight": "nightlight",
    "power-profile": "power-profile",
    "airplane": "airplane",
    "hotspot": "hotspot",
    "wifi-connect": "wifi-connect",
    "ui-scale": "ui-scale",
    "touchpad": "touchpad",
    "font": "font",
    "caffeine": "caffeine",
    "gamemode": "gamemode",
    "phone": "phone",
    "locale": "locale",
}


def control(paths, action, value=None):
    safe_action = VALID_CONTROL_ACTIONS.get(str(action))
    if not safe_action:
        raise ConfigError(f"Unknown or unsupported control action: {action}")
    if safe_action == "status":
        return status(paths)
    if safe_action == "brightness":
        try:
            percentage = int(value)
        except (ValueError, TypeError) as exc:
            raise ConfigError("Brightness must be an integer") from exc
        if not 5 <= percentage <= 100:
            raise ConfigError("Brightness must be between 5 and 100")
        device, _ = backlight_device()
        if not device:
            raise ConfigError("No controllable display backlight found")
        clean_device = re.sub(r"[^a-zA-Z0-9_-]", "", str(device))
        if not clean_device or clean_device.startswith("-"):
            raise ConfigError("Invalid backlight device")
        command(["brightnessctl", "-d", clean_device, "set", f"{percentage}%"])
        preference = paths.state / "desktop.json"
        saved = read_object(preference) if preference.exists() else {}
        saved["softwareBrightness"] = percentage
        saved["brightness"] = percentage
        atomic_json(preference, saved)
        try:
            from .indicators import show_indicator

            show_indicator("brightness")
        except Exception:
            pass
        return {"success": True, "brightness": percentage}
    elif safe_action == "bluetooth":
        if value not in ("on", "off"):
            raise ConfigError("Bluetooth state must be on or off")
        safe_val = "on" if value == "on" else "off"
        if safe_val == "on":
            command(["rfkill", "unblock", "bluetooth"])
        command(["bluetoothctl", "--timeout", "3", "power", safe_val])
        if safe_val == "off":
            command(["rfkill", "block", "bluetooth"])
    elif safe_action == "dnd":
        command(["makoctl", "mode", "-t", "do-not-disturb"])
    elif safe_action == "caffeine":
        with state_lock(paths):
            current = (paths.state / "caffeine.active").exists()
            target = not current if value in (None, "", "toggle") else (value in (True, "true", "on", "1"))
            set_caffeine(paths, target)
            return {"caffeine": target}
    elif safe_action == "nightlight":
        with state_lock(paths):
            set_night_light(paths, not status(paths)["nightLight"])
    elif safe_action == "power-profile":
        set_profile(value, command)
    elif safe_action == "airplane":
        safe_val = "on" if value == "on" else "off" if value == "off" else None
        if not safe_val:
            raise ConfigError("Airplane mode: only 'on' and 'off' are supported")
        set_airplane(paths, safe_val, command)
    elif safe_action == "hotspot":
        with state_lock(paths):
            set_hotspot(
                paths,
                value,
                run_command=command,
                status_fn=lambda p: hotspot_status(p, run_command=command),
                write_json=atomic_json,
            )
    elif safe_action == "gamemode":
        from ..services.game_mode import GameModeService

        srv = GameModeService(paths)
        if value in ("on", "true", "1"):
            srv.enable()
        elif value in ("off", "false", "0"):
            srv.disable()
        else:
            srv.toggle()
        return {"gameMode": srv.get_state().enabled}
    elif safe_action == "phone":
        from ..services.phone_service import PhoneService

        psrv = PhoneService(paths)
        if value == "ring":
            return {"ring": psrv.ring_device()}
        elif value == "ping":
            return {"ping": psrv.send_ping()}
        elif value == "clip":
            return {"clip": psrv.share_clipboard()}
        return {"available": psrv.health_check(), "devices": [d.to_dict() for d in psrv.get_devices()]}
    elif safe_action == "wifi-connect":
        return connect_wifi(value, run_command=command)
    elif action == "ui-scale":
        try:
            scale = round(float(value), 2)
        except (ValueError, TypeError) as exc:
            raise ConfigError("Scale must be a number") from exc
        if not 0.5 <= scale <= 3.0:
            raise ConfigError("Scale must be between 0.5 and 3.0")
        with state_lock(paths):
            data = settings_for(paths)
            data.setdefault("bar", {})["uiScale"] = scale
            atomic_json(paths.config / "settings.json", data)
        update_session(paths)
    elif safe_action == "touchpad":
        try:
            raw_payload = json.loads(value) if isinstance(value, str) else value
        except Exception as exc:
            raise ConfigError("Touchpad config must be valid JSON") from exc
        payload = validate_touchpad_payload(raw_payload)
        with state_lock(paths):
            data = settings_for(paths)
            data.setdefault("input", {}).setdefault("touchpad", {}).update(payload)
            atomic_json(paths.config / "settings.json", data)
        try:
            for k, v in payload.items():
                if k == "tapToClick":
                    command(["hyprctl", "keyword", "input:touchpad:tap-to-click", "1" if v else "0"], check=False)
                elif k == "naturalScroll":
                    command(["hyprctl", "keyword", "input:touchpad:natural_scroll", "1" if v else "0"], check=False)
                elif k == "disableWhileTyping":
                    command(
                        ["hyprctl", "keyword", "input:touchpad:disable_while_typing", "1" if v else "0"], check=False
                    )
                elif k == "sensitivity":
                    command(["hyprctl", "keyword", "input:sensitivity", f"{v:.2f}"], check=False)
                elif k == "scrollFactor":
                    command(["hyprctl", "keyword", "input:touchpad:scroll_factor", f"{v:.2f}"], check=False)
        except Exception:
            pass
        update_session(paths)
    elif safe_action == "font":
        font_name = validate_font_name(value)
        with state_lock(paths):
            data = settings_for(paths)
            data.setdefault("bar", {})["fontFamily"] = font_name
            atomic_json(paths.config / "settings.json", data)
        update_session(paths)
    elif safe_action == "locale":
        from ..core.i18n import supported_locales

        new_locale = str(value).strip().lower()
        if new_locale not in supported_locales():
            raise ConfigError(f"Unsupported locale: {new_locale}. Supported: {supported_locales()}")
        with state_lock(paths):
            data = settings_for(paths)
            data["locale"] = new_locale
            atomic_json(paths.config / "settings.json", data)
        update_session(paths)
    else:
        raise ConfigError("Unsupported desktop action")
    return status(paths)


def wallpaper(paths, image=None, *, reset=False):
    with state_lock(paths):
        return _wallpaper(paths, image, reset=reset)


def _animated_wallpaper(paths, image, saved, transition, seed=None):
    return apply_animated_wallpaper(sys.modules[__name__], paths, image, saved, transition, seed)


def _wallpaper(paths, image=None, *, reset=False, quiet=False, transition=None, seed=None):
    return apply_wallpaper(
        sys.modules[__name__],
        paths,
        image,
        reset=reset,
        quiet=quiet,
        transition=transition,
        seed=seed,
    )
