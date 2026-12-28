"""Output / USB-DMX tab: pluggable backend selection, serial & libusb scan, Art-Net/sACN/QLC+ WS settings, and DMX heatmap."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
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
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..dmx_output import BACKEND_CHOICES, list_serial_ports, list_udmx_devices
from ..engine import EngineSnapshot
from ..models import OutputSettings
from .widgets import DMXUniverseGrid
from .theme import set_style


_MONO_VALUE_STYLE = (
    "font-family: 'JetBrains Mono', 'SF Mono', 'Consolas', monospace; "
    "font-weight: 600; color: #e5e5e5; background: transparent;"
)


class OutputTab(QWidget):
    """DMX transport configuration, connection status, and live 512-channel monitor."""

    connectRequested = Signal(object)  # OutputSettings
    disconnectRequested = Signal()
    settingsChanged = Signal(object)  # OutputSettings (emitted on edits for persistence)

    def __init__(self, settings: OutputSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = OutputSettings(**settings.__dict__)
        self._applying = False
        self._last_diag_state_key: str = ""
        self._last_diag_raw_text: str = ""
        self._last_err_text: str = ""
        self._last_dmx_frame: bytes = b""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        # Error banner (toggled only when error text changes to prevent layout thrash)
        self._err_banner = QFrame()
        self._err_banner.setObjectName("ErrorBanner")
        self._err_banner.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        eb = QHBoxLayout(self._err_banner)
        eb.setContentsMargins(10, 6, 10, 6)
        self._err_label = QLabel("")
        self._err_label.setWordWrap(True)
        self._err_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        eb.addWidget(self._err_label)
        self._err_banner.setVisible(False)
        layout.addWidget(self._err_banner)

        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        # ---- Left Card: Backend & Connection ----
        cfg_grp = QGroupBox("Output Transport")
        cfg_grp.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        cfg_grp.setMinimumWidth(420)
        cfg_lay = QVBoxLayout(cfg_grp)
        cfg_lay.setSpacing(8)

        form_top = QFormLayout()
        form_top.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_top.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form_top.setHorizontalSpacing(10)
        form_top.setVerticalSpacing(6)

        self._cmb_backend = QComboBox()
        self._cmb_backend.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_backend.setMinimumContentsLength(18)
        self._cmb_backend.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for bid, label in BACKEND_CHOICES:
            self._cmb_backend.addItem(label, bid)
        self._cmb_backend.currentIndexChanged.connect(self._on_backend_changed)
        self._cmb_backend.currentIndexChanged.connect(self._emit_settings_changed)

        self._spin_uni = QSpinBox()
        self._spin_uni.setRange(1, 64)
        self._spin_uni.setValue(self._settings.universe)
        self._spin_uni.valueChanged.connect(self._emit_settings_changed)

        self._spin_hz = QDoubleSpinBox()
        self._spin_hz.setRange(5.0, 44.0)
        self._spin_hz.setSingleStep(1.0)
        self._spin_hz.setSuffix(" Hz")
        self._spin_hz.setValue(self._settings.refresh_hz)
        self._spin_hz.setToolTip("DMX512 max universe refresh is 44 Hz. 25–35 Hz is ideal for USB-DMX & Lixada uDMX.")
        self._spin_hz.valueChanged.connect(self._emit_settings_changed)

        form_top.addRow("Backend:", self._cmb_backend)
        form_top.addRow("Active Patch Universe:", self._spin_uni)
        form_top.addRow("Refresh Rate:", self._spin_hz)
        cfg_lay.addLayout(form_top)

        # Fixed-height stacked settings per transport so switching backends never shakes the layout.
        self._stack = QStackedWidget()
        self._stack.setFixedHeight(148)
        self._stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        # 0: Mock
        mock_page = QWidget()
        mp = QVBoxLayout(mock_page)
        mp.setContentsMargins(0, 6, 0, 0)
        mock_info = QLabel(
            "Test mode simulates a live 512-channel universe in memory. No lights are driven. "
            "Use the live fixture swatches and DMX Universe Heatmap below to verify output."
        )
        mock_info.setWordWrap(True)
        mock_info.setStyleSheet("color: #b3b3b3; background: transparent;")
        mp.addWidget(mock_info)
        mp.addStretch(1)
        self._stack.addWidget(mock_page)

        # 1: USB-DMX Serial (Open DMX / DMX USB Pro)
        usb_page = QWidget()
        usb_v = QVBoxLayout(usb_page)
        usb_v.setContentsMargins(0, 6, 0, 0)
        usb_v.setSpacing(6)
        up = QFormLayout()
        up.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        up.setHorizontalSpacing(10)
        port_row = QHBoxLayout()
        port_row.setSpacing(6)
        self._cmb_port = QComboBox()
        self._cmb_port.setEditable(True)
        self._cmb_port.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_port.setMinimumContentsLength(10)
        self._cmb_port.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._cmb_port.lineEdit().setPlaceholderText("/dev/cu.usbserial-* or COM3")
        self._cmb_port.currentTextChanged.connect(self._emit_settings_changed)
        btn_scan = QPushButton("Refresh")
        btn_scan.setToolTip("Rescan available FTDI / serial DMX ports")
        btn_scan.setMinimumWidth(82)
        btn_scan.setStyleSheet("padding: 5px 10px;")
        btn_scan.clicked.connect(self.refresh_serial_ports)
        port_row.addWidget(self._cmb_port, stretch=1)
        port_row.addWidget(btn_scan)
        up.addRow("Serial Port:", port_row)
        usb_v.addLayout(up)
        self._usb_note = QLabel(
            "Open DMX uses 250k baud 8N2 with host-timed BREAK/MAB. "
            "DMX USB Pro wraps frames in [0x7E 0x06 lenL lenH 0x00 ..512.. 0xE7]. "
            "Close QLC+ if it currently holds the port."
        )
        self._usb_note.setWordWrap(True)
        self._usb_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._usb_note.setStyleSheet("color: #b3b3b3; font-size: 13px; background: transparent;")
        usb_v.addWidget(self._usb_note)
        usb_v.addStretch(1)
        self._stack.addWidget(usb_page)

        # 2: Art-Net
        art_page = QWidget()
        ap = QFormLayout(art_page)
        ap.setContentsMargins(0, 6, 0, 0)
        ap.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        ap.setHorizontalSpacing(10)
        ap.setVerticalSpacing(6)
        self._art_host = QLineEdit(self._settings.artnet_host)
        self._art_host.textChanged.connect(self._emit_settings_changed)
        self._art_port = QSpinBox()
        self._art_port.setRange(1, 65535)
        self._art_port.setValue(self._settings.artnet_port)
        self._art_port.valueChanged.connect(self._emit_settings_changed)
        self._art_uni = QSpinBox()
        self._art_uni.setRange(0, 32767)
        self._art_uni.setValue(self._settings.artnet_universe)
        self._art_uni.valueChanged.connect(self._emit_settings_changed)
        ap.addRow("Target Host:", self._art_host)
        ap.addRow("UDP Port:", self._art_port)
        ap.addRow("Art-Net Universe:", self._art_uni)
        self._stack.addWidget(art_page)

        # 3: sACN / E1.31
        sacn_page = QWidget()
        sp = QFormLayout(sacn_page)
        sp.setContentsMargins(0, 6, 0, 0)
        sp.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        sp.setHorizontalSpacing(10)
        sp.setVerticalSpacing(6)
        self._sacn_host = QLineEdit(self._settings.sacn_host)
        self._sacn_host.setPlaceholderText("Leave blank for multicast 239.255.0.U")
        self._sacn_host.textChanged.connect(self._emit_settings_changed)
        self._sacn_uni = QSpinBox()
        self._sacn_uni.setRange(1, 63999)
        self._sacn_uni.setValue(self._settings.sacn_universe)
        self._sacn_uni.valueChanged.connect(self._emit_settings_changed)
        self._sacn_prio = QSpinBox()
        self._sacn_prio.setRange(0, 200)
        self._sacn_prio.setValue(self._settings.sacn_priority)
        self._sacn_prio.valueChanged.connect(self._emit_settings_changed)
        sp.addRow("Unicast Host:", self._sacn_host)
        sp.addRow("sACN Universe:", self._sacn_uni)
        sp.addRow("Priority (0..200):", self._sacn_prio)
        self._stack.addWidget(sacn_page)

        # 4: QLC+ WebSocket Bridge
        qlc_page = QWidget()
        qlc_v = QVBoxLayout(qlc_page)
        qlc_v.setContentsMargins(0, 6, 0, 0)
        qlc_v.setSpacing(6)
        qp = QFormLayout()
        qp.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        qp.setHorizontalSpacing(10)
        qp.setVerticalSpacing(6)
        self._qlc_url = QLineEdit(self._settings.qlc_ws_url)
        self._qlc_url.textChanged.connect(self._emit_settings_changed)
        self._qlc_offset = QSpinBox()
        self._qlc_offset.setRange(0, 4096)
        self._qlc_offset.setValue(self._settings.qlc_universe_offset)
        self._qlc_offset.valueChanged.connect(self._emit_settings_changed)
        qp.addRow("WebSocket URL:", self._qlc_url)
        qp.addRow("Channel Offset:", self._qlc_offset)
        qlc_v.addLayout(qp)
        qlc_note = QLabel(
            "Launch QLC+ with: qlcplus --web\n"
            "Sends delta-compressed CH|<ch>|<val> updates to QLC+'s Simple Desk."
        )
        qlc_note.setWordWrap(True)
        qlc_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        qlc_note.setStyleSheet("color: #b3b3b3; font-size: 13px; background: transparent;")
        qlc_v.addWidget(qlc_note)
        qlc_v.addStretch(1)
        self._stack.addWidget(qlc_page)

        # 5: uDMX / Lixada (libusb 16C0:05DC)
        udmx_page = QWidget()
        udmx_v = QVBoxLayout(udmx_page)
        udmx_v.setContentsMargins(0, 6, 0, 0)
        udmx_v.setSpacing(6)
        ud_p = QFormLayout()
        ud_p.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        ud_p.setHorizontalSpacing(10)
        ud_p.setVerticalSpacing(6)
        udmx_row = QHBoxLayout()
        udmx_row.setSpacing(6)
        self._cmb_udmx = QComboBox()
        self._cmb_udmx.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._cmb_udmx.setMinimumContentsLength(10)
        self._cmb_udmx.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._cmb_udmx.currentIndexChanged.connect(self._emit_settings_changed)
        btn_scan_udmx = QPushButton("Refresh")
        btn_scan_udmx.setToolTip("Rescan connected uDMX / Lixada (16C0:05DC) libusb devices")
        btn_scan_udmx.setMinimumWidth(82)
        btn_scan_udmx.setStyleSheet("padding: 5px 10px;")
        btn_scan_udmx.clicked.connect(self.refresh_udmx_devices)
        udmx_row.addWidget(self._cmb_udmx, stretch=1)
        udmx_row.addWidget(btn_scan_udmx)
        ud_p.addRow("libusb Device:", udmx_row)

        self._spin_udmx_ch = QSpinBox()
        self._spin_udmx_ch.setRange(1, 512)
        self._spin_udmx_ch.setValue(self._settings.udmx_channels)
        self._spin_udmx_ch.setToolTip(
            "Number of DMX channels sent per frame (1–512). Lowering to 64–128 can improve stability on some Lixada clones."
        )
        self._spin_udmx_ch.valueChanged.connect(self._emit_settings_changed)
        ud_p.addRow("Max Channels:", self._spin_udmx_ch)
        udmx_v.addLayout(ud_p)

        self._udmx_note = QLabel(
            "Direct libusb driver (same protocol as QLC+ uDMX). "
            "Close QLC+ if running so macOS/Linux allows claiming the adapter."
        )
        self._udmx_note.setWordWrap(True)
        self._udmx_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._udmx_note.setStyleSheet("color: #b3b3b3; font-size: 13px; background: transparent;")
        udmx_v.addWidget(self._udmx_note)
        udmx_v.addStretch(1)
        self._stack.addWidget(udmx_page)

        cfg_lay.addWidget(self._stack)

        # Connect / Disconnect Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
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

        # ---- Right Card: Live Diagnostics (fixed geometry to eliminate tick-by-tick shake) ----
        diag_grp = QGroupBox("Output Diagnostics")
        diag_grp.setFixedWidth(300)
        diag_grp.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        diag_lay = QFormLayout(diag_grp)
        diag_lay.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        diag_lay.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        diag_lay.setHorizontalSpacing(10)
        diag_lay.setVerticalSpacing(12)

        self._diag_state = QLabel("Disconnected")
        self._diag_state.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._diag_state.setMinimumWidth(145)
        self._diag_state.setFixedHeight(18)
        self._diag_state.setStyleSheet("font-weight: 700; color: #b3b3b3; background: transparent;")

        self._diag_fps = QLabel("0.0 Hz")
        self._diag_fps.setStyleSheet(_MONO_VALUE_STYLE)
        self._diag_fps.setMinimumWidth(90)
        self._diag_fps.setFixedHeight(18)

        self._diag_pkts = QLabel("0")
        self._diag_pkts.setStyleSheet(_MONO_VALUE_STYLE)
        self._diag_pkts.setMinimumWidth(90)
        self._diag_pkts.setFixedHeight(18)

        self._diag_active = QLabel("0 / 512")
        self._diag_active.setStyleSheet(_MONO_VALUE_STYLE)
        self._diag_active.setMinimumWidth(90)
        self._diag_active.setFixedHeight(18)

        self._diag_peak = QLabel("0")
        self._diag_peak.setStyleSheet(_MONO_VALUE_STYLE)
        self._diag_peak.setMinimumWidth(90)
        self._diag_peak.setFixedHeight(18)

        diag_lay.addRow("Status:", self._diag_state)
        diag_lay.addRow("TX Rate:", self._diag_fps)
        diag_lay.addRow("Frames Sent:", self._diag_pkts)
        diag_lay.addRow("Active Channels:", self._diag_active)
        diag_lay.addRow("Peak Value:", self._diag_peak)
        top_row.addWidget(diag_grp, stretch=0)

        layout.addLayout(top_row)

        # ---- Bottom Card: 512-Channel Universe Heatmap ----
        grid_grp = QGroupBox("Live DMX Universe Monitor (Channels 1 – 512, hover for exact value)")
        grid_grp.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        gl = QVBoxLayout(grid_grp)
        gl.setContentsMargins(8, 8, 8, 8)
        self.dmx_grid = DMXUniverseGrid()
        gl.addWidget(self.dmx_grid)
        layout.addWidget(grid_grp, stretch=1)

        self.refresh_serial_ports()
        self.refresh_udmx_devices()
        self.apply_settings(self._settings)

    def _emit_settings_changed(self) -> None:
        if self._applying:
            return
        self._settings = self.current_settings()
        self.settingsChanged.emit(self._settings)

    def refresh_serial_ports(self) -> None:
        prev_applying = self._applying
        self._applying = True
        try:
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
        finally:
            self._applying = prev_applying

    def refresh_udmx_devices(self) -> None:
        prev_applying = self._applying
        self._applying = True
        try:
            prev_data = self._cmb_udmx.currentData() or self._settings.udmx_device
            self._cmb_udmx.clear()
            devices = list_udmx_devices()
            self._cmb_udmx.addItem("Auto-detect first uDMX (16C0:05DC)", "")
            for d in devices:
                self._cmb_udmx.addItem(d.display_label, d.identifier)
            if prev_data:
                idx = self._cmb_udmx.findData(prev_data)
                if idx < 0:
                    # Preserve saved device selection even when adapter is currently unplugged.
                    self._cmb_udmx.addItem(f"Saved device ({prev_data}) — unplugged", prev_data)
                    idx = self._cmb_udmx.findData(prev_data)
                if idx >= 0:
                    self._cmb_udmx.setCurrentIndex(idx)
            elif devices:
                self._cmb_udmx.setCurrentIndex(1)

            if devices:
                self._udmx_note.setText(
                    f"Detected {len(devices)} uDMX / Lixada adapter(s) via libusb! Click Apply & Connect."
                )
            else:
                self._udmx_note.setText(
                    "No uDMX / Lixada adapter (16C0:05DC) detected yet — plug it in and click Refresh Devices. "
                    "Close QLC+ if it is currently using the dongle."
                )
        finally:
            self._applying = prev_applying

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
        self._applying = True
        try:
            self._settings = OutputSettings(**settings.__dict__)
            idx = self._cmb_backend.findData(settings.backend)
            self._cmb_backend.setCurrentIndex(max(0, idx))
            self._spin_uni.setValue(settings.universe)
            self._spin_hz.setValue(settings.refresh_hz)
            self._cmb_port.setEditText(settings.serial_port or "")
            if settings.udmx_device:
                uidx = self._cmb_udmx.findData(settings.udmx_device)
                if uidx < 0:
                    self._cmb_udmx.addItem(f"Saved device ({settings.udmx_device}) — unplugged", settings.udmx_device)
                    uidx = self._cmb_udmx.findData(settings.udmx_device)
                if uidx >= 0:
                    self._cmb_udmx.setCurrentIndex(uidx)
            else:
                self._cmb_udmx.setCurrentIndex(0)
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
        finally:
            self._applying = False

    def _set_diag_status(self, text: str, state_key: str) -> None:
        if state_key != self._last_diag_state_key:
            self._last_diag_state_key = state_key
            color = {
                "ok": "#1ed760",
                "err": "#ff6b7a",
                "off": "#b3b3b3",
            }.get(state_key, "#b3b3b3")
            set_style(self._diag_state, f"font-weight: 700; color: {color}; background: transparent;")

        if text != self._last_diag_raw_text:
            self._last_diag_raw_text = text
            self._diag_state.setToolTip(text)
            avail = max(80, self._diag_state.width() - 2)
            elided = self._diag_state.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, avail)
            self._diag_state.setText(elided)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._last_diag_raw_text:
            avail = max(80, self._diag_state.width() - 2)
            elided = self._diag_state.fontMetrics().elidedText(
                self._last_diag_raw_text, Qt.TextElideMode.ElideRight, avail
            )
            self._diag_state.setText(elided)

    def update_snapshot(self, snap: EngineSnapshot) -> None:
        if snap.dmx_frame != self._last_dmx_frame:
            self._last_dmx_frame = snap.dmx_frame
            self.dmx_grid.set_frame(snap.dmx_frame)
            active = sum(1 for v in snap.dmx_frame if v > 0)
            peak = max(snap.dmx_frame) if snap.dmx_frame else 0
            self._diag_active.setText(f"{active} / 512")
            self._diag_peak.setText(str(peak))

        state_key = "ok" if snap.backend_connected else ("err" if snap.error_message else "off")
        self._set_diag_status(snap.backend_status, state_key)

        fps_text = f"{snap.output_fps:4.1f} Hz"
        if self._diag_fps.text() != fps_text:
            self._diag_fps.setText(fps_text)
        pkts_text = str(snap.packets_sent)
        if self._diag_pkts.text() != pkts_text:
            self._diag_pkts.setText(pkts_text)

        err_msg = snap.engine_error or snap.error_message or ""
        if err_msg != self._last_err_text:
            self._last_err_text = err_msg
            if err_msg:
                self._err_label.setText(err_msg)
                self._err_banner.setVisible(True)
            else:
                self._err_banner.setVisible(False)
                self._err_label.setText("")
