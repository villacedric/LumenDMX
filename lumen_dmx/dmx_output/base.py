"""Abstract base class and serial port discovery helpers for DMX output backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class SerialPortInfo:
    device: str
    description: str
    hwid: str = ""
    likely_dmx: bool = False

    @property
    def display_label(self) -> str:
        tag = " [USB/FTDI]" if self.likely_dmx else ""
        desc = self.description or "Serial Port"
        return f"{self.device} — {desc}{tag}"


def list_serial_ports() -> list[SerialPortInfo]:
    """Enumerate available COM / ttyUSB / tty.usbserial ports cleanly."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []

    ports: list[SerialPortInfo] = []
    keywords = ("ftdi", "enttec", "dmx", "ch340", "cp210", "usb", "serial", "arduino")
    try:
        for p in list_ports.comports():
            desc = p.description or ""
            hwid = p.hwid or ""
            combined = f"{p.device} {desc} {hwid}".lower()
            likely = any(kw in combined for kw in keywords)
            ports.append(
                SerialPortInfo(
                    device=p.device,
                    description=desc,
                    hwid=hwid,
                    likely_dmx=likely,
                )
            )
    except Exception:
        return []

    ports.sort(key=lambda item: (not item.likely_dmx, item.device))
    return ports


class DMXBackend(ABC):
    """Interface implemented by every DMX output transport."""

    backend_id: str = "base"
    display_name: str = "Base Backend"

    def __init__(self) -> None:
        self.connected: bool = False
        self.last_error: str = ""
        self.packets_sent: int = 0

    @abstractmethod
    def connect(self) -> tuple[bool, str]:
        """Open hardware/network connection. Returns (ok, error_message)."""

    @abstractmethod
    def send_frame(self, dmx_data: bytes | bytearray) -> tuple[bool, str]:
        """Transmit up to 512 DMX channel bytes (0..255). Returns (ok, error_message)."""

    @abstractmethod
    def disconnect(self) -> None:
        """Cleanly close the connection and release ports/sockets."""

    def status_summary(self) -> str:
        if self.connected:
            return f"Connected ({self.packets_sent} frames)"
        if self.last_error:
            return f"Error: {self.last_error}"
        return "Disconnected"


def normalize_dmx_frame(dmx_data: bytes | bytearray) -> bytes:
    """Return an exact 512-byte DMX universe payload (zero-padded or truncated)."""
    if len(dmx_data) == 512:
        return bytes(dmx_data)
    buf = bytearray(512)
    length = min(512, len(dmx_data))
    buf[:length] = dmx_data[:length]
    return bytes(buf)
