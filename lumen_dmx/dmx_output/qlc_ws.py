"""QLC+ WebSocket API bridge backend.

Launch QLC+ with web access enabled:
    qlcplus --web
Default endpoint:
    ws://localhost:9999/qlcplusWS

QLC+ WebSocket Protocol:
  Sending a text frame:
      CH|<channel_1_indexed>|<value_0_255>
  updates QLC+'s Simple Desk channel immediately.
  To keep WebSocket traffic lean, this backend sends only delta-changed channels
  per frame (with a full snapshot on initial connect).
"""

from __future__ import annotations

from .base import DMXBackend, normalize_dmx_frame


def build_qlc_channel_message(channel_1_indexed: int, value: int) -> str:
    """Format a QLC+ WebSocket channel update command."""
    ch = max(1, int(channel_1_indexed))
    val = max(0, min(255, int(value)))
    return f"CH|{ch}|{val}"


class QLCPlusWSBackend(DMXBackend):
    """Bridge backend streaming delta DMX channel updates to QLC+ over WebSocket."""

    backend_id = "qlc_ws"
    display_name = "QLC+ WebSocket Bridge (ws://...:9999/qlcplusWS)"

    def __init__(self, url: str = "ws://localhost:9999/qlcplusWS", channel_offset: int = 0) -> None:
        super().__init__()
        self.url = url.strip() or "ws://localhost:9999/qlcplusWS"
        self.channel_offset = max(0, int(channel_offset))
        self._ws = None
        self._last_sent: bytearray | None = None

    def connect(self) -> tuple[bool, str]:
        self.disconnect()
        try:
            from websockets.sync.client import connect as ws_connect
        except ImportError:
            self.last_error = "websockets library is not installed. Run: pip install websockets"
            return False, self.last_error

        try:
            self._ws = ws_connect(self.url, open_timeout=2.5, close_timeout=1.0)
            self._last_sent = None  # Force clean initial sync on first frame
            self.connected = True
            self.last_error = ""
            self.packets_sent = 0
            return True, ""
        except Exception as exc:
            self.last_error = (
                f"Could not connect to QLC+ at {self.url}. "
                f"Make sure QLC+ is launched with '--web'. ({exc})"
            )
            self._ws = None
            self.connected = False
            return False, self.last_error

    def send_frame(self, dmx_data: bytes | bytearray) -> tuple[bool, str]:
        if not self.connected or self._ws is None:
            return False, "QLC+ WebSocket is not connected."

        frame = normalize_dmx_frame(dmx_data)
        messages: list[str] = []
        if self._last_sent is None:
            # Initial sync: push all non-zero channels immediately so QLC+ matches state.
            for idx, val in enumerate(frame):
                if val > 0:
                    messages.append(build_qlc_channel_message(idx + 1 + self.channel_offset, val))
        else:
            for idx, val in enumerate(frame):
                if val != self._last_sent[idx]:
                    messages.append(build_qlc_channel_message(idx + 1 + self.channel_offset, val))

        try:
            for msg in messages:
                self._ws.send(msg)
            self._last_sent = bytearray(frame)
            if messages:
                self.packets_sent += 1
            return True, ""
        except Exception as exc:
            self.last_error = f"QLC+ WebSocket disconnected: {exc}"
            self.disconnect()
            return False, self.last_error

    def disconnect(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
        self._ws = None
        self._last_sent = None
        self.connected = False
