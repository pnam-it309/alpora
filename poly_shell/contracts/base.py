"""Base DTO, Event Envelope and Serialization for ALPORA IPC."""
import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class BaseDTO:
    """Base class for all Data Transfer Objects with validation and serialization."""

    def to_dict(self) -> dict[str, Any]:
        """Convert DTO to native python dict."""
        return asdict(self)

    def to_json(self) -> str:
        """Convert DTO to clean JSON string."""
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        """Instantiate DTO from dictionary, ignoring extraneous fields for forward compatibility."""
        if not isinstance(data, dict):
            raise ValueError(f"Expected dict for {cls.__name__}, got {type(data).__name__}")
        valid_fields = cls.__dataclass_fields__.keys()
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


@dataclass
class ResponseDTO(BaseDTO):
    """Standardized response structure for IPC calls."""

    success: bool
    data: Any = field(default_factory=dict)
    error: str | None = None
    code: int = 0
    id: str | None = None


@dataclass
class ShellEventEnvelope(BaseDTO):
    """Standardized event packet broadcast over socket / IPC stream."""

    domain: str
    event: str
    data: dict[str, Any] = field(default_factory=dict)
    version: str = "1.0"
    timestamp: float = field(default_factory=time.time)

