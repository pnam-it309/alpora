"""System and hardware adapters for ALPORA."""
import os

from .audio import AudioAdapter
from .base import SafeRunner
from .compositor_base import BaseCompositorAdapter
from .generic_wlroots import GenericWlrootsAdapter
from .hyprland import HyprlandAdapter
from .network import NetworkAdapter


def get_compositor_adapter() -> type[BaseCompositorAdapter]:
    """Resolve active compositor adapter based on environment and available tools."""
    current_desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    if "hyprland" in current_desktop:
        return HyprlandAdapter
    if (
        "sway" in current_desktop
        or "niri" in current_desktop
        or os.environ.get("SWAYSOCK")
        or os.environ.get("NIRI_SOCKET")
    ) and GenericWlrootsAdapter.is_available():
        return GenericWlrootsAdapter
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return HyprlandAdapter
    if HyprlandAdapter.is_available():
        return HyprlandAdapter
    if GenericWlrootsAdapter.is_available():
        return GenericWlrootsAdapter
    return HyprlandAdapter


__all__ = [
    "AudioAdapter",
    "BaseCompositorAdapter",
    "GenericWlrootsAdapter",
    "HyprlandAdapter",
    "NetworkAdapter",
    "SafeRunner",
    "get_compositor_adapter",
]
