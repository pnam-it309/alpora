"""Contracts and Data Transfer Objects (DTO) for ALPORA."""
from .base import BaseDTO, ResponseDTO, ShellEventEnvelope
from .compositor import (
    AppUsageDTO,
    ProcessDTO,
    WellbeingSummaryDTO,
    WindowDTO,
    WorkspaceDTO,
)
from .hardware import (
    AudioDeviceDTO,
    AudioStateDTO,
    DisplayStateDTO,
    NetworkStateDTO,
    PowerStateDTO,
    WifiNetworkDTO,
)

__all__ = [
    "AppUsageDTO",
    "AudioDeviceDTO",
    "AudioStateDTO",
    "BaseDTO",
    "DisplayStateDTO",
    "NetworkStateDTO",
    "PowerStateDTO",
    "ProcessDTO",
    "ResponseDTO",
    "ShellEventEnvelope",
    "WellbeingSummaryDTO",
    "WifiNetworkDTO",
    "WindowDTO",
    "WorkspaceDTO",
]
