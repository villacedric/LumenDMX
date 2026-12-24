"""Mock / Dry-Run DMX backend for testing without lighting hardware."""

from __future__ import annotations

from .base import DMXBackend, normalize_dmx_frame


class MockDMXBackend(DMXBackend):
    """In-memory sink that accepts 512-channel frames and records diagnostics."""

    backend_id = "mock"
    display_name = "Mock / Dry-Run (No Hardware)"

    def __init__(self) -> None:
        super().__init__()
        self.last_frame: bytes = bytes(512)

    def connect(self) -> tuple[bool, str]:
        self.connected = True
        self.last_error = ""
        self.packets_sent = 0
        return True, ""

    def send_frame(self, dmx_data: bytes | bytearray) -> tuple[bool, str]:
        if not self.connected:
            return False, "Mock backend is not connected."
        self.last_frame = normalize_dmx_frame(dmx_data)
        self.packets_sent += 1
        return True, ""

    def disconnect(self) -> None:
        self.connected = False

    def status_summary(self) -> str:
        if self.connected:
            active = sum(1 for v in self.last_frame if v > 0)
            return f"Dry-Run active ({active} ch > 0, {self.packets_sent} frames)"
        return "Disconnected"
