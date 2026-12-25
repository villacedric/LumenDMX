"""uDMX / Lixada USB-DMX backend using libusb (pyusb + bundled libusb-package).

Supports Anyma uDMX and compatible V-USB clones (e.g. Lixada USB-DMX512)
with USB Vendor/Product ID 0x16C0:0x05DC, matching QLC+'s uDMX plugin.

uDMX Control Transfer Protocol:
  bmRequestType : 0x40 (Vendor | Device | Host-to-Device)
  bRequest      : 0x02 (cmd_SetChannelRange)
  wValue        : channel count (1..512)
  wIndex        : start channel (0-indexed, typically 0)
  data          : raw DMX channel bytes (length == wValue)
"""

from __future__ import annotations

from dataclasses import dataclass

from .base import DMXBackend, normalize_dmx_frame

UDMX_VID = 0x16C0
UDMX_PID = 0x05DC

# USB bmRequestType = Host->Device (0x00) | Vendor (0x40) | Device (0x00)
UDMX_CTRL_OUT = 0x40
UDMX_CMD_SET_SINGLE_CHANNEL = 0x01
UDMX_CMD_SET_CHANNEL_RANGE = 0x02


@dataclass
class UDMXDeviceInfo:
    bus: int
    address: int
    product: str
    manufacturer: str
    serial: str

    @property
    def identifier(self) -> str:
        return f"{self.bus}:{self.address}"

    @property
    def display_label(self) -> str:
        name = self.product or "uDMX / Lixada USB-DMX"
        mfg = f" ({self.manufacturer})" if self.manufacturer else ""
        return f"{self.identifier} — {name}{mfg} [16C0:05DC]"


def get_libusb_backend():
    """Return a pyusb libusb1 backend, preferring the bundled libusb-package binary."""
    try:
        import libusb_package

        backend = libusb_package.get_libusb1_backend()
        if backend is not None:
            return backend
    except Exception:
        pass

    try:
        import usb.backend.libusb1 as libusb1

        backend = libusb1.get_backend()
        if backend is not None:
            return backend
    except Exception:
        pass

    return None


def _safe_usb_str(dev, index: int) -> str:
    if not index:
        return ""
    try:
        import usb.util

        return (usb.util.get_string(dev, index) or "").strip()
    except Exception:
        return ""


def list_udmx_devices() -> list[UDMXDeviceInfo]:
    """Discover connected uDMX / Lixada (0x16C0:0x05DC) USB-DMX adapters."""
    try:
        import usb.core
    except ImportError:
        return []

    backend = get_libusb_backend()
    try:
        devs = list(usb.core.find(find_all=True, idVendor=UDMX_VID, idProduct=UDMX_PID, backend=backend))
    except Exception:
        return []

    found: list[UDMXDeviceInfo] = []
    for dev in devs:
        prod = _safe_usb_str(dev, getattr(dev, "iProduct", 0))
        mfg = _safe_usb_str(dev, getattr(dev, "iManufacturer", 0))
        ser = _safe_usb_str(dev, getattr(dev, "iSerialNumber", 0))
        found.append(
            UDMXDeviceInfo(
                bus=int(getattr(dev, "bus", 0) or 0),
                address=int(getattr(dev, "address", 0) or 0),
                product=prod,
                manufacturer=mfg,
                serial=ser,
            )
        )
    return found


def build_udmx_transfer_args(
    dmx_data: bytes | bytearray,
    channel_count: int = 512,
    start_channel: int = 0,
) -> tuple[int, int, int, int, bytes]:
    """Build `(bmRequestType, bRequest, wValue, wIndex, payload)` for uDMX SetChannelRange."""
    slots = normalize_dmx_frame(dmx_data)
    start = max(0, min(511, int(start_channel)))
    max_avail = 512 - start
    count = max(1, min(max_avail, int(channel_count)))
    payload = slots[start : start + count]
    return (UDMX_CTRL_OUT, UDMX_CMD_SET_CHANNEL_RANGE, count, start, payload)


def _friendly_usb_error(exc: Exception) -> str:
    msg = str(exc)
    low = msg.lower()
    if "access" in low or "permission" in low or "denied" in low:
        return (
            "USB access denied for uDMX adapter. Close QLC+ or other lighting software; "
            "on Linux add a udev rule for 16c0:05dc (MODE=\"0666\")."
        )
    if "busy" in low or "claim" in low or "resource" in low:
        return "uDMX adapter is busy/claimed by another app (close QLC+ and click Apply & Connect)."
    if "no backend" in low:
        return "libusb backend was not found. Reinstall dependencies (pyusb + libusb-package)."
    if "no such device" in low or "not found" in low or "pipe" in low or "disconnected" in low:
        return f"uDMX adapter was disconnected or reset ({msg})."
    return f"uDMX libusb error: {msg}"


class UDMXBackend(DMXBackend):
    """Direct libusb backend for Anyma uDMX and Lixada USB-DMX512 (16C0:05DC)."""

    backend_id = "udmx"
    display_name = "uDMX / Lixada USB-DMX (libusb 16C0:05DC)"

    def __init__(self, device_selector: str = "", max_channels: int = 512) -> None:
        super().__init__()
        self.device_selector = device_selector.strip()
        self.max_channels = max(1, min(512, int(max_channels)))
        self._dev = None

    def _find_target_device(self):
        import usb.core

        backend = get_libusb_backend()
        if backend is None:
            raise RuntimeError("No libusb backend available")

        devs = list(
            usb.core.find(find_all=True, idVendor=UDMX_VID, idProduct=UDMX_PID, backend=backend)
        )
        if not devs:
            return None

        if self.device_selector:
            # Selector format: "bus:address"
            for d in devs:
                ident = f"{getattr(d, 'bus', 0)}:{getattr(d, 'address', 0)}"
                if ident == self.device_selector:
                    return d
        return devs[0]

    def connect(self) -> tuple[bool, str]:
        self.disconnect()
        try:
            import usb.core  # noqa: F401
        except ImportError:
            self.last_error = "pyusb is not installed. Run: pip install pyusb libusb-package"
            return False, self.last_error

        try:
            dev = self._find_target_device()
        except Exception as exc:
            self.last_error = _friendly_usb_error(exc)
            return False, self.last_error

        if dev is None:
            self.last_error = (
                "No uDMX / Lixada USB-DMX adapter (16C0:05DC) found. "
                "Plug it in and click Refresh Devices."
            )
            return False, self.last_error

        try:
            # Ensure configuration is active without resetting if already configured by OS.
            try:
                _ = dev.get_active_configuration()
            except Exception:
                dev.set_configuration()
            self._dev = dev
            self.connected = True
            self.last_error = ""
            self.packets_sent = 0
            return True, ""
        except Exception as exc:
            self.last_error = _friendly_usb_error(exc)
            self._release_dev(dev)
            return False, self.last_error

    def _release_dev(self, dev) -> None:
        if dev is None:
            return
        try:
            import usb.util

            usb.util.dispose_resources(dev)
        except Exception:
            pass

    def send_frame(self, dmx_data: bytes | bytearray) -> tuple[bool, str]:
        if not self.connected or self._dev is None:
            return False, "uDMX adapter is not connected."

        bm_type, b_req, w_val, w_idx, payload = build_udmx_transfer_args(
            dmx_data, channel_count=self.max_channels, start_channel=0
        )
        try:
            self._dev.ctrl_transfer(bm_type, b_req, w_val, w_idx, payload, timeout=250)
            self.packets_sent += 1
            return True, ""
        except Exception as exc:
            self.last_error = _friendly_usb_error(exc)
            self.disconnect()
            return False, self.last_error

    def disconnect(self) -> None:
        dev = self._dev
        self._dev = None
        self.connected = False
        self._release_dev(dev)
