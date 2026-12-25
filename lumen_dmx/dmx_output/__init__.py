"""Pluggable DMX output backend factory and registry."""

from __future__ import annotations

from ..models import OutputSettings
from .artnet import ArtNetBackend
from .base import DMXBackend, SerialPortInfo, list_serial_ports
from .mock import MockDMXBackend
from .qlc_ws import QLCPlusWSBackend
from .sacn import SACNBackend
from .udmx import UDMXBackend, UDMXDeviceInfo, list_udmx_devices
from .usb_dmx import DMXUSBProBackend, OpenDMXBackend


BACKEND_CHOICES: list[tuple[str, str]] = [
    ("mock", MockDMXBackend.display_name),
    ("udmx", UDMXBackend.display_name),
    ("open_dmx", OpenDMXBackend.display_name),
    ("dmx_usb_pro", DMXUSBProBackend.display_name),
    ("artnet", ArtNetBackend.display_name),
    ("sacn", SACNBackend.display_name),
    ("qlc_ws", QLCPlusWSBackend.display_name),
]


def create_backend(settings: OutputSettings) -> DMXBackend:
    """Instantiate the configured DMX output backend."""
    bid = settings.backend
    if bid == "udmx":
        return UDMXBackend(
            device_selector=settings.udmx_device,
            max_channels=settings.udmx_channels,
        )
    if bid == "open_dmx":
        return OpenDMXBackend(port=settings.serial_port)
    if bid == "dmx_usb_pro":
        return DMXUSBProBackend(port=settings.serial_port)
    if bid == "artnet":
        return ArtNetBackend(
            host=settings.artnet_host,
            port=settings.artnet_port,
            universe=settings.artnet_universe,
        )
    if bid == "sacn":
        return SACNBackend(
            host=settings.sacn_host,
            universe=settings.sacn_universe,
            priority=settings.sacn_priority,
        )
    if bid == "qlc_ws":
        return QLCPlusWSBackend(
            url=settings.qlc_ws_url,
            channel_offset=settings.qlc_universe_offset,
        )
    return MockDMXBackend()


__all__ = [
    "BACKEND_CHOICES",
    "DMXBackend",
    "SerialPortInfo",
    "list_serial_ports",
    "UDMXDeviceInfo",
    "list_udmx_devices",
    "create_backend",
    "MockDMXBackend",
    "UDMXBackend",
    "OpenDMXBackend",
    "DMXUSBProBackend",
    "ArtNetBackend",
    "SACNBackend",
    "QLCPlusWSBackend",
]
