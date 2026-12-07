"""Power and battery service managing power profiles and Caffeine idle inhibition."""
import logging

from ..adapters.base import SafeRunner
from ..contracts.hardware import PowerStateDTO
from ..core.service import BaseService
from ..core.state import Paths
from ..system.desktop import is_caffeine_active
from ..system.desktop import set_caffeine as apply_caffeine

logger = logging.getLogger(__name__)


class PowerService(BaseService):
    """Encapsulates system power profiles, battery state, and idle inhibitor."""

    def __init__(self, paths: Paths | None = None):
        super().__init__("power")
        self.paths = paths or Paths.current()

    def health_check(self) -> bool:
        return SafeRunner.is_available("powerprofilesctl") or SafeRunner.is_available("upower")

    def get_state(self) -> PowerStateDTO:
        is_caffeine = is_caffeine_active(self.paths)
        current_profile = "balanced"
        if SafeRunner.is_available("powerprofilesctl"):
            res = SafeRunner.run(["powerprofilesctl", "get"], timeout=2.0)
            if res.returncode == 0 and res.stdout.strip():
                current_profile = res.stdout.strip()

        return PowerStateDTO(
            profile=current_profile,
            caffeine=is_caffeine,
            caffeine_available=True,
        )

    def toggle_caffeine(self) -> bool:
        """Toggle Caffeine idle inhibition and return the new state."""
        return self.set_caffeine(not self.get_state().caffeine)

    def set_caffeine(self, enabled: bool) -> bool:
        return apply_caffeine(self.paths, enabled)

    def set_profile(self, profile: str) -> bool:
        safe_profiles = {"balanced", "power-saver", "performance"}
        if profile not in safe_profiles:
            return False
        res = SafeRunner.run(["powerprofilesctl", "set", profile], timeout=3.0)
        return res.returncode == 0

