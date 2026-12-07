"""Network domain service managing Wi-Fi, Ethernet, and Radio state."""
import logging

from ..adapters.network import NetworkAdapter
from ..contracts.hardware import NetworkStateDTO
from ..core.service import BaseService

logger = logging.getLogger(__name__)


class NetworkService(BaseService):
    """Encapsulates system network connectivity and radio devices."""

    def __init__(self):
        super().__init__("network")
        self._adapter = NetworkAdapter

    def health_check(self) -> bool:
        return self._adapter.is_nm_available() or self._adapter.is_rfkill_available()

    def get_state(self) -> NetworkStateDTO:
        radio = self._adapter.get_radio_status()
        conn = self._adapter.get_connection_status()
        return NetworkStateDTO(
            connectivity=conn.get("connectivity", "none"),
            wifi_enabled=radio.get("wifi", False),
            wifi_connected=conn.get("wifi_connected", False),
        )

    def set_wifi(self, enabled: bool) -> bool:
        return self._adapter.set_wifi_enabled(enabled)

    def set_airplane(self, enabled: bool) -> bool:
        return self._adapter.block_rfkill("all", enabled)

