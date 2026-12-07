"""Bluetooth device discovery, connection, and pairing management service."""
from __future__ import annotations

import logging
import re
import subprocess
import threading
from typing import Any

from ..adapters.base import SafeRunner
from ..contracts.base import ShellEventEnvelope

logger = logging.getLogger(__name__)


class BluetoothService:
    """Encapsulates bluetoothctl operations for discovery, pairing, and connections."""

    _scan_lock = threading.Lock()
    _scan_proc: subprocess.Popen[str] | None = None

    @classmethod
    def get_status(cls) -> dict[str, Any]:
        """Query adapter powered, discoverable, and discovering states."""
        if not SafeRunner.is_available("bluetoothctl"):
            return {
                "available": False,
                "powered": False,
                "discoverable": False,
                "discovering": False,
            }
        proc = SafeRunner.run(["bluetoothctl", "--timeout", "3", "show"], timeout=3.0)
        powered = proc.returncode == 0 and bool(re.search(r"Powered:\s+yes", proc.stdout))
        discoverable = proc.returncode == 0 and bool(re.search(r"Discoverable:\s+yes", proc.stdout))
        discovering = proc.returncode == 0 and bool(re.search(r"Discovering:\s+yes", proc.stdout))
        return {
            "available": True,
            "powered": powered,
            "discoverable": discoverable,
            "discovering": discovering,
        }

    @classmethod
    def _parse_device_lines(cls, stdout: str) -> list[tuple[str, str]]:
        parsed: list[tuple[str, str]] = []
        for line in stdout.splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) == 3 and parts[0] == "Device" and cls._is_valid_mac(parts[1]):
                parsed.append((parts[1], parts[2]))
        return parsed

    @classmethod
    def list_devices(cls) -> list[dict[str, Any]]:
        """List discovered and paired Bluetooth devices with accurate paired status."""
        if not SafeRunner.is_available("bluetoothctl"):
            return []
        proc = SafeRunner.run(["bluetoothctl", "--timeout", "3", "devices"], timeout=3.0)
        paired_proc = SafeRunner.run(["bluetoothctl", "--timeout", "3", "devices", "Paired"], timeout=3.0)
        if paired_proc.returncode != 0:
            paired_proc = SafeRunner.run(["bluetoothctl", "--timeout", "3", "paired-devices"], timeout=3.0)
        paired_macs = {mac for mac, _ in cls._parse_device_lines(paired_proc.stdout)} if paired_proc.returncode == 0 else set()
        return [
            {"mac": mac, "name": name, "paired": mac in paired_macs}
            for mac, name in cls._parse_device_lines(proc.stdout)
        ]

    @classmethod
    def scan(cls, enable: bool = True) -> bool:
        """Start or stop Bluetooth device discovery."""
        if not SafeRunner.is_available("bluetoothctl"):
            return False
        action = "on" if enable else "off"
        proc = SafeRunner.run(["bluetoothctl", "--timeout", "3", "scan", action], timeout=3.0)
        return proc.returncode == 0

    @classmethod
    def scan_async(
        cls,
        enable: bool = True,
        duration: float = 8.0,
        ipc_server: Any = None,
    ) -> dict[str, Any]:
        """Start or stop Bluetooth discovery without blocking the IPC worker thread."""
        if not SafeRunner.is_available("bluetoothctl"):
            return {"scanning": False, "started": False, "error": "bluetoothctl not available"}

        with cls._scan_lock:
            if cls._scan_proc is not None and cls._scan_proc.poll() is None:
                try:
                    cls._scan_proc.terminate()
                    cls._scan_proc.wait(timeout=1.0)
                except Exception:
                    try:
                        cls._scan_proc.kill()
                    except Exception:
                        pass
                cls._scan_proc = None

        if not enable:
            threading.Thread(
                target=lambda: SafeRunner.run(["bluetoothctl", "--timeout", "2", "scan", "off"], timeout=2.5),
                name="Bluetooth-Scan-Off",
                daemon=True,
            ).start()
            return {"scanning": False, "started": True}

        bounded_sec = max(2, min(15, int(duration)))

        def _run_scan() -> None:
            proc: subprocess.Popen[str] | None = None
            try:
                proc = subprocess.Popen(
                    ["bluetoothctl", "--timeout", str(bounded_sec), "scan", "on"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                with cls._scan_lock:
                    cls._scan_proc = proc
                proc.wait(timeout=bounded_sec + 2)
            except Exception as exc:
                logger.debug("Async bluetooth scan ended: %s", exc)
                if proc is not None and proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        try:
                            proc.kill()
                            proc.wait(timeout=1.0)
                        except Exception:
                            pass
            finally:
                with cls._scan_lock:
                    if cls._scan_proc is proc:
                        cls._scan_proc = None
            if ipc_server and getattr(ipc_server, "is_running", False):
                try:
                    ipc_server.broadcast(
                        ShellEventEnvelope(
                            domain="bluetooth",
                            event="bluetooth.scan_finished",
                            data={"devices": cls.list_devices()},
                        )
                    )
                except Exception:
                    pass

        threading.Thread(target=_run_scan, name="Bluetooth-Scan", daemon=True).start()
        return {"scanning": True, "started": True}

    @classmethod
    def pair_async(
        cls,
        mac: str,
        pin: str | None = None,
        ipc_server: Any = None,
    ) -> dict[str, Any]:
        """Pair with target device asynchronously when IPC server is active."""
        clean_mac = mac.strip()
        if not cls._is_valid_mac(clean_mac):
            return {"success": False, "error": "Invalid Bluetooth MAC address", "mac": mac}
        if not SafeRunner.is_available("bluetoothctl"):
            return {"success": False, "error": "bluetoothctl not available", "mac": clean_mac}
        if not ipc_server or not getattr(ipc_server, "is_running", False):
            return cls.pair(clean_mac, pin)

        def _run_pair() -> None:
            result = cls.pair(clean_mac, pin)
            try:
                ipc_server.broadcast(
                    ShellEventEnvelope(
                        domain="bluetooth",
                        event="bluetooth.pair_result",
                        data=result,
                    )
                )
            except Exception as exc:
                logger.debug("Failed broadcasting bluetooth.pair_result: %s", exc)

        threading.Thread(target=_run_pair, name=f"Bluetooth-Pair-{clean_mac}", daemon=True).start()
        return {"success": True, "pending": True, "mac": clean_mac}

    @staticmethod
    def _is_valid_mac(mac: str) -> bool:
        parts = mac.strip().split(":")
        return len(parts) == 6 and all(
            len(p) == 2 and all(c in "0123456789abcdefABCDEF" for c in p) for p in parts
        )

    @classmethod
    def pair(cls, mac: str, pin: str | None = None) -> dict[str, Any]:
        """Pair with target device, optionally passing PIN via stdin."""
        clean_mac = mac.strip()
        if not cls._is_valid_mac(clean_mac):
            return {"success": False, "error": "Invalid Bluetooth MAC address", "mac": mac}
        if not SafeRunner.is_available("bluetoothctl"):
            return {"success": False, "error": "bluetoothctl not available", "mac": clean_mac}

        cmd = ["bluetoothctl", "--timeout", "10", "pair", clean_mac]
        clean_pin = pin.strip() if isinstance(pin, str) and pin.strip() else None
        input_payload = f"{clean_pin}\n" if clean_pin is not None else None
        proc = SafeRunner.run(cmd, timeout=10.0, input_text=input_payload)
        success = "Pairing successful" in proc.stdout or proc.returncode == 0
        return {
            "success": success,
            "output": proc.stdout.strip(),
            "error": "" if success else (proc.stderr.strip() or proc.stdout.strip()),
            "mac": clean_mac,
        }

    @classmethod
    def trust(cls, mac: str) -> bool:
        """Mark device as trusted."""
        clean_mac = mac.strip()
        if not cls._is_valid_mac(clean_mac) or not SafeRunner.is_available("bluetoothctl"):
            return False
        proc = SafeRunner.run(["bluetoothctl", "--timeout", "3", "trust", clean_mac], timeout=3.0)
        return proc.returncode == 0

    @classmethod
    def connect(cls, mac: str) -> bool:
        """Connect to target device."""
        clean_mac = mac.strip()
        if not cls._is_valid_mac(clean_mac) or not SafeRunner.is_available("bluetoothctl"):
            return False
        proc = SafeRunner.run(["bluetoothctl", "--timeout", "5", "connect", clean_mac], timeout=5.0)
        return proc.returncode == 0

    @classmethod
    def disconnect(cls, mac: str) -> bool:
        """Disconnect from target device."""
        clean_mac = mac.strip()
        if not cls._is_valid_mac(clean_mac) or not SafeRunner.is_available("bluetoothctl"):
            return False
        proc = SafeRunner.run(["bluetoothctl", "--timeout", "5", "disconnect", clean_mac], timeout=5.0)
        return proc.returncode == 0
