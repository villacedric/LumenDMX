"""Output / USB-DMX tab: pluggable backend selection, serial & libusb scan, Art-Net/sACN/QLC+ WS settings, and DMX heatmap."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..dmx_output import BACKEND_CHOICES, list_serial_ports, list_udmx_devices
from ..engine import EngineSnapshot
from ..models import OutputSettings
from .widgets import DMXUniverseGrid


class OutputTab(QWidget):
    """DMX transport configuration, connection status, and live 512-channel monitor."""

    connectRequested = Signal(object)  # OutputSettings
    disconnectRequested = Signal()

    def __init__(self, settings: OutputSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = OutputSettings(**settings.__dict__)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        # Error banner
        self._err_banner = QFrame()
        self._err_banner.setObjectName("ErrorBanner")
        eb = QHBoxLayout(self._err_banner)
        eb.setContentsMargins(10, 6, 10, 6)
        self._err_label = QLabel("")
        self._err_label.setWordWrap(True)
        eb.addWidget(self._err_label)
        self._err_banner.setVisible(False)
        layout.addWidget(self._err_banner)

        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        # ---- Left Card: Backend & Connection ----
        cfg_grp = QGroupBox("Output Transport")
        cfg_lay = QVBoxLayout(cfg_grp)
        cfg_lay.setSpacing(8)

        form_top = QFormLayout()
        self._cmb_backend = QComboBox()
        for bid, label in BACKEND_CHOICES:
            self._cmb_backend.addItem(label, bid)
        self._cmb_backend.currentIndexChanged.connect(self._on_backend_changed)

        self._spin_uni = QSpinBox()
        self._spin_uni.setRange(1, 64)
        self._spin_uni.setValue(self._settings.universe)

        self._spin_hz = QDoubleSpinBox()
        self._spin_hz.setRange(5.0, 44.0)
        self._spin_hz.setSingleStep(1.0)
        self._spin_hz.setSuffix(" Hz")
        self._spin_hz.setValue(self._settings.refresh_hz)
        self._spin_hz.setToolTip("DMX512 max universe refresh is 44 Hz. 25–35 Hz is ideal for USB-DMX & Lixada uDMX.")

        form_top.addRow("Backend:", self._cmb_backend)
        form_top.addRow("Active Patch Universe:", self._spin_uni)
        form_top.addRow("Refresh Rate:", self._spin_hz)
        cfg_lay.addLayout(form_top)

        # Dynamic stacked settings per transport
        self._stack = QStackedWidget()

        # 0: Mock
        mock_page = QWidget()
        mp = QVBoxLayout(mock_page)
        mp.setContentsMargins(0, 6, 0, 0)
        mock_info = QLabel(
            "Mock / Dry-Run simulates a live 512-channel universe in memory with zero hardware required. "
            "Use the live fixture swatches and DMX Universe Heatmap below to verify output."
        )
        mock_info.setWordWrap(True)
        mock_info.setStyleSheet("color: #b3b3b3;")
        mp.addWidget(mock_info)
        mp.addStretch(1)
        self._stack.addWidget(mock_page)

        # 1: USB-DMX Serial (Open DMX / DMX USB Pro)
        usb_page = QWidget()
        up = QFormLayout(usb_page)
        up.setContentsMargins(0, 6, 0, 0)
        port_row = QHBoxLayout()
        self._cmb_port = QComboBox()
        self._cmb_port.setEditable(True)
        self._cmb_port.lineEdit().setPlaceholderText("e.g. /dev/cu.usbserial-* or COM3")
        btn_scan = QPushButton("Refresh Ports")
        btn_scan.clicked.connect(self.refresh_serial_ports)
        port_row.addWidget(self._cmb_port, stretch=1)
        port_row.addWidget(btn_scan)
        up.addRow("Serial / FTDI Port:", port_row)
        self._usb_note = QLabel(
            "Open DMX uses 250k baud 8N2 with host-timed BREAK/MAB. "
            "DMX USB Pro wraps frames in [0x7E 0x06 lenL lenH 0x00 ..512.. 0xE7]. "
            "Close QLC+ if it currently holds the port."
        )
        self._usb_note.setWordWrap(True)
        self._usb_note.setStyleSheet("color: #b3b3b3; font-size: 11px;")
        up.addRow(self._usb_note)
        self._stack.addWidget(usb_page)

        # 2: Art-Net
        art_page = QWidget()
        ap = QFormLayout(art_page)
        ap.setContentsMargins(0, 6, 0, 0)
        self._art_host = QLineEdit(self._settings.artnet_host)
        self._art_port = QSpinBox()
        self._art_port.setRange(1, 65535)
        self._art_port.setValue(self._settings.artnet_port)
        self._art_uni = QSpinBox()
        self._art_uni.setRange(0, 32767)
        self._art_uni.setValue(self._settings.artnet_universe)
        ap.addRow("Target Host / Broadcast:", self._art_host)
        ap.addRow("UDP Port:", self._art_port)
        ap.addRow("Art-Net Universe (0-idx):", self._art_uni)
        self._stack.addWidget(art_page)

        # 3: sACN / E1.31
        sacn_page = QWidget()
        sp = QFormLayout(sacn_page)
        sp.setContentsMargins(0, 6, 0, 0)
        self._sacn_host = QLineEdit(self._settings.sacn_host)
        self._sacn_host.setPlaceholderText("Leave blank for multicast 239.255.0.U")
        self._sacn_uni = QSpinBox()
        self._sacn_uni.setRange(1, 63999)
        self._sacn_uni.setValue(self._settings.sacn_universe)
        self._sacn_prio = QSpinBox()
        self._sacn_prio.setRange(0, 200)
        self._sacn_prio.setValue(self._settings.sacn_priority)
        sp.addRow("Unicast Host (optional):", self._sacn_host)
        sp.addRow("sACN Universe (1-idx):", self._sacn_uni)
        sp.addRow("Priority (0..200):", self._sacn_prio)
        self._stack.addWidget(sacn_page)

        # 4: QLC+ WebSocket Bridge
        qlc_page = QWidget()
        qp = QFormLayout(qlc_page)
        qp.setContentsMargins(0, 6, 0, 0)
        self._qlc_url = QLineEdit(self._settings.qlc_ws_url)
        self._qlc_offset = QSpinBox()
        self._qlc_offset.setRange(0, 4096)
        self._qlc_offset.setValue(self._settings.qlc_universe_offset)
        qp.addRow("QLC+ WebSocket URL:", self._qlc_url)
        qp.addRow("Channel Offset:", self._qlc_offset)
        qlc_note = QLabel(
            "Launch QLC+ with: qlcplus --web\n"
            "Sends delta-compressed CH|<ch>|<val> updates to QLC+'s Simple Desk."
        )
        qlc_note.setStyleSheet("color: #b3b3b3; font-size: 11px;")
        qp.addRow(qlc_note)
        self._stack.addWidget(qlc_page)

        # 5: uDMX / Lixada (libusb 16C0:05DC)
        udmx_page = QWidget()
        ud_p = QFormLayout(udmx_page)
        ud_p.setContentsMargins(0, 6, 0, 0)
        udmx_row = QHBoxLayout()
        self._cmb_udmx = QComboBox()
        btn_scan_udmx = QPushButton("Refresh Devices")
        btn_scan_udmx.clicked.connect(self.refresh_udmx_devices)
        udmx_row.addWidget(self._cmb_udmx, stretch=1)
        udmx_row.addWidget(btn_scan_udmx)
        ud_p.addRow("libusb Device (16C0:05DC):", udmx_row)

        self._spin_udmx_ch = QSpinBox()
        self._spin_udmx_ch.setRange(1, 512)
        self._spin_udmx_ch.setValue(self._settings.udmx_channels)
        self._spin_udmx_ch.setToolTip(
            "Number of DMX channels sent per frame (1–512). Lowering to 64–128 can improve stability on some Lixada clones."
        )
        ud_p.addRow("Max Channels:", self._spin_udmx_ch)

        self._udmx_note = QLabel(
            "Direct libusb driver (same protocol as QLC+ uDMX). "
            "Close QLC+ if running so macOS/Linux allows claiming the adapter."
        )
        self._udmx_note.setWordWrap(True)
        self._udmx_note.setStyleSheet("color: #b3b3b3; font-size: 11px;")
        ud_p.addRow(self._udmx_note)
        self._stack.addWidget(udmx_page)

        cfg_lay.addWidget(self._stack)

        # Connect / Disconnect Buttons
        btn_row = QHBoxLayout()
        self._btn_connect = QPushButton("Apply && Connect")
        self._btn_connect.setObjectName("PrimaryBtn")
        self._btn_connect.clicked.connect(self._on_connect)
        self._btn_disconnect = QPushButton("Disconnect")
        self._btn_disconnect.clicked.connect(self.disconnectRequested.emit)
        btn_row.addWidget(self._btn_connect)
        btn_row.addWidget(self._btn_disconnect)
        btn_row.addStretch(1)
        cfg_lay.addLayout(btn_row)

        top_row.addWidget(cfg_grp, stretch=2)

        # ---- Right Card: Live Diagnostics ----
        diag_grp = QGroupBox("Output Diagnostics")
        diag_lay = QFormLayout(diag_grp)
        diag_lay.setSpacing(10)
        self._diag_state = QLabel("Disconnected")
        self._diag_state.setStyleSheet("font-weight: 700; color: #b3b3b3;")
        self._diag_fps = QLabel("0.0 Hz")
        self._diag_pkts = QLabel("0")
        self._diag_active = QLabel("0 / 512")
        self._diag_peak = QLabel("0")
        diag_lay.addRow("Status:", self._diag_state)
        diag_lay.addRow("Actual TX Rate:", self._diag_fps)
        diag_lay.addRow("Frames Sent:", self._diag_pkts)
        diag_lay.addRow("Active Channels (>0):", self._diag_active)
        diag_lay.addRow("Peak Channel Value:", self._diag_peak)
        top_row.addWidget(diag_grp, stretch=1)

        layout.addLayout(top_row)

        # ---- Bottom Card: 512-Channel Universe Heatmap ----
        grid_grp = QGroupBox("Live DMX Universe Monitor (Channels 1 – 512, hover for exact value)")
        gl = QVBoxLayout(grid_grp)
        self.dmx_grid = DMXUniverseGrid()
        gl.addWidget(self.dmx_grid)
        layout.addWidget(grid_grp, stretch=1)

        self.refresh_serial_ports()
        self.refresh_udmx_devices()
        self.apply_settings(self._settings)

    def refresh_serial_ports(self) -> None:
        current = self._cmb_port.currentText().strip()
        self._cmb_port.clear()
        ports = list_serial_ports()
        for p in ports:
            self._cmb_port.addItem(p.display_label, p.device)
        if current:
            self._cmb_port.setEditText(current)
        elif ports:
            self._cmb_port.setCurrentIndex(0)
            self._cmb_port.setEditText(ports[0].device)
            self._usb_note.setText(
                f"Detected {len(ports)} serial port(s). On macOS pick /dev/cu.usbserial-* "
                "and close QLC+ so the adapter isn't busy."
            )
        else:
            self._usb_note.setText(
                "No FTDI serial adapter detected yet — if your adapter is a Lixada uDMX dongle, "
                "select 'uDMX / Lixada USB-DMX (libusb)' above instead."
            )

    def refresh_udmx_devices(self) -> None:
        prev_data = self._cmb_udmx.currentData()
        self._cmb_udmx.clear()
        devices = list_udmx_devices()
        for d in devices:
            self._cmb_udmx.addItem(d.display_label, d.identifier)
        if devices:
            if prev_data:
                idx = self._cmb_udmx.findData(prev_data)
                if idx >= 0:
                    self._cmb_udmx.setCurrentIndex(idx)
            self._udmx_note.setText(
                f"Detected {len(devices)} uDMX / Lixada adapter(s) via libusb! Click Apply & Connect."
            )
        else:
            self._cmb_udmx.addItem("Auto-detect first uDMX (16C0:05DC)", "")
            self._udmx_note.setText(
                "No uDMX / Lixada adapter (16C0:05DC) detected yet — plug it in and click Refresh Devices. "
                "Close QLC+ if it is currently using the dongle."
            )

    def _on_backend_changed(self) -> None:
        bid = str(self._cmb_backend.currentData())
        mapping = {
            "mock": 0,
            "open_dmx": 1,
            "dmx_usb_pro": 1,
            "artnet": 2,
            "sacn": 3,
            "qlc_ws": 4,
            "udmx": 5,
        }
        self._stack.setCurrentIndex(mapping.get(bid, 0))

    def _selected_serial_port(self) -> str:
        text = self._cmb_port.currentText().strip()
        if " — " in text:
            return text.split(" — ", 1)[0].strip()
        return text

    def current_settings(self) -> OutputSettings:
        return OutputSettings(
            backend=str(self._cmb_backend.currentData()),
            serial_port=self._selected_serial_port(),
            udmx_device=str(self._cmb_udmx.currentData() or ""),
            udmx_channels=self._spin_udmx_ch.value(),
            universe=self._spin_uni.value(),
            refresh_hz=self._spin_hz.value(),
            artnet_host=self._art_host.text().strip() or "127.0.0.1",
            artnet_port=self._art_port.value(),
            artnet_universe=self._art_uni.value(),
            sacn_host=self._sacn_host.text().strip(),
            sacn_universe=self._sacn_uni.value(),
            sacn_priority=self._sacn_prio.value(),
            qlc_ws_url=self._qlc_url.text().strip() or "ws://localhost:9999/qlcplusWS",
            qlc_universe_offset=self._qlc_offset.value(),
        )

    def _on_connect(self) -> None:
        self._settings = self.current_settings()
        self.connectRequested.emit(self._settings)

    def apply_settings(self, settings: OutputSettings) -> None:
        self._settings = OutputSettings(**settings.__dict__)
        idx = self._cmb_backend.findData(settings.backend)
        self._cmb_backend.setCurrentIndex(max(0, idx))
        self._spin_uni.setValue(settings.universe)
        self._spin_hz.setValue(settings.refresh_hz)
        if settings.serial_port:
            self._cmb_port.setEditText(settings.serial_port)
        if settings.udmx_device:
            uidx = self._cmb_udmx.findData(settings.udmx_device)
            if uidx >= 0:
                self._cmb_udmx.setCurrentIndex(uidx)
        self._spin_udmx_ch.setValue(max(1, min(512, int(settings.udmx_channels))))
        self._art_host.setText(settings.artnet_host)
        self._art_port.setValue(settings.artnet_port)
        self._art_uni.setValue(settings.artnet_universe)
        self._sacn_host.setText(settings.sacn_host)
        self._sacn_uni.setValue(settings.sacn_universe)
        self._sacn_prio.setValue(settings.sacn_priority)
        self._qlc_url.setText(settings.qlc_ws_url)
        self._qlc_offset.setValue(settings.qlc_universe_offset)
        self._on_backend_changed()

    def update_snapshot(self, snap: EngineSnapshot) -> None:
        self.dmx_grid.set_frame(snap.dmx_frame)
        self._diag_state.setText(snap.backend_status)
        if snap.backend_connected:
            self._diag_state.setStyleSheet("font-weight: 700; color: #1ed760;")
        elif snap.error_message:
            self._diag_state.setStyleSheet("font-weight: 700; color: #ff6b7a;")
        else:
            self._diag_state.setStyleSheet("font-weight: 700; color: #b3b3b3;")

        self._diag_fps.setText(f"{snap.output_fps:.1f} Hz")
        self._diag_pkts.setText(str(snap.packets_sent))
        active = sum(1 for v in snap.dmx_frame if v > 0)
        peak = max(snap.dmx_frame) if snap.dmx_frame else 0
        self._diag_active.setText(f"{active} / 512")
        self._diag_peak.setText(str(peak))

        if snap.error_message:
            self._err_label.setText(snap.error_message)
            self._err_banner.setVisible(True)
        else:
            self._err_banner.setVisible(False)
