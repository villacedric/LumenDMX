"""Art-Net (UDP ArtDmx OpCode 0x5000) fallback backend.

ArtDmx Packet Format (530 bytes total for a 512-channel universe):
  Offset  Size  Field
  0       8     ID: "Art-Net\\0"
  8       2     OpCode: 0x5000 little-endian (0x00, 0x50)
  10      2     ProtVer: 14 big-endian (0x00, 0x0E)
  12      1     Sequence: 1..255 wrapping counter (0 = disabled)
  13      1     Physical port: 0
  14      2     SubUni (LSB) / Net (MSB) - 15-bit Art-Net universe (0-indexed)
  16      2     Length: 512 big-endian (0x02, 0x00)
  18      512   DMX512 channel data
"""

from __future__ import annotations

import socket
import struct

from .base import DMXBackend, normalize_dmx_frame

ARTNET_HEADER = b"Art-Net\x00"
ARTNET_OPCODE_DMX = 0x5000
ARTNET_PROTOCOL_VERSION = 14


def build_artnet_packet(
    dmx_data: bytes | bytearray,
    universe: int = 0,
    sequence: int = 1,
    physical: int = 0,
) -> bytes:
    """Serialize a 530-byte Art-Net ArtDmx UDP packet."""
    slots = normalize_dmx_frame(dmx_data)
    uni = max(0, min(0x7FFF, int(universe)))
    seq = int(sequence) & 0xFF
    header = struct.pack(
        "<8sH",
        ARTNET_HEADER,
        ARTNET_OPCODE_DMX,
    )
    meta = struct.pack(
        ">HBB",
        ARTNET_PROTOCOL_VERSION,
        seq,
        physical & 0xFF,
    )
    uni_len = struct.pack(
        "<BB",
        uni & 0xFF,
        (uni >> 8) & 0x7F,
    ) + struct.pack(">H", len(slots))
    return header + meta + uni_len + slots


class ArtNetBackend(DMXBackend):
    """Pure-stdlib UDP Art-Net sender (default port 6454)."""

    backend_id = "artnet"
    display_name = "Art-Net UDP (OpCode 0x5000)"

    def __init__(self, host: str = "127.0.0.1", port: int = 6454, universe: int = 0) -> None:
        super().__init__()
        self.host = host.strip() or "127.0.0.1"
        self.port = int(port)
        self.universe = max(0, int(universe))
        self._sock: socket.socket | None = None
        self._seq: int = 1

    def connect(self) -> tuple[bool, str]:
        self.disconnect()
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            self._sock = sock
            self.connected = True
            self.last_error = ""
            self.packets_sent = 0
            return True, ""
        except OSError as exc:
            self.last_error = f"Art-Net socket error: {exc}"
            self.connected = False
            return False, self.last_error

    def send_frame(self, dmx_data: bytes | bytearray) -> tuple[bool, str]:
        if not self.connected or self._sock is None:
            return False, "Art-Net socket is not open."

        pkt = build_artnet_packet(dmx_data, universe=self.universe, sequence=self._seq)
        self._seq = (self._seq % 255) + 1
        try:
            self._sock.sendto(pkt, (self.host, self.port))
            self.packets_sent += 1
            return True, ""
        except OSError as exc:
            self.last_error = f"Art-Net send error ({self.host}:{self.port}): {exc}"
            return False, self.last_error

    def disconnect(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self.connected = False
