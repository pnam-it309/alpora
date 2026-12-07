"""Audio subsystem adapter for volume and player control via SafeRunner."""
from __future__ import annotations

import json
import re
import time

from .base import SafeRunner

_SAFE_PACTL_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:@/+=,-]{1,200}$")


class AudioAdapter:
    """Encapsulates system audio controls (wpctl, pactl, playerctl)."""

    _cached_volume: float = 0.0
    _volume_cached_at: float = 0.0

    @classmethod
    def is_available(cls) -> bool:
        return SafeRunner.is_available("wpctl") or SafeRunner.is_available("pactl")

    @classmethod
    def get_volume(cls) -> float:
        """Query default sink volume (0.0 to 1.0) using wpctl with TTL caching."""
        if not SafeRunner.is_available("wpctl"):
            return 0.0

        now = time.monotonic()
        if (now - cls._volume_cached_at) < 0.25:
            return cls._cached_volume
        res = SafeRunner.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=3.0)
        if res.returncode == 0 and res.stdout.strip():
            parts = res.stdout.strip().split()
            if len(parts) >= 2:
                try:
                    vol = float(parts[1])
                    cls._cached_volume = vol
                    cls._volume_cached_at = now
                    return vol
                except ValueError:
                    pass
        return cls._cached_volume

    @classmethod
    def is_muted(cls) -> bool:
        """Query whether default audio sink is muted via wpctl."""
        if not SafeRunner.is_available("wpctl"):
            return False
        res = SafeRunner.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=3.0)
        return res.returncode == 0 and "[MUTED]" in res.stdout

    @classmethod
    def set_volume(cls, percent: int) -> bool:
        """Set default sink volume (0 to 150%)."""
        val = max(0, min(150, int(percent)))
        cls._cached_volume = val / 100.0
        cls._volume_cached_at = time.monotonic()
        res = SafeRunner.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{val}%"], timeout=3.0)
        return res.returncode == 0

    @classmethod
    def toggle_mute(cls) -> bool:
        """Toggle mute on default audio sink."""
        cls._volume_cached_at = 0.0  # invalidate cache
        res = SafeRunner.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], timeout=3.0)
        return res.returncode == 0

    @classmethod
    def player_control(cls, action: str) -> bool:
        """Send playback command via playerctl (play-pause, next, previous, stop)."""
        safe_actions = {"play-pause", "next", "previous", "play", "pause", "stop"}
        if action not in safe_actions:
            return False
        res = SafeRunner.run(["playerctl", action], timeout=3.0)
        return res.returncode == 0

    @classmethod
    def list_card_profiles(cls) -> list[dict]:
        """List PipeWire/PulseAudio cards and selectable profiles (including Bluetooth A2DP/HSP)."""
        if not SafeRunner.is_available("pactl"):
            return []
        res = SafeRunner.run(["pactl", "-j", "list", "cards"], timeout=4.0)
        if res.returncode != 0 or not res.stdout.strip():
            return []
        try:
            raw_cards = json.loads(res.stdout)
        except json.JSONDecodeError:
            return []
        if not isinstance(raw_cards, list):
            return []
        cards: list[dict] = []
        for card in raw_cards:
            if not isinstance(card, dict):
                continue
            name = str(card.get("name") or "").strip()
            if not name:
                continue
            props = card.get("properties") if isinstance(card.get("properties"), dict) else {}
            desc = str(
                props.get("device.description")
                or props.get("device.alias")
                or props.get("api.bluez5.address")
                or name
            ).strip()
            is_bt = (
                "bluez" in name.lower()
                or props.get("device.api") == "bluez5"
                or props.get("device.bus") == "bluetooth"
            )
            active = str(card.get("active_profile") or "").strip()
            raw_profiles = card.get("profiles") if isinstance(card.get("profiles"), dict) else {}
            profiles: list[dict] = []
            for pname, pinfo in raw_profiles.items():
                if not isinstance(pinfo, dict):
                    continue
                avail = str(pinfo.get("available", "yes")).strip().lower() != "no"
                if not avail and pname != active:
                    continue
                profiles.append({
                    "name": str(pname),
                    "description": str(pinfo.get("description") or pname),
                    "available": avail,
                    "active": str(pname) == active,
                })
            cards.append({
                "name": name,
                "description": desc,
                "is_bluetooth": is_bt,
                "active_profile": active,
                "profiles": profiles,
            })
        cards.sort(key=lambda item: (not item["is_bluetooth"], item["description"].lower()))
        return cards

    @classmethod
    def set_card_profile(cls, card_name: str, profile_name: str) -> bool:
        """Switch an audio card's active PipeWire/PulseAudio profile via pactl."""
        if not isinstance(card_name, str) or not isinstance(profile_name, str):
            return False
        card = card_name.strip()
        profile = profile_name.strip()
        if not card or not profile or card.startswith("-") or profile.startswith("-"):
            return False
        if not _SAFE_PACTL_TOKEN_RE.match(card) or not _SAFE_PACTL_TOKEN_RE.match(profile):
            return False
        res = SafeRunner.run(["pactl", "set-card-profile", card, profile], timeout=4.0)
        return res.returncode == 0
