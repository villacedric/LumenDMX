"""sACN / ANSI E1.31 UDP fallback backend.

Supports standard multicast (239.255.<hi>.<lo>:5568) when `host` is left empty,
or direct unicast to a target lighting node / QLC+ host IP.
"""

from __future__ import annotations

import socket
import struct
import uuid

from .base import DMXBackend, normalize_dmx_frame

SACN_PORT = 5568
ACN_PID = b"ASC-E1.17\x00\x00\x00"


def sacn_multicast_ip(universe: int) -> str:
    """Return the standard ANSI E1.31 multicast address for universe 1..63999."""
    u = max(1, min(63999, int(universe)))
    return f"239.255.{(u >> 8) & 0xFF}.{u & 0xFF}"


def build_sacn_packet(
    dmx_data: bytes | bytearray,
    universe: int = 1,
    sequence: int = 0,
    cid: bytes | None = None,
    source_name: str = "Light Slide",
    priority: int = 100,
) -> bytes:
    """Serialize an ANSI E1.31 (sACN) DMX Data Packet (638 bytes total)."""
    slots = normalize_dmx_frame(dmx_data)
    cid_bytes = (cid or uuid.uuid4().bytes)[:16].ljust(16, b"\x00")
    name_bytes = source_name.encode("utf-8")[:63].ljust(64, b"\x00")
    uni = max(1, min(63999, int(universe)))
    prio = max(0, min(200, int(priority)))

    # DMP Layer (523 bytes)
    dmp_payload = b"\x00" + slots  # Start code 0x00 + 512 channel bytes
    dmp_length = 10 + len(dmp_payload)
    dmp_layer = (
        struct.pack(
            ">HBBHH H",
            0x7000 | dmp_length,
            0x02,  # Vector: VECTOR_DMP_SET_PROPERTY
            0xA1,  # Address Type & Data Type
            0x0000,  # First Property Address
            0x0001,  # Address Increment
            len(dmp_payload),  # Property Value Count (513)
        )
        + dmp_payload
    )

    # Framing Layer (77 bytes + DMP layer)
    framing_length = 77 + len(dmp_layer)
    framing_layer = (
        struct.pack(
            ">HI64sBHBBH",
            0x7000 | framing_length,
            0x00000002,  # Vector: VECTOR_E131_DATA_PACKET
            name_bytes,
            prio,
            0,  # Synchronization Universe
            sequence & 0xFF,
            0,  # Options
            uni,
        )
        + dmp_layer
    )

    # Root Layer (38 bytes header + Framing layer)
    root_length = 22 + len(framing_layer)
    root_layer = (
        struct.pack(
            ">HH12sHI16s",
            0x0010,  # Preamble Size
            0x0000,  # Post-amble Size
            ACN_PID,
            0x7000 | root_length,
            0x00000004,  # Vector: VECTOR_ROOT_E131_DATA
            cid_bytes,
        )
        + framing_layer
    )
    return root_layer


class SACNBackend(DMXBackend):
    """Pure-stdlib sACN / E1.31 multicast or unicast UDP sender."""

    backend_id = "sacn"
    display_name = "sACN / E1.31 UDP (Multicast/Unicast)"

    def __init__(self, host: str = "", universe: int = 1, priority: int = 100) -> None:
        super().__init__()
        self.universe = max(1, min(63999, int(universe)))
        self.host = host.strip()
        self.priority = max(0, min(200, int(priority)))
        self._cid = uuid.uuid4().bytes
        self._sock: socket.socket | None = None
        self._seq: int = 0
        self._target_ip: str = ""

    def connect(self) -> tuple[bool, str]:
        self.disconnect()
        self._target_ip = self.host if self.host else sacn_multicast_ip(self.universe)
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if not self.host:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack("b", 1))
            self._sock = sock
            self.connected = True
            self.last_error = ""
            self.packets_sent = 0
            return True, ""
        except OSError as exc:
            self.last_error = f"sACN socket error: {exc}"
            self.connected = False
            return False, self.last_error

    def send_frame(self, dmx_data: bytes | bytearray) -> tuple[bool, str]:
        if not self.connected or self._sock is None:
            return False, "sACN socket is not open."

        pkt = build_sacn_packet(
            dmx_data,
            universe=self.universe,
            sequence=self._seq,
            cid=self._cid,
            priority=self.priority,
        )
        self._seq = (self._seq + 1) & 0xFF
        try:
            self._sock.sendto(pkt, (self._target_ip, SACN_PORT))
            self.packets_sent += 1
            return True, ""
        except OSError as exc:
            self.last_error = f"sACN send error ({self._target_ip}:{SACN_PORT}): {exc}"
            return False, self.last_error

    def disconnect(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self.connected = False
