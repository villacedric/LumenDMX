"""Direct USB-to-DMX serial backends: ENTTEC Open DMX USB & DMX USB Pro.

DMX512 Serial Framing Overview:
-------------------------------
1. ENTTEC Open DMX USB (unbuffered FTDI pass-through, e.g., FT232R):
   - Serial config: 250,000 baud, 8 data bits, No parity, 2 stop bits (8N2).
   - Timing per packet:
       a) BREAK: line held LOW for >= 88 us (we use ~120 us for headroom).
       b) MAB (Mark After Break): line held HIGH for >= 8 us (we use ~20 us).
       c) Start Code: 1 byte (0x00 for standard DMX512 dimmer/color data).
       d) Channel slots: 512 bytes (channel 1 .. channel 512).
   - Note: Because timing is host-driven over USB, keep refresh <= 35-40 Hz.

2. ENTTEC DMX USB Pro (buffered microcontroller framing):
   - Packet wrapper format:
       [0x7E] [Label: 0x06] [Len LSB] [Len MSB] [0x00 Start Code] [512 DMX bytes] [0xE7]
   - Total length for a full universe: 4 (header) + 513 (payload) + 1 (EOM) = 518 bytes.
   - Label 0x06 = "Output Only Send DMX Packet Request".
   - The adapter's onboard MCU regenerates precise DMX BREAK/MAB timing automatically.
"""

from __future__ import annotations

import time

from .base import DMXBackend, normalize_dmx_frame

PRO_START_DELIMITER = 0x7E
PRO_END_DELIMITER = 0xE7
PRO_LABEL_OUTPUT_DMX = 0x06


def build_open_dmx_payload(dmx_data: bytes | bytearray) -> bytes:
    """Build raw DMX512 payload: 1-byte start code (0x00) + 512 channel bytes."""
    return b"\x00" + normalize_dmx_frame(dmx_data)


def build_pro_dmx_packet(dmx_data: bytes | bytearray) -> bytes:
    """Build an ENTTEC DMX USB Pro framed packet (label 0x06)."""
    payload = build_open_dmx_payload(dmx_data)  # 513 bytes (start code + 512 ch)
    length = len(payload)
    header = bytes(
        [
            PRO_START_DELIMITER,
            PRO_LABEL_OUTPUT_DMX,
            length & 0xFF,
            (length >> 8) & 0xFF,
        ]
    )
    return header + payload + bytes([PRO_END_DELIMITER])


def _friendly_serial_error(port: str, exc: Exception) -> str:
    msg = str(exc)
    low = msg.lower()
    if "permission" in low or "access is denied" in low:
        return (
            f"Permission denied on '{port}'. On Linux add your user to the 'dialout' group "
            f"(sudo usermod -aG dialout $USER); on Windows close QLC+/other DMX apps."
        )
    if "busy" in low or "in use" in low or "resource temporarily unavailable" in low:
        return f"Port '{port}' is locked/in use by another program (close QLC+ or serial monitors)."
    if "file not found" in low or "no such file" in low or "cannot find" in low:
        return f"Adapter '{port}' was not found or was unplugged."
    return f"USB-DMX serial error on '{port}': {msg}"


class _BaseSerialDMXBackend(DMXBackend):
    def __init__(self, port: str, baudrate: int, stopbits: float) -> None:
        super().__init__()
        self.port = port.strip()
        self.baudrate = baudrate
        self.stopbits = stopbits
        self._serial = None

    def connect(self) -> tuple[bool, str]:
        self.disconnect()
        if not self.port:
            self.last_error = "No serial port selected. Click Refresh Ports and pick your FTDI/USB adapter."
            return False, self.last_error

        try:
            import serial
        except ImportError:
            self.last_error = "pyserial is not installed. Run: pip install pyserial"
            return False, self.last_error

        try:
            self._serial = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=self.stopbits,
                timeout=0.5,
                write_timeout=0.5,
            )
            self._serial.reset_output_buffer()
            self.connected = True
            self.last_error = ""
            self.packets_sent = 0
            return True, ""
        except Exception as exc:
            self.last_error = _friendly_serial_error(self.port, exc)
            self._serial = None
            self.connected = False
            return False, self.last_error

    def disconnect(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
        self._serial = None
        self.connected = False


class OpenDMXBackend(_BaseSerialDMXBackend):
    """ENTTEC Open DMX USB & raw FTDI RS-485 adapter backend (250k baud 8N2)."""

    backend_id = "open_dmx"
    display_name = "ENTTEC Open DMX USB (FTDI Raw 250k)"

    def __init__(self, port: str) -> None:
        super().__init__(port=port, baudrate=250_000, stopbits=2)

    def send_frame(self, dmx_data: bytes | bytearray) -> tuple[bool, str]:
        if not self.connected or self._serial is None:
            return False, "Open DMX adapter is not connected."

        payload = build_open_dmx_payload(dmx_data)
        try:
            # Generate DMX512 BREAK (>= 88 us) and MAB (>= 8 us).
            self._serial.break_condition = True
            time.sleep(0.00012)  # ~120 us BREAK
            self._serial.break_condition = False
            time.sleep(0.00002)  # ~20 us MAB

            self._serial.write(payload)
            self.packets_sent += 1
            return True, ""
        except Exception as exc:
            self.last_error = _friendly_serial_error(self.port, exc)
            self.disconnect()
            return False, self.last_error


class DMXUSBProBackend(_BaseSerialDMXBackend):
    """ENTTEC DMX USB Pro & compatible buffered USB-DMX adapters."""

    backend_id = "dmx_usb_pro"
    display_name = "ENTTEC DMX USB Pro (Framed 0x7E..0xE7)"

    def __init__(self, port: str) -> None:
        super().__init__(port=port, baudrate=57_600, stopbits=1)

    def send_frame(self, dmx_data: bytes | bytearray) -> tuple[bool, str]:
        if not self.connected or self._serial is None:
            return False, "DMX USB Pro adapter is not connected."

        packet = build_pro_dmx_packet(dmx_data)
        try:
            self._serial.write(packet)
            self.packets_sent += 1
            return True, ""
        except Exception as exc:
            self.last_error = _friendly_serial_error(self.port, exc)
            self.disconnect()
            return False, self.last_error
