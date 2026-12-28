"""Fixtures / Patch tab with profile selector, zone assignment, per-fixture mode override, and QLC+ .qxw import."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..models import (
    ANALYSIS_MODES,
    FIXTURE_PROFILES,
    Fixture,
    Zone,
    find_address_overlaps,
    make_id,
)
from ..qxw_importer import load_qxw_fixtures
from .theme import is_glass


class _FixtureDialog(QDialog):
    """Add / Edit Fixture modal dialog."""

    def __init__(
        self,
        zones: list[Zone],
        fixture: Fixture | None = None,
        suggested_addr: int = 1,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Fixture" if fixture else "Add Fixture")
        self.setMinimumWidth(360)
        self._editing = fixture
        self._zones = zones

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(8)

        self._name = QLineEdit(fixture.name if fixture else f"Wash {suggested_addr}")
        self._profile = QComboBox()
        for prof, chs in FIXTURE_PROFILES.items():
            self._profile.addItem(f"{prof} ({'-'.join(chs)})", prof)
        if fixture and fixture.profile in FIXTURE_PROFILES:
            self._profile.setCurrentIndex(list(FIXTURE_PROFILES.keys()).index(fixture.profile))

        self._uni = QSpinBox()
        self._uni.setRange(1, 64)
        self._uni.setValue(fixture.universe if fixture else 1)

        self._addr = QSpinBox()
        self._addr.setRange(1, 512)
        self._addr.setValue(fixture.address if fixture else suggested_addr)

        self._zone = QComboBox()
        self._zone.addItem("(None / Frame Mean)", None)
        for z in zones:
            self._zone.addItem(z.name, z.id)
        if fixture and fixture.zone_id:
            idx = self._zone.findData(fixture.zone_id)
            if idx >= 0:
                self._zone.setCurrentIndex(idx)
        elif zones:
            self._zone.setCurrentIndex(1)

        self._dom_idx = QSpinBox()
        self._dom_idx.setRange(1, 8)
        self._dom_idx.setValue((fixture.dominant_index + 1) if fixture else 1)

        self._mode = QComboBox()
        self._mode.addItem("Inherit Global Mode", "inherit")
        for key, label in ANALYSIS_MODES:
            self._mode.addItem(label, key)
        if fixture:
            midx = self._mode.findData(fixture.analysis_mode)
            if midx >= 0:
                self._mode.setCurrentIndex(midx)

        self._trim = QDoubleSpinBox()
        self._trim.setRange(0.0, 1.0)
        self._trim.setSingleStep(0.05)
        self._trim.setValue(fixture.dimmer_scale if fixture else 1.0)

        self._enabled = QCheckBox("Enabled")
        self._enabled.setChecked(fixture.enabled if fixture else True)

        form.addRow("Name:", self._name)
        form.addRow("Profile / Channels:", self._profile)
        form.addRow("Universe:", self._uni)
        form.addRow("DMX Start Address:", self._addr)
        form.addRow("Assigned Zone:", self._zone)
        form.addRow("Dominant Color Slot:", self._dom_idx)
        form.addRow("Analysis Mode:", self._mode)
        form.addRow("Dimmer Trim (0..1):", self._trim)
        form.addRow("", self._enabled)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def build_fixture(self) -> Fixture:
        profile = str(self._profile.currentData())
        channels = list(FIXTURE_PROFILES[profile])
        return Fixture(
            id=self._editing.id if self._editing else make_id("fix"),
            name=self._name.text().strip() or "Fixture",
            profile=profile,
            channels=channels,
            universe=self._uni.value(),
            address=self._addr.value(),
            zone_id=self._zone.currentData(),
            dominant_index=self._dom_idx.value() - 1,
            analysis_mode=str(self._mode.currentData()),
            dimmer_scale=self._trim.value(),
            enabled=self._enabled.isChecked(),
            manufacturer=self._editing.manufacturer if self._editing else "Generic",
            model=self._editing.model if self._editing else f"LED {profile}",
            qxw_mode=self._editing.qxw_mode if self._editing else "",
        )


class FixturesTab(QWidget):
    """Fixture patch manager with overlap validation and QLC+ .qxw import."""

    fixturesChanged = Signal(list)  # list[Fixture]

    def __init__(
        self,
        fixtures: list[Fixture],
        zones: list[Zone],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._fixtures: list[Fixture] = list(fixtures)
        self._zones: list[Zone] = list(zones)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # Toolbar
        bar = QHBoxLayout()
        bar.setSpacing(6)
        btn_add = QPushButton("+ Add Fixture")
        btn_add.setObjectName("PrimaryBtn")
        btn_add.clicked.connect(self._add_fixture)
        btn_edit = QPushButton("Edit Selected")
        btn_edit.clicked.connect(self._edit_selected)
        btn_del = QPushButton("Delete Selected")
        btn_del.clicked.connect(self._delete_selected)
        btn_auto = QPushButton("Auto-Patch Sequential")
        btn_auto.setToolTip("Re-address all fixtures back-to-back starting at U1:001")
        btn_auto.clicked.connect(self._auto_patch)
        btn_qxw = QPushButton("Import QLC+ .qxw...")
        btn_qxw.clicked.connect(self._import_qxw)

        bar.addWidget(btn_add)
        bar.addWidget(btn_edit)
        bar.addWidget(btn_del)
        bar.addWidget(btn_auto)
        bar.addStretch(1)
        bar.addWidget(btn_qxw)
        layout.addLayout(bar)

        # Overlap warning banner
        self._warn_banner = QFrame()
        self._warn_banner.setObjectName("WarnBanner")
        wl = QHBoxLayout(self._warn_banner)
        wl.setContentsMargins(10, 6, 10, 6)
        self._warn_label = QLabel("")
        self._warn_label.setWordWrap(True)
        wl.addWidget(self._warn_label)
        self._warn_banner.setVisible(False)
        layout.addWidget(self._warn_banner)

        # Table
        self._table = QTableWidget(0, 9)
        self._table.setHorizontalHeaderLabels(
            ["On", "Name", "Universe", "DMX Addr", "Profile / Channels", "Zone", "Color #", "Mode", "Trim"]
        )
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.doubleClicked.connect(self._edit_selected)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self._table, stretch=1)

        footer = QLabel(
            "Note: Double-click any fixture to change its profile, DMX address, zone, dominant slot, "
            "or per-fixture analysis mode. QLC+ .qxw files store Universe/Address as 0-indexed and are "
            "converted automatically to 1-indexed DMX addresses."
        )
        footer.setWordWrap(True)
        footer.setStyleSheet("color: #a0a0ae; font-size: 13px;")
        layout.addWidget(footer)

        self._refresh_table()

    def _next_free_address(self) -> int:
        if not self._fixtures:
            return 1
        max_end = max(f.end_address for f in self._fixtures if f.universe == 1) if any(f.universe == 1 for f in self._fixtures) else 0
        return min(512, max_end + 1)

    def _zone_name(self, zone_id: str | None) -> str:
        if not zone_id:
            return "—"
        for z in self._zones:
            if z.id == zone_id:
                return z.name
        return "—"

    def set_zones(self, zones: list[Zone]) -> None:
        self._zones = list(zones)
        self._refresh_table()

    def apply_fixtures(self, fixtures: list[Fixture]) -> None:
        self._fixtures = list(fixtures)
        self._refresh_table()

    def refresh_theme(self) -> None:
        self._refresh_table()

    def current_fixtures(self) -> list[Fixture]:
        return list(self._fixtures)

    def _refresh_table(self) -> None:
        self._table.setRowCount(len(self._fixtures))
        for row, fx in enumerate(self._fixtures):
            on_item = QTableWidgetItem("✓" if fx.enabled else "—")
            on_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            on_color = Qt.GlobalColor.white if is_glass() else Qt.GlobalColor.green
            on_item.setForeground(on_color if fx.enabled else Qt.GlobalColor.gray)

            addr_text = f"{fx.address:03d}–{fx.end_address:03d} ({fx.channel_count}ch)"
            prof_text = f"{fx.profile} [{' '.join(fx.channels)}]"
            mode_text = "Global" if fx.analysis_mode == "inherit" else fx.analysis_mode.title()

            items = [
                on_item,
                QTableWidgetItem(fx.name),
                QTableWidgetItem(f"U{fx.universe}"),
                QTableWidgetItem(addr_text),
                QTableWidgetItem(prof_text),
                QTableWidgetItem(self._zone_name(fx.zone_id)),
                QTableWidgetItem(f"#{fx.dominant_index + 1}"),
                QTableWidgetItem(mode_text),
                QTableWidgetItem(f"{int(round(fx.dimmer_scale * 100))}%"),
            ]
            for col, it in enumerate(items):
                if col in (0, 2, 6, 7, 8):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._table.setItem(row, col, it)

        overlaps = find_address_overlaps(self._fixtures)
        if overlaps:
            details = ", ".join(f"{a} ↔ {b} (U{u})" for a, b, u in overlaps[:4])
            self._warn_label.setText(f"DMX address overlap detected: {details}")
            self._warn_banner.setVisible(True)
        else:
            self._warn_banner.setVisible(False)

    def _add_fixture(self) -> None:
        dlg = _FixtureDialog(self._zones, suggested_addr=self._next_free_address(), parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._fixtures.append(dlg.build_fixture())
            self._refresh_table()
            self.fixturesChanged.emit(list(self._fixtures))

    def _edit_selected(self) -> None:
        row = self._table.currentRow()
        if not (0 <= row < len(self._fixtures)):
            return
        dlg = _FixtureDialog(self._zones, fixture=self._fixtures[row], parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._fixtures[row] = dlg.build_fixture()
            self._refresh_table()
            self.fixturesChanged.emit(list(self._fixtures))

    def _delete_selected(self) -> None:
        row = self._table.currentRow()
        if not (0 <= row < len(self._fixtures)):
            return
        del self._fixtures[row]
        self._refresh_table()
        self.fixturesChanged.emit(list(self._fixtures))

    def _auto_patch(self) -> None:
        addr = 1
        for fx in self._fixtures:
            fx.universe = 1
            fx.address = min(512, addr)
            addr += fx.channel_count
        self._refresh_table()
        self.fixturesChanged.emit(list(self._fixtures))

    def _import_qxw(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import QLC+ Workspace Patch",
            "",
            "QLC+ Workspace (*.qxw);;XML Files (*.xml);;All Files (*)",
        )
        if not path:
            return
        try:
            imported = load_qxw_fixtures(path, zones=self._zones)
        except Exception as exc:
            QMessageBox.critical(self, "QXW Import Failed", f"Could not parse '{path}':\n{exc}")
            return

        if not imported:
            QMessageBox.information(
                self,
                "No Fixtures Found",
                "No <Fixture> patch entries were found in the selected .qxw file.",
            )
            return

        self._fixtures = imported
        self._refresh_table()
        self.fixturesChanged.emit(list(self._fixtures))
        QMessageBox.information(
            self,
            "QXW Patch Imported",
            f"Imported {len(imported)} fixture(s) from QLC+ workspace.",
        )
