"""Halaman Rekomendasi Pengadaan."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.components.dialogs import ConfirmDialog, FormDialog, ProcurementEditDialog
from app.components.layout import PageBase
from app.components.widgets import (
    Badge,
    Card,
    Divider,
    ElidedLabel,
    EmptyState,
    Field,
    IconBox,
    IconButton,
    InlineBanner,
    ResponsiveCardRow,
    SectionHeader,
    StatTile,
    Table,
    ThemedButton,
    fit_dialog_to_screen,
)
from app.core.async_worker import AsyncRunner
from app.core.theme import theme
from app.core.utils import format_date, format_datetime, number, rupiah, urgency_label, past_period
from app.pages.common import PageNotice, clear_layout, download_export


URGENCY_TONES = {
    "kritis": "danger",
    "tinggi": "warning",
    "sedang": "info",
    "rendah": "success",
}

STATUS_LABELS = {
    "draft": "Draf",
    "approved": "Disetujui",
    "partially_received": "Diterima sebagian",
    "received": "Diterima lengkap",
    "cancelled": "Dibatalkan",
}

STATUS_TONES = {
    "draft": "warning",
    "approved": "info",
    "partially_received": "primary",
    "received": "success",
    "cancelled": "neutral",
}


def procurement_status_label(status: str | None) -> str:
    key = status or "draft"
    return STATUS_LABELS.get(key, key.replace("_", " ").title())


def procurement_status_tone(status: str | None) -> str:
    return STATUS_TONES.get(status or "draft", "neutral")


def receipt_summary(data: dict) -> str:
    """Ringkasan kemajuan penerimaan barang sebuah rekomendasi."""
    status = data.get("status", "draft")
    if status in {"draft", "cancelled"}:
        return ""
    items = data.get("items", []) or []
    total_units = int(
        data.get("total_units", sum(int(item.get("final_qty", 0) or 0) for item in items)) or 0
    )
    received = int(
        data.get("total_received_qty", sum(int(item.get("received_qty", 0) or 0) for item in items)) or 0
    )
    remaining = int(data.get("total_remaining_qty", max(0, total_units - received)) or 0)
    total_items = int(data.get("total_items", len(items)) or 0)
    completed = int(data.get("completed_items", sum(
        1 for item in items
        if int(item.get("final_qty", 0) or 0) > 0
        and int(item.get("final_qty", 0) or 0) - int(item.get("received_qty", 0) or 0) <= 0
    )) or 0)
    # Item dengan jumlah final 0 tidak dihitung sebagai item yang menunggu diterima.
    active_items = sum(1 for item in items if int(item.get("final_qty", 0) or 0) > 0)
    item_total = active_items or total_items
    if status == "received" or (total_units > 0 and remaining == 0 and received > 0):
        text = f"Diterima lengkap {number(received)} dari {number(total_units)} unit"
        if item_total:
            text += f" ({number(completed)} dari {number(item_total)} item pembelian selesai)"
        received_at = data.get("received_at")
        if received_at:
            text += f" · penerimaan terakhir {format_datetime(received_at)}"
        return text + ". Stok obat sudah diperbarui dan mutasi tercatat."
    if received > 0:
        return (
            f"Penerimaan sebagian: {number(received)} dari {number(total_units)} unit sudah diterima "
            f"({number(completed)} dari {number(item_total)} item pembelian selesai). Sisa {number(remaining)} unit."
        )
    return f"Belum ada barang diterima. Total {number(total_units)} unit menunggu penerimaan barang."


def receipt_summary_tone(data: dict) -> str:
    return "success" if data.get("status") == "received" else "info"


def coverage_warning(details: dict) -> str:
    items = []
    if count := details.get("unverified_inventory"):
        items.append(f"{count} obat dilewati karena stok belum dikonfirmasi.")
    if count := details.get("missing_forecasts"):
        items.append(f"{count} obat tidak memiliki prakiraan yang cocok.")
    if count := details.get("missing_costs"):
        items.append(f"Biaya belum mencakup {count} obat tanpa harga beli.")
    return " ".join(items)


def budget_total(value, missing, count):
    if missing and missing >= count:
        return "—"
    return rupiah(value)


def draft_warning(data: dict) -> str:
    end = data.get("forecast_end")
    details = data.get("assumptions") or {}
    messages = []
    if past_period(end):
        messages.append(f"Prakiraan berakhir {format_date(end)}.")
    elif not end:
        messages.append("Tanggal akhir prakiraan tidak tersedia.")
    if details.get("mixed_periods"):
        messages.append("Periode prakiraan antarobat berbeda.")
    if warning := coverage_warning(details):
        messages.append(warning)
    return " ".join(messages)


def signed_number(value: Any) -> str:
    try:
        numeric = float(value or 0)
    except (TypeError, ValueError):
        return str(value)
    if abs(numeric) < 1e-9:
        return "0"
    return ("+" if numeric > 0 else "−") + number(abs(numeric))


def signed_rupiah(value: Any) -> str:
    try:
        numeric = float(value or 0)
    except (TypeError, ValueError):
        return str(value)
    if abs(numeric) < 0.005:
        return "Rp 0"
    return ("+" if numeric > 0 else "−") + rupiah(abs(numeric))


def signed_percent(value: Any) -> str:
    if value is None:
        return "—"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "—"
    if abs(numeric) < 0.05:
        return "0%"
    return f"{'+' if numeric > 0 else '−'}{number(abs(numeric), 1)}%"


def simulation_message(data: dict) -> str:
    """Ringkasan kalimat dampak simulasi terhadap pengaturan aktif."""
    scenario = data.get("scenario", {}) or {}
    delta = data.get("delta", {}) or {}
    base = data.get("baseline", {}) or {}
    sim = data.get("simulated", {}) or {}
    if not data.get("changed"):
        return (
            "Asumsi simulasi sama dengan pengaturan aktif. Ubah waktu tunggu, stok pengaman, "
            "atau pembulatan untuk melihat dampak pada jumlah beli dan biaya."
        )
    label = (
        f"Simulasi (waktu tunggu {scenario.get('lead_time_days', 0)} hari, "
        f"stok pengaman {scenario.get('safety_stock_days', 0)} hari, "
        f"pembulatan {scenario.get('rounding_unit', 1)} unit): "
    )
    changed_items = int(delta.get("changed_items", 0) or 0)
    if changed_items == 0:
        return (
            label
            + f"jumlah usulan tidak berubah, estimasi biaya tetap {rupiah(sim.get('total_estimated_cost', 0))}."
        )
    base_units = float(base.get("total_units", 0) or 0)
    delta_units = int(delta.get("total_units", 0) or 0)
    unit_pct = (delta_units / base_units * 100) if base_units else None
    total_items = int(sim.get("total_items", 0) or 0)
    return (
        label
        + f"total usulan {signed_number(delta_units)} unit ({signed_percent(unit_pct)}) "
        + f"dan estimasi biaya {signed_rupiah(delta.get('total_estimated_cost', 0))} "
        + f"({signed_percent(delta.get('cost_percent'))}) dibanding pengaturan aktif. "
        + f"{changed_items} dari {total_items} item berubah "
        + f"({int(delta.get('increased_items', 0) or 0)} naik, "
        + f"{int(delta.get('decreased_items', 0) or 0)} turun)."
    )


def fixed_weeks(today=None):
    start = (today or date.today()) + timedelta(days=1)
    if start.year != 2026:
        return 0
    return ((date(2026, 12, 31) - start).days + 1) // 7


def link_duration(source, duration):
    """Hindari pilihan periode yang melewati akhir paket bulanan."""
    def refresh(*_):
        fixed = source.currentData() == "fixed"
        maximum = fixed_weeks()
        valid = []
        for index in range(duration.count()):
            weeks = duration.itemData(index)
            enabled = not fixed or (weeks is not None and weeks <= maximum)
            duration.model().item(index).setEnabled(enabled)
            if enabled:
                valid.append(index)
        if valid and duration.currentIndex() not in valid:
            duration.setCurrentIndex(max((i for i in valid if duration.itemData(i) <= 4), default=valid[0]))
        duration.setToolTip("Seluruh periode mulai besok harus berada pada 2026." if fixed else "")
    source.currentIndexChanged.connect(refresh)
    refresh()


def source_selector(parent):
    box = QComboBox()
    box.addItem("Prediksi mingguan tersimpan", "weekly")
    if getattr(parent, "is_admin", False):
        box.addItem("CatBoost · latih dari transaksi aktif", "live")
        box.addItem("CatBoost 2026 · prorata mulai besok", "fixed")
        from app.core import daily
        daily_only = daily.selected() is not None
        if daily_only:
            idx = box.findData("fixed")
            box.setItemText(idx, "Paket eksternal · nonaktif pada sumber harian")
            box.model().item(idx).setEnabled(False)
        elif not fixed_weeks():
            idx = box.findData("fixed")
            box.setItemText(idx, "CatBoost 2026 · di luar periode")
            box.model().item(idx).setEnabled(False)
        source = ((getattr(parent, "_current", None) or {}).get("assumptions") or {}).get("forecast_source")
        if source == "live" or (source == "fixed" and not daily_only and fixed_weeks()):
            box.setCurrentIndex(box.findData(source))
    box.setToolTip("Aktif memakai sedikitnya 24 pekan hingga kemarin. Paket 2026 perlu kode yang sama. Periksa satuan dan pesanan berjalan.")
    return box


class ProcurementSimulationDialog(QDialog):
    """Simulasi asumsi pengadaan tanpa menyimpan pengaturan maupun draf."""

    def __init__(self, api, period_weeks: int | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self.period_weeks = period_weeks
        self.source = source_selector(parent)
        self._runner = AsyncRunner(self)
        self._serial = 0
        self._data: dict | None = None
        self._active: dict | None = None
        self._ready = False
        self._filling = False
        self._started = False

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(300)
        self._debounce.timeout.connect(self._run)

        self.setWindowTitle("Simulasi Pengadaan")
        self.setModal(True)
        self.resize(900, 720)
        self.setMinimumWidth(720)
        self.setStyleSheet(
            f"QDialog {{ background: {theme.tokens['surface']}; }}"
            f"QLabel#DialogTitle {{ font-size: 17px; font-weight: 800; color: {theme.tokens['text']}; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(9)

        head = QHBoxLayout()
        head.setSpacing(11)
        head.addWidget(IconBox("flask-conical", "primary", "primary_soft", 38, 18))
        head_text = QVBoxLayout()
        head_text.setSpacing(2)
        title = QLabel("Simulasi Pengadaan")
        title.setObjectName("DialogTitle")
        head_text.addWidget(title)
        subtitle = QLabel(
            "Ubah asumsi sementara untuk melihat dampak jumlah beli dan biaya tanpa mengubah pengaturan atau draf."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        head_text.addWidget(subtitle)
        head.addLayout(head_text, 1)
        layout.addLayout(head)
        choice = QHBoxLayout()
        choice.addWidget(self.source, 1)
        self.duration = QComboBox()
        for weeks in sorted({1, 2, 4, 8, 12, period_weeks or 4}):
            self.duration.addItem(f"{weeks} pekan", weeks)
        if not period_weeks:
            self.duration.insertItem(0, "Durasi bawaan", None)
        self.duration.setCurrentIndex(self.duration.findData(period_weeks) if period_weeks else 0)
        choice.addWidget(self.duration)
        link_duration(self.source, self.duration)
        self.period_weeks = self.duration.currentData()
        layout.addLayout(choice)
        self.source.currentIndexChanged.connect(self._source_changed)
        self.duration.currentIndexChanged.connect(self._source_changed)
        layout.addWidget(Divider(self))

        self.lead = QSpinBox()
        self.lead.setRange(0, 365)
        self.lead.setSuffix(" hari")
        self.lead.setValue(7)
        self.safety = QSpinBox()
        self.safety.setRange(0, 365)
        self.safety.setSuffix(" hari")
        self.safety.setValue(14)
        self.rounding = QSpinBox()
        self.rounding.setRange(1, 1000)
        self.rounding.setSuffix(" unit")
        self.rounding.setValue(1)
        for spin in (self.lead, self.safety, self.rounding):
            spin.setMinimumHeight(36)
            spin.valueChanged.connect(self._assumption_changed)
        inputs = QHBoxLayout()
        inputs.setSpacing(10)
        inputs.addWidget(Field("Waktu tunggu (lead time)", self.lead), 1)
        inputs.addWidget(Field("Stok pengaman", self.safety), 1)
        inputs.addWidget(Field("Pembulatan pembelian", self.rounding), 1)
        layout.addLayout(inputs)

        active_row = QHBoxLayout()
        active_row.setContentsMargins(0, 0, 0, 0)
        active_row.setSpacing(8)
        self.active_label = ElidedLabel("Memuat asumsi aktif...")
        self.active_label.setObjectName("MutedSmall")
        active_row.addWidget(self.active_label, 1)
        self.reset_button = ThemedButton("Kembalikan ke asumsi aktif", "ghost", "rotate-ccw", compact=True)
        self.reset_button.clicked.connect(self._reset)
        self.reset_button.setEnabled(False)
        active_row.addWidget(self.reset_button)
        layout.addLayout(active_row)

        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        self.tile_units = StatTile("Total usulan", "boxes", "primary")
        self.tile_cost = StatTile("Estimasi biaya", "wallet", "warning")
        self.tile_changed = StatTile("Item berubah", "sliders-horizontal", "info")
        for tile in (self.tile_units, self.tile_cost, self.tile_changed):
            tile.setMinimumHeight(106)
            tiles.addWidget(tile, 1)
        layout.addLayout(tiles)

        self.summary_banner = InlineBanner("Menyiapkan simulasi...", "info")
        layout.addWidget(self.summary_banner)

        table_head = QHBoxLayout()
        table_head.setContentsMargins(0, 0, 0, 0)
        table_head.setSpacing(8)
        self.table_title = QLabel("Dampak per item")
        self.table_title.setStyleSheet("font-size: 13px; font-weight: 800;")
        table_head.addWidget(self.table_title)
        table_head.addStretch(1)
        self.filter_changed = QCheckBox("Hanya item yang berubah")
        self.filter_changed.toggled.connect(self._render_items)
        table_head.addWidget(self.filter_changed)
        layout.addLayout(table_head)

        self.table = Table([
            "Nama Obat",
            "Stok",
            "Aman",
            "Usulan Aktif",
            "Usulan Simulasi",
            "Selisih",
            "Biaya Simulasi",
            "Δ Biaya",
        ])
        self.table.setMinimumHeight(170)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 54), (2, 60), (3, 90), (4, 108), (5, 74), (6, 114), (7, 122)):
            self.table.setColumnWidth(column, width)
        header_item = self.table.horizontalHeaderItem(0)
        if header_item:
            header_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for column in range(1, self.table.columnCount()):
            item = self.table.horizontalHeaderItem(column)
            if item:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.table.verticalHeader().setDefaultSectionSize(46)
        layout.addWidget(self.table, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        note = QLabel("Mode simulasi: tidak ada perubahan yang disimpan ke pengaturan, draf, atau riwayat.")
        note.setObjectName("MutedSmall")
        note.setWordWrap(True)
        footer.addWidget(note, 1)
        close_button = ThemedButton("Tutup", "outline")
        close_button.clicked.connect(self.accept)
        footer.addWidget(close_button)
        layout.addLayout(footer)

    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        fit_dialog_to_screen(self)
        if not self._started:
            self._started = True
            self._run()

    def _fill(self, values: dict) -> None:
        self._filling = True
        try:
            self.lead.setValue(int(values.get("lead_time_days", 7)))
            self.safety.setValue(int(values.get("safety_stock_days", 14)))
            self.rounding.setValue(int(values.get("rounding_unit", 1)))
        finally:
            self._filling = False

    def _assumption_changed(self, _value: int) -> None:
        if self._filling:
            return
        self._update_reset_state()
        if self._started and self._ready:
            self._debounce.start()

    def _update_reset_state(self) -> None:
        active = self._active or {}
        pairs = (
            (self.lead, "lead_time_days"),
            (self.safety, "safety_stock_days"),
            (self.rounding, "rounding_unit"),
        )
        differs = bool(active) and any(int(spin.value()) != int(active[key]) for spin, key in pairs)
        self.reset_button.setEnabled(differs)

    def _reset(self) -> None:
        if not self._active:
            return
        self._fill(self._active)
        self._update_reset_state()
        if self._started and self._ready:
            self._run()

    def _source_changed(self, _index):
        self._serial += 1
        self._clear_results()
        self.period_weeks = self.duration.currentData()
        self._debounce.start()

    def _clear_results(self):
        self._data = None
        self.table.setRowCount(0)
        self.table_title.setText("Dampak per item")
        self.active_label.clear()
        for tile in (self.tile_units, self.tile_cost, self.tile_changed):
            tile.set_value("—", "")
            tile.setToolTip("")

    def _payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"period_weeks": self.period_weeks}
        if self.source.currentData() != "weekly":
            payload["forecast_source"] = self.source.currentData()
        if self._ready:
            payload.update({
                "lead_time_days": int(self.lead.value()),
                "safety_stock_days": int(self.safety.value()),
                "rounding_unit": int(self.rounding.value()),
            })
        return payload

    def _run(self) -> None:
        if self._debounce.isActive():
            self._debounce.stop()
        self._serial += 1
        serial = self._serial
        payload = self._payload()
        self.summary_banner.set_message("Menghitung simulasi...", "info")
        self._runner.submit(
            lambda: self.api.post("/procurement/simulate", payload, timeout=120),
            lambda data: self._apply(data, serial),
            lambda message, status: self._failed(message, status, serial),
        )

    def _apply(self, data: dict, serial: int) -> None:
        if serial != self._serial:
            return
        self._data = data
        if not self._ready:
            self._active = dict(data.get("active") or {})
            self._fill(data.get("scenario") or self._active)
            self._ready = True
        self._render()

    def _failed(self, message: str, _status: int, serial: int) -> None:
        if serial != self._serial:
            return
        self._clear_results()
        self.summary_banner.set_message(message or "Simulasi gagal dihitung.", "danger")

    def _render(self) -> None:
        data = self._data
        if not data:
            return
        active = data.get("active", {}) or {}
        period = int(data.get("period_weeks", self.period_weeks or 4))
        start, end = data.get("forecast_start"), data.get("forecast_end")
        window = f" · prakiraan {format_date(start)} – {format_date(end)}" if start and end else ""
        active_text = (
            f"Asumsi aktif: waktu tunggu {active.get('lead_time_days', 7)} hari · "
            f"stok pengaman {active.get('safety_stock_days', 14)} hari · "
            f"pembulatan {active.get('rounding_unit', 1)} unit · periode {period} pekan"
        )
        if self.source.currentData() != "weekly" and data.get("forecast_label"):
            active_text = data["forecast_label"] + " · " + active_text
        self.active_label.setText(active_text)
        self.active_label.setToolTip(f"{active_text}{window}.")
        self.table_title.setText(f"Dampak per item{window}")
        self._update_reset_state()
        base = data.get("baseline", {}) or {}
        sim = data.get("simulated", {}) or {}
        delta = data.get("delta", {}) or {}
        base_units = float(base.get("total_units", 0) or 0)
        delta_units = int(delta.get("total_units", 0) or 0)
        unit_pct = (delta_units / base_units * 100) if base_units else None
        self.tile_units.set_value(
            f"{number(sim.get('total_units', 0))} unit",
            f"Aktif {number(base.get('total_units', 0))} unit · {signed_percent(unit_pct)}",
        )
        self.tile_units.setToolTip(f"Selisih {signed_number(delta_units)} unit ({signed_percent(unit_pct)}).")
        missing = int(data.get("missing_costs", 0))
        self.tile_cost.set_value(
            budget_total(sim.get("total_estimated_cost", 0), missing, sim.get("total_items", 0)),
            f"{missing} item tanpa harga beli" if missing else
            f"Aktif {rupiah(base.get('total_estimated_cost', 0))} · {signed_percent(delta.get('cost_percent'))}",
        )
        self.tile_cost.setToolTip(
            f"Selisih {signed_rupiah(delta.get('total_estimated_cost', 0))} "
            f"({signed_percent(delta.get('cost_percent'))})."
        )
        changed = int(delta.get("changed_items", 0) or 0)
        total = int(sim.get("total_items", 0) or 0)
        if changed:
            detail = (
                f"{int(delta.get('increased_items', 0) or 0)} naik · "
                f"{int(delta.get('decreased_items', 0) or 0)} turun"
            )
            self.filter_changed.setText(f"Hanya item berubah ({changed})")
        else:
            detail = "tidak ada perubahan jumlah"
            self.filter_changed.setText("Hanya item yang berubah")
        self.tile_changed.set_value(f"{changed} dari {total} item", detail)
        warning = coverage_warning(data)
        message = simulation_message(data)
        if missing and missing >= total:
            message = "Lengkapi harga beli di Manajemen Stok untuk menghitung biaya."
        self.summary_banner.set_message((warning + " " + message).strip(), "warning" if warning else "info")
        self.filter_changed.setEnabled(changed > 0)
        if changed == 0 and self.filter_changed.isChecked():
            self.filter_changed.blockSignals(True)
            self.filter_changed.setChecked(False)
            self.filter_changed.blockSignals(False)
        self._render_items()

    def _render_items(self, *_args) -> None:
        data = self._data
        if not data:
            return
        items = list(data.get("items", []) or [])
        changed_total = sum(1 for item in items if item.get("changed"))
        if self.filter_changed.isChecked():
            items = [item for item in items if item.get("changed")]
        items.sort(key=lambda item: (
            0 if item.get("changed") else 1,
            -abs(float(item.get("delta_cost", 0) or 0)),
            str(item.get("name", "")).lower(),
        ))
        self.table.clearSpans()
        self.table.setRowCount(0)
        self.table.setRowCount(len(items))
        if not items:
            self.table.setRowCount(1)
            self.table.setSpan(0, 0, 1, self.table.columnCount())
            message = (
                "Tidak ada item yang berubah jumlahnya pada asumsi ini."
                if changed_total == 0 or self.filter_changed.isChecked()
                else "Tidak ada item."
            )
            self.table.add_item(0, 0, message, Qt.AlignmentFlag.AlignCenter, color=theme.tokens["muted"])
            return
        for row, item in enumerate(items):
            base = item.get("baseline", {}) or {}
            sim = item.get("simulated", {}) or {}
            tooltip = (
                f"Aman aktif {number(base.get('safety_stock'))} → simulasi {number(sim.get('safety_stock'))}; "
                f"kebutuhan waktu tunggu {number(base.get('lead_time_need'))} → {number(sim.get('lead_time_need'))}; "
                f"urgensi {urgency_label(base.get('urgency'))} → {urgency_label(sim.get('urgency'))}."
            )
            name_widget = QWidget()
            name_widget.setToolTip(tooltip)
            name_layout = QVBoxLayout(name_widget)
            name_layout.setContentsMargins(4, 3, 4, 3)
            name_layout.setSpacing(0)
            name = ElidedLabel(item.get("name", "-"))
            name.setObjectName("TablePrimary")
            name.setToolTip(tooltip)
            name_layout.addWidget(name)
            meta = ElidedLabel(f"{item.get('code', '')} · {item.get('unit', '')}")
            meta.setObjectName("TableMeta")
            meta.setToolTip(tooltip)
            name_layout.addWidget(meta)
            self.table.setCellWidget(row, 0, name_widget)
            self.table.add_item(row, 1, number(item.get("current_stock")), Qt.AlignmentFlag.AlignRight)
            safety_changed = base.get("safety_stock") != sim.get("safety_stock")
            safety_cell = self.table.add_item(
                row, 2, number(sim.get("safety_stock")), Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["primary"] if safety_changed else None,
            )
            safety_cell.setToolTip(
                f"Aman aktif {number(base.get('safety_stock'))} → simulasi {number(sim.get('safety_stock'))} {item.get('unit', '')}."
            )
            base_cell = self.table.add_item(
                row, 3, number(base.get("recommended_qty")), Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["muted"],
            )
            base_cell.setToolTip("Usulan dengan pengaturan aktif.")
            sim_cell = self.table.add_item(
                row, 4, number(sim.get("recommended_qty")), Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["primary"], bold=True,
            )
            sim_cell.setToolTip(
                f"Usulan simulasi; kebutuhan waktu tunggu {number(sim.get('lead_time_need'))} {item.get('unit', '')}."
            )
            delta_qty = int(item.get("delta_qty", 0) or 0)
            self.table.add_item(
                row, 5, signed_number(delta_qty), Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["primary"] if delta_qty else theme.tokens["muted"], bold=bool(delta_qty),
            )
            priced = item.get("unit_price", 0) > 0
            self.table.add_item(row, 6, rupiah(sim.get("subtotal", 0)) if priced else "—", Qt.AlignmentFlag.AlignRight, bold=True)
            delta_cost = float(item.get("delta_cost", 0) or 0)
            cost_changed = abs(delta_cost) >= 0.005
            self.table.add_item(
                row, 7, signed_rupiah(delta_cost) if priced else "—", Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["primary"] if cost_changed else theme.tokens["muted"], bold=cost_changed,
            )
        self.table.scrollToTop()


class ProcurementReceiveDialog(QDialog):
    """Catat penerimaan barang (lengkap atau sebagian per item)."""

    def __init__(self, api, data: dict, parent: QWidget | None = None, on_saved=None) -> None:
        super().__init__(parent)
        self.api = api
        self.data = data or {}
        self.on_saved = on_saved
        self._runner = AsyncRunner(self)
        self._items: list[dict] = list(self.data.get("items", []) or [])
        self._spins: dict[int, QSpinBox] = {}
        self._saving = False

        self.setWindowTitle("Terima Barang Pengadaan")
        self.setModal(True)
        self.resize(820, 660)
        self.setMinimumWidth(720)
        self.setStyleSheet(
            f"QDialog {{ background: {theme.tokens['surface']}; }}"
            f"QLabel#DialogTitle {{ font-size: 17px; font-weight: 800; color: {theme.tokens['text']}; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(11)
        head.addWidget(IconBox("package", "primary", "primary_soft", 38, 18))
        head_text = QVBoxLayout()
        head_text.setSpacing(2)
        title = QLabel("Terima Barang Pengadaan")
        title.setObjectName("DialogTitle")
        head_text.addWidget(title)
        remaining_total = sum(int(item.get("remaining_qty", 0) or 0) for item in self._items)
        subtitle = QLabel(
            f"{self.data.get('code', '-')} · {len(self._items)} item · sisa {number(remaining_total)} unit. "
            "Isi jumlah yang benar-benar datang; stok obat diperbarui otomatis setelah disimpan."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        head_text.addWidget(subtitle)
        head.addLayout(head_text, 1)
        layout.addLayout(head)
        layout.addWidget(Divider(self))

        self.summary_banner = InlineBanner("", "info")
        layout.addWidget(self.summary_banner)

        table_head = QHBoxLayout()
        table_head.setContentsMargins(0, 0, 0, 0)
        table_head.setSpacing(8)
        table_title = QLabel("Rincian penerimaan per item")
        table_title.setStyleSheet("font-size: 13px; font-weight: 800;")
        table_head.addWidget(table_title)
        table_head.addStretch(1)
        self.fill_button = ThemedButton("Terima Semua", "ghost", "check", compact=True)
        self.clear_button = ThemedButton("Kosongkan", "ghost", "x", compact=True)
        table_head.addWidget(self.fill_button)
        table_head.addWidget(self.clear_button)
        layout.addLayout(table_head)

        self.table = Table(["Nama Obat", "Final", "Diterima", "Sisa", "Terima Sekarang"])
        self.table.setMinimumHeight(200)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 64), (2, 80), (3, 60), (4, 150)):
            self.table.setColumnWidth(column, width)
        header_item = self.table.horizontalHeaderItem(0)
        if header_item:
            header_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for column in range(1, 5):
            item = self.table.horizontalHeaderItem(column)
            if item:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.table.verticalHeader().setDefaultSectionSize(50)
        self._build_rows()
        layout.addWidget(self.table, 1)

        self.note_input = QLineEdit()
        self.note_input.setMaxLength(300)
        self.note_input.setPlaceholderText("Nomor surat jalan / catatan (opsional)")
        self.note_input.setMinimumHeight(36)
        layout.addWidget(Field(
            "Catatan penerimaan",
            self.note_input,
            hint="Contoh: Surat jalan SJ-001. Catatan ikut tersimpan pada riwayat penerimaan dan mutasi stok.",
        ))

        self.error = QLabel("")
        self.error.setObjectName("ErrorText")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        hint = QLabel("Stok fisik dan stok sistem bertambah otomatis; mutasi tercatat atas nama Anda.")
        hint.setObjectName("MutedSmall")
        hint.setWordWrap(True)
        footer.addWidget(hint, 1)
        self.cancel_button = ThemedButton("Batal", "outline")
        self.cancel_button.clicked.connect(self.reject)
        footer.addWidget(self.cancel_button)
        self.save_button = ThemedButton("Simpan Penerimaan", "primary", "check")
        self.save_button.clicked.connect(self._submit)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)

        for spin in self._spins.values():
            spin.valueChanged.connect(self._update_summary)
        self.fill_button.clicked.connect(lambda _checked=False: self._fill_all(True))
        self.clear_button.clicked.connect(lambda _checked=False: self._fill_all(False))
        self._update_summary()

    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        fit_dialog_to_screen(self)

    def _build_rows(self) -> None:
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._items))
        for row, item in enumerate(self._items):
            unit = str(item.get("unit", "") or "")
            final_qty = int(item.get("final_qty", 0) or 0)
            received = int(item.get("received_qty", 0) or 0)
            remaining = int(item.get("remaining_qty", max(0, final_qty - received)) or 0)
            remaining = max(0, remaining)
            name_widget = QWidget()
            name_layout = QVBoxLayout(name_widget)
            name_layout.setContentsMargins(4, 3, 4, 3)
            name_layout.setSpacing(0)
            name = ElidedLabel(str(item.get("name", "-")))
            name.setObjectName("TablePrimary")
            name_layout.addWidget(name)
            meta = ElidedLabel(f"{item.get('code', '')} · {unit}")
            meta.setObjectName("TableMeta")
            name_layout.addWidget(meta)
            self.table.setCellWidget(row, 0, name_widget)
            self.table.add_item(row, 1, number(final_qty), Qt.AlignmentFlag.AlignRight)
            self.table.add_item(
                row, 2, number(received), Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["primary"] if received else theme.tokens["muted"],
                bold=received > 0,
            )
            self.table.add_item(
                row, 3, number(remaining), Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["success"] if remaining == 0 else theme.tokens["text"],
                bold=remaining > 0,
            )
            spin = QSpinBox()
            spin.setRange(0, remaining)
            spin.setValue(remaining)
            spin.setSuffix(f" {unit}" if unit else "")
            spin.setMinimumHeight(34)
            spin.setAlignment(Qt.AlignmentFlag.AlignRight)
            spin.setEnabled(remaining > 0)
            spin.setToolTip(
                f"Maksimal sisa penerimaan {number(remaining)} {unit}.".strip()
                if remaining > 0 else "Item ini sudah diterima lengkap."
            )
            holder = QWidget()
            holder_layout = QHBoxLayout(holder)
            holder_layout.setContentsMargins(4, 4, 4, 4)
            holder_layout.addWidget(spin)
            self.table.setCellWidget(row, 4, holder)
            item_id = item.get("id")
            if item_id is not None:
                self._spins[int(item_id)] = spin

    def _quantities(self) -> list[tuple[int, int]]:
        lines: list[tuple[int, int]] = []
        for item in self._items:
            item_id = item.get("id")
            if item_id is None:
                continue
            spin = self._spins.get(int(item_id))
            if spin is not None and spin.value() > 0:
                lines.append((int(item_id), int(spin.value())))
        return lines

    def _fill_all(self, full: bool) -> None:
        if self._saving:
            return
        for item in self._items:
            item_id = item.get("id")
            spin = self._spins.get(int(item_id)) if item_id is not None else None
            if spin is None or spin.maximum() <= 0:
                continue
            spin.setValue(spin.maximum() if full else 0)
        self._update_summary()

    def _update_summary(self, *_args) -> None:
        lines = self._quantities()
        selected = sum(quantity for _item_id, quantity in lines)
        remaining_total = sum(int(item.get("remaining_qty", 0) or 0) for item in self._items)
        remaining_after = max(0, remaining_total - selected)
        total_units = int(self.data.get("total_units", 0) or 0)
        received_before = int(self.data.get("total_received_qty", 0) or 0)
        if selected <= 0:
            self.summary_banner.set_message(
                f"Belum ada jumlah yang diisi. Isi minimal 1 unit pada salah satu item. "
                f"Sisa penerimaan {number(remaining_total)} unit.",
                "warning",
            )
        elif remaining_after == 0:
            self.summary_banner.set_message(
                f"Semua sisa penerimaan akan dicatat: {number(selected)} unit dari {len(lines)} item. "
                f"Setelah disimpan, total diterima {number(received_before + selected)} dari "
                f"{number(total_units)} unit dan status menjadi Diterima lengkap.",
                "success",
            )
        else:
            self.summary_banner.set_message(
                f"Diterima sekarang: {number(selected)} unit dari {len(lines)} item. "
                f"Sisa setelah disimpan: {number(remaining_after)} unit; status menjadi Diterima sebagian.",
                "info",
            )
        if hasattr(self, "save_button"):
            self.save_button.setEnabled(selected > 0 and not self._saving)
            self.fill_button.setEnabled(
                not self._saving and any(spin.maximum() > 0 for spin in self._spins.values())
            )
            self.clear_button.setEnabled(not self._saving and selected > 0)

    def _set_busy(self, busy: bool) -> None:
        self._saving = busy
        self.save_button.setText("Menyimpan penerimaan..." if busy else "Simpan Penerimaan")
        self.cancel_button.setEnabled(not busy)
        self.note_input.setEnabled(not busy)
        for spin in self._spins.values():
            spin.setEnabled(not busy and spin.maximum() > 0)
        if busy:
            self.fill_button.setEnabled(False)
            self.clear_button.setEnabled(False)
        self._update_summary()

    def _submit(self) -> None:
        if self._saving:
            return
        lines = self._quantities()
        if not lines:
            self.error.setText("Isi minimal 1 unit untuk salah satu item.")
            self.error.show()
            return
        payload = {
            "items": [{"item_id": item_id, "quantity": quantity} for item_id, quantity in lines],
            "note": self.note_input.text().strip() or None,
        }
        recommendation_id = self.data.get("id")
        self.error.hide()
        self._set_busy(True)

        def task() -> Any:
            return self.api.post(f"/procurement/{recommendation_id}/receive", payload, timeout=90)

        def ok(result: Any) -> None:
            self._set_busy(False)
            if self.on_saved:
                self.on_saved(result)
            self.accept()

        def bad(message: str, status: int) -> None:
            self._set_busy(False)
            text = message or "Penerimaan barang gagal disimpan."
            if status == 400:
                text += " Tutup jendela ini lalu muat ulang rekomendasi untuk melihat data terbaru."
            self.error.setText(text)
            self.error.show()

        self._runner.submit(task, ok, bad)


class GenerateDialog(FormDialog):
    def __init__(self, api, parent=None, on_saved=None) -> None:
        self.api = api
        self.on_saved = on_saved
        super().__init__(
            "Buat Rekomendasi Pengadaan",
            "Sistem menghitung usulan pembelian dari prakiraan permintaan, stok fisik, stok pengaman, dan waktu tunggu (lead time).",
            "clipboard-list",
            parent,
            width=500,
            save_text="Hitung Rekomendasi",
        )
        self.source = source_selector(parent)
        self.field("Sumber prakiraan", self.source, required=True)
        self.period = QComboBox()
        for value in (1, 2, 4, 8, 12):
            self.period.addItem(f"{value} pekan", value)
        self.period.setCurrentIndex(2)
        link_duration(self.source, self.period)
        self.notes = QTextEdit()
        self.notes.setPlaceholderText("Catatan pengadaan (opsional)")
        self.notes.setFixedHeight(80)
        self.field("Periode pengadaan", self.period, required=True)
        self.field("Catatan", self.notes)
        self.note(
            "Periksa satuan, stok, dan pesanan berjalan. Paket 2026 hanya memakai kode yang sama persis. Model aktif dilatih ulang saat dihitung.",
            "info",
        )
        self.bind_save(self._generate)

    def _generate(self) -> bool:
        payload = {
            "forecast_source": self.source.currentData(),
            "period_weeks": int(self.period.currentData() or 4),
            "notes": self.notes.toPlainText().strip() or None,
        }
        self.set_busy(True)

        def task() -> Any:
            return self.api.post("/procurement/generate", payload, timeout=180)

        def ok(result: Any) -> None:
            if self.on_saved:
                self.on_saved(result)

        self._submit_async(task, ok)
        return False


class ItemDetailDialog(QDialog):
    def __init__(self, item: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Detail Item Pengadaan")
        self.setModal(True)
        self.setMinimumWidth(520)
        self.setStyleSheet(f"QDialog {{ background: {theme.tokens['surface']}; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(IconBox("clipboard-list", "primary", "primary_soft", 38, 18))
        text = QVBoxLayout()
        text.setSpacing(2)
        title = QLabel(item.get("name", "Obat"))
        title.setStyleSheet("font-size: 17px; font-weight: 800;")
        text.addWidget(title)
        subtitle = QLabel(f"{item.get('code', '')} · {item.get('category', '')} · {item.get('unit', '')}")
        subtitle.setObjectName("Muted")
        text.addWidget(subtitle)
        head.addLayout(text, 1)
        head.addWidget(Badge(urgency_label(item.get("urgency")), URGENCY_TONES.get(item.get("urgency", ""), "neutral")))
        layout.addLayout(head)
        layout.addWidget(Divider(self))
        grid = QHBoxLayout()
        grid.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(7)
        for label, value in (
            ("Stok fisik", f"{number(item.get('current_stock'))} {item.get('unit', '')}"),
            ("Minimum stok", number(item.get("min_stock"))),
            ("Prakiraan kebutuhan", f"{number(item.get('predicted_demand'), 2)} {item.get('unit', '')}"),
            ("Stok pengaman", number(item.get("safety_stock"))),
        ):
            left.addLayout(self._row(label, value))
        right = QVBoxLayout()
        right.setSpacing(7)
        received = int(item.get("received_qty", 0) or 0)
        remaining = int(item.get("remaining_qty", max(0, int(item.get("final_qty", 0) or 0) - received)) or 0)
        for label, value in (
            ("Saran sistem", f"{number(item.get('recommended_qty'))} {item.get('unit', '')}"),
            ("Jumlah final", f"{number(item.get('final_qty'))} {item.get('unit', '')}"),
            ("Sudah diterima", f"{number(received)} {item.get('unit', '')}"),
            ("Sisa penerimaan", f"{number(remaining)} {item.get('unit', '')}"),
            ("Harga beli satuan", rupiah(item["unit_price"]) if item.get("unit_price") else "Belum diisi"),
            ("Subtotal", rupiah(item.get("subtotal")) if item.get("unit_price") else "—"),
        ):
            right.addLayout(self._row(label, value, bold=label in {"Jumlah final", "Subtotal", "Sisa penerimaan"}))
        grid.addLayout(left, 1)
        grid.addLayout(right, 1)
        layout.addLayout(grid)
        reason_title = QLabel("Perhitungan transparan")
        reason_title.setStyleSheet("font-size: 13px; font-weight: 800;")
        layout.addWidget(reason_title)
        reason = QLabel(item.get("reason", "—"))
        reason.setObjectName("Muted")
        reason.setWordWrap(True)
        layout.addWidget(reason)
        if item.get("adjustment_reason"):
            adjust_title = QLabel("Alasan penyesuaian Admin")
            adjust_title.setStyleSheet("font-size: 13px; font-weight: 800;")
            layout.addWidget(adjust_title)
            adjustment = QLabel(item.get("adjustment_reason", ""))
            adjustment.setWordWrap(True)
            adjustment.setStyleSheet(
                f"background: {theme.tokens['warning_bg']}; color: {theme.tokens['warning_text']};"
                "border-radius: 9px; padding: 9px 11px; font-size: 12px;"
            )
            layout.addWidget(adjustment)
        footer = QHBoxLayout()
        footer.addStretch(1)
        close = ThemedButton("Tutup", "outline")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        layout.addLayout(footer)

    @staticmethod
    def _row(label: str, value: str, bold: bool = False) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        key = QLabel(label)
        key.setObjectName("Muted")
        row.addWidget(key)
        row.addStretch(1)
        val = QLabel(str(value))
        val.setStyleSheet("font-size: 12px; font-weight: 800;" if bold else "font-size: 12px; font-weight: 600;")
        row.addWidget(val)
        return row


class ProcurementPage(PageBase):
    def __init__(self, api, runner, user: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self.runner = runner
        self.user = user
        self.is_admin = str(user.get("role", "")).lower() == "admin"
        self._serial = 0
        self._current: dict | None = None
        self._history: list[dict] = []
        self._selected_id: int | None = None

        self.notice = PageNotice()
        self.body.addWidget(self.notice)

        header = Card(padding=16, spacing=10)
        head_row = QHBoxLayout()
        head_row.setContentsMargins(0, 0, 0, 0)
        head_row.addWidget(
            SectionHeader(
                "Rekomendasi Pengadaan",
                "Usulan dari prakiraan dan stok saat draf dibuat.",
                "clipboard-list",
            ),
            1,
        )
        self.simulate_button = ThemedButton("Simulasi Asumsi", "outline", "flask-conical")
        self.simulate_button.setToolTip(
            "Ubah sementara waktu tunggu, stok pengaman, dan pembulatan untuk melihat dampak tanpa menyimpan pengaturan."
        )
        self.simulate_button.clicked.connect(self._simulate)
        head_row.addWidget(self.simulate_button)
        self.generate_button = ThemedButton("Buat Rekomendasi", "primary", "plus")
        self.generate_button.clicked.connect(self._generate)
        head_row.addWidget(self.generate_button)
        header.body.addLayout(head_row)
        self.assumption_banner = InlineBanner("", "info")
        header.body.addWidget(self.assumption_banner)
        self.body.addWidget(header)

        self.tile_status = StatTile("Status rekomendasi", "badge-check", "primary")
        self.tile_period = StatTile("Periode pengadaan", "calendar-days", "info")
        self.tile_items = StatTile("Jumlah item", "boxes", "accent")
        self.tile_cost = StatTile("Estimasi biaya", "wallet", "warning")
        self.stats_row = ResponsiveCardRow(
            [self.tile_status, self.tile_period, self.tile_items, self.tile_cost],
            spacing=12,
            min_width=232,
        )
        self.body.addWidget(self.stats_row)

        self.detail_card = Card(padding=16, spacing=9)
        detail_head = QVBoxLayout()
        detail_head.setContentsMargins(0, 0, 0, 0)
        detail_head.setSpacing(8)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_block = QVBoxLayout()
        title_block.setSpacing(1)
        self.detail_title = QLabel("Rekomendasi Terbaru")
        self.detail_title.setObjectName("SectionTitle")
        title_block.addWidget(self.detail_title)
        self.detail_subtitle = QLabel("Memuat rekomendasi...")
        self.detail_subtitle.setObjectName("SectionSubtitle")
        title_block.addWidget(self.detail_subtitle)
        title_row.addLayout(title_block, 1)
        self.status_badge = Badge("—", "neutral")
        title_row.addWidget(self.status_badge, 0, Qt.AlignmentFlag.AlignTop)
        detail_head.addLayout(title_row)

        # Tombol aksi dipisah ke baris sendiri agar header tidak memaksa
        # halaman melebar pada ukuran jendela minimum.
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.addStretch(1)
        self.export_pdf = ThemedButton("PDF", "ghost", "file-text", compact=True)
        self.export_pdf.clicked.connect(lambda: self._export("pdf"))
        action_row.addWidget(self.export_pdf)
        self.export_excel = ThemedButton("Excel", "ghost", "file-spreadsheet", compact=True)
        self.export_excel.clicked.connect(lambda: self._export("xlsx"))
        action_row.addWidget(self.export_excel)
        self.export_csv = ThemedButton("CSV", "ghost", "download", compact=True)
        self.export_csv.clicked.connect(lambda: self._export("csv"))
        action_row.addWidget(self.export_csv)
        action_row.addSpacing(6)
        self.cancel_button = ThemedButton("Batalkan", "outline", "x")
        self.cancel_button.clicked.connect(self._cancel)
        self.cancel_button.setVisible(self.is_admin)
        action_row.addWidget(self.cancel_button)
        self.approve_button = ThemedButton("Setujui", "primary", "check")
        self.approve_button.clicked.connect(self._approve)
        self.approve_button.setVisible(self.is_admin)
        action_row.addWidget(self.approve_button)
        self.receive_button = ThemedButton("Terima Barang", "primary", "package")
        self.receive_button.setToolTip(
            "Catat barang datang (lengkap atau sebagian per item). Stok obat bertambah otomatis dan mutasi tercatat."
        )
        self.receive_button.clicked.connect(self._receive)
        self.receive_button.setVisible(self.is_admin)
        action_row.addWidget(self.receive_button)
        detail_head.addLayout(action_row)
        detail_card_head = detail_head
        self.detail_card.body.addLayout(detail_card_head)
        self.receipt_banner = InlineBanner("", "info")
        self.receipt_banner.hide()
        self.detail_card.body.addWidget(self.receipt_banner)
        self.table = Table(
            [
                "Nama Obat",
                "Stok",
                "Prediksi",
                "Aman",
                "Usulan",
                "Final",
                "Diterima",
                "Sisa",
                "Subtotal",
                "Urgensi",
                "Aksi",
            ]
        )
        self.table.setMinimumHeight(430)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in (
            (1, 62), (2, 64), (3, 56), (4, 56), (5, 62),
            (6, 66), (7, 58), (8, 108), (9, 68), (10, 64),
        ):
            self.table.setColumnWidth(column, width)
        item = self.table.horizontalHeaderItem(0)
        if item:
            item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.itemDoubleClicked.connect(lambda _item: self._detail_selected())
        self.detail_card.body.addWidget(self.table)
        self.detail_footer = QLabel("")
        self.detail_footer.setObjectName("MutedSmall")
        self.detail_footer.setWordWrap(True)
        self.detail_card.body.addWidget(self.detail_footer)
        self.body.addWidget(self.detail_card)

        self.empty_card = Card(padding=16, spacing=10)
        self.empty_holder = QVBoxLayout()
        self.empty_holder.setSpacing(8)
        self.empty_card.body.addLayout(self.empty_holder)
        self.body.addWidget(self.empty_card)

        self.history_card = Card(padding=16, spacing=8)
        history_head = QHBoxLayout()
        history_head.setContentsMargins(0, 0, 0, 0)
        history_head.addWidget(
            SectionHeader(
                "Riwayat Rekomendasi",
                "Buka rekomendasi sebelumnya untuk melihat rincian atau mengekspor dokumen.",
                "history",
            ),
            1,
        )
        self.refresh_button = ThemedButton("Muat Ulang", "ghost", "refresh-cw", compact=True)
        self.refresh_button.clicked.connect(self.load)
        history_head.addWidget(self.refresh_button)
        self.history_card.body.addLayout(history_head)
        self.history_table = Table(["Kode", "Dibuat", "Periode", "Status", "Item", "Estimasi Biaya", "Aksi"])
        self.history_table.setMinimumHeight(220)
        history_header = self.history_table.horizontalHeader()
        history_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        history_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        for column, width in ((2, 100), (3, 108), (4, 64), (5, 140), (6, 92)):
            self.history_table.setColumnWidth(column, width)
        for column in (0, 1):
            item = self.history_table.horizontalHeaderItem(column)
            if item:
                item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.history_table.verticalHeader().setDefaultSectionSize(40)
        self.history_card.body.addWidget(self.history_table)
        self.body.addWidget(self.history_card)
        self.body.addStretch(1)

        self.approve_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self.receive_button.setEnabled(False)

    # ------------------------------------------------------------------
    def on_show(self) -> None:
        self.load()

    def load(self) -> None:
        self._serial += 1
        serial = self._serial
        self.notice.show_message("Memuat rekomendasi pengadaan...", "info")
        if self._selected_id:
            self.runner.submit(
                lambda: self.api.get(f"/procurement/{self._selected_id}", timeout=45),
                lambda data: self._apply_selected(data, serial),
                lambda message, status: self._failed(message, status, serial),
            )
            return
        self.runner.submit(
            lambda: (
                self.api.get("/procurement/latest", timeout=45),
                self.api.get("/procurement", timeout=45),
            ),
            lambda payload: self._apply(payload[0], payload[1], serial),
            lambda message, status: self._failed(message, status, serial),
        )

    def _apply_selected(self, data: dict, serial: int) -> None:
        if serial != self._serial:
            return
        self.notice.clear()
        self._current = data
        self._selected_id = data.get("id")
        self._show_detail(data)
        self._refresh_history()

    def _refresh_history(self) -> None:
        self._serial += 1
        serial = self._serial
        self.runner.submit(
            lambda: self.api.get("/procurement", timeout=45),
            lambda history: self._history_ready(history, serial),
            lambda _message, _status: None,
        )

    def _history_ready(self, history: list, serial: int) -> None:
        if serial != self._serial:
            return
        self._history = history or []
        self._render_history()

    def _failed(self, message: str, _status: int, serial: int) -> None:
        if serial == self._serial:
            self.notice.show_message(message, "danger")

    def _apply(self, latest: dict, history: list, serial: int) -> None:
        if serial != self._serial:
            return
        self.notice.clear()
        self._history = history or []
        self._render_history()
        if not latest.get("available"):
            self._current = None
            self._selected_id = None
            self._show_empty(latest.get("message", "Belum ada rekomendasi pengadaan."))
            self._reset_stats()
            return
        self._current = latest
        self._selected_id = latest.get("id")
        self._show_detail(latest)

    def _reset_stats(self) -> None:
        self.detail_card.hide()
        self.stats_row_visible(False)
        for tile in (self.tile_status, self.tile_period, self.tile_items, self.tile_cost):
            tile.set_value("—", "")
        self.assumption_banner.set_message(
            "Pilih Buat Rekomendasi untuk menentukan sumber prakiraan dan durasi.",
            "info",
        )

    def stats_row_visible(self, visible: bool) -> None:
        self.stats_row.setVisible(visible)
        if visible:
            self.stats_row.refresh()

    def _show_empty(self, message: str) -> None:
        self.empty_card.show()
        clear_layout(self.empty_holder)
        action = ThemedButton("Buat Rekomendasi", "primary", "plus")
        action.clicked.connect(self._generate)
        self.empty_holder.addWidget(
            EmptyState(
                "Belum ada rekomendasi",
                message
                + " Pastikan hasil prediksi sudah tersedia, lalu buat rekomendasi baru.",
                "clipboard-list",
                action,
            )
        )

    def _show_detail(self, data: dict) -> None:
        self.empty_card.hide()
        self.detail_card.show()
        self.stats_row_visible(True)
        status = data.get("status", "draft")
        self.detail_title.setText(f"Rekomendasi {data.get('code', '-')}")
        self.detail_subtitle.setText(
            f"Dibuat {format_datetime(data.get('created_at'))} · diperbarui {format_datetime(data.get('updated_at'))}"
        )
        label = procurement_status_label(status)
        self.status_badge.setText(label)
        self.status_badge.set_tone(procurement_status_tone(status))
        self.approve_button.setEnabled(self.is_admin and status == "draft")
        self.cancel_button.setEnabled(self.is_admin and status == "draft")
        self.receive_button.setEnabled(self.is_admin and bool(data.get("can_receive")))
        receipt_text = receipt_summary(data)
        if receipt_text:
            self.receipt_banner.set_message(receipt_text, receipt_summary_tone(data))
            self.receipt_banner.show()
        else:
            self.receipt_banner.hide()
        assumptions = data.get("assumptions", {}) or {}
        lead = assumptions.get("lead_time_days", 7)
        safety = assumptions.get("safety_stock_days", 14)
        rounding = assumptions.get("rounding_unit", 1)
        forecast_start = data.get("forecast_start")
        forecast_end = data.get("forecast_end")
        warning = draft_warning(data)
        if warning:
            self.notice.show_message(
                f"{warning} Periksa data di Manajemen Stok sebelum membuat draf baru.", "warning"
            )
        else:
            self.notice.clear()
        window = (
            f" Data prakiraan: {format_date(forecast_start)} – {format_date(forecast_end)}."
            if forecast_start and forecast_end
            else ""
        )
        self.assumption_banner.set_message(
            f"{assumptions.get('forecast_label', 'Prediksi mingguan')} · "
            "Formula: prakiraan permintaan + stok pengaman + kebutuhan selama waktu tunggu (lead time) − stok fisik. "
            f"Asumsi aktif: waktu tunggu {lead} hari, stok pengaman {safety} hari, pembulatan {rounding} unit. "
            f"Angka adalah usulan yang dapat disesuaikan Admin.{window}",
            "info",
        )
        self.tile_status.set_value(label, f"Kode {data.get('code', '-')}")
        period_hint = (
            f"{format_date(forecast_start)} – {format_date(forecast_end)}"
            if forecast_start and forecast_end
            else f"Dibuat {format_date(data.get('created_at'))}"
        )
        self.tile_period.set_value(f"{data.get('period_weeks', 4)} pekan", period_hint)
        self.tile_items.set_value(
            f"{number(data.get('total_items', 0))} item",
            f"{number(data.get('total_units', 0))} unit total",
        )
        missing = assumptions.get("missing_costs", 0)
        cost_text = budget_total(data.get("total_estimated_cost", 0), missing, data.get("total_items", 0))
        self.tile_cost.set_value(
            cost_text,
            f"{missing} item tanpa harga beli" if missing else "perkiraan biaya pembelian",
        )
        items = data.get("items", [])
        self.table.setRowCount(0)
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            name_widget = QWidget()
            name_layout = QVBoxLayout(name_widget)
            name_layout.setContentsMargins(4, 3, 4, 3)
            name_layout.setSpacing(0)
            name = ElidedLabel(item.get("name", "-"))
            name.setObjectName("TablePrimary")
            name_layout.addWidget(name)
            meta = ElidedLabel(f"{item.get('code', '')} · {item.get('unit', '')}")
            meta.setObjectName("TableMeta")
            name_layout.addWidget(meta)
            self.table.setCellWidget(row, 0, name_widget)
            self.table.add_item(row, 1, number(item.get("current_stock")), Qt.AlignmentFlag.AlignRight)
            self.table.add_item(
                row, 2, number(item.get("predicted_demand")),
                Qt.AlignmentFlag.AlignRight, color=theme.tokens["info_text"],
            )
            self.table.add_item(row, 3, number(item.get("safety_stock")), Qt.AlignmentFlag.AlignRight)
            self.table.add_item(
                row, 4, number(item.get("recommended_qty")),
                Qt.AlignmentFlag.AlignRight, color=theme.tokens["muted"],
            )
            received = int(item.get("received_qty", 0) or 0)
            remaining = int(
                item.get("remaining_qty", max(0, int(item.get("final_qty", 0) or 0) - received)) or 0
            )
            self.table.add_item(
                row, 5, number(item.get("final_qty")),
                Qt.AlignmentFlag.AlignRight, color=theme.tokens["primary"], bold=True,
            )
            received_cell = self.table.add_item(
                row, 6, number(received), Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["primary"] if received else theme.tokens["muted"], bold=received > 0,
            )
            received_cell.setToolTip(
                f"Diterima kumulatif {number(received)} dari {number(item.get('final_qty'))} {item.get('unit', '')}."
            )
            remaining_cell = self.table.add_item(
                row, 7, number(remaining), Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["muted"] if remaining == 0 else theme.tokens["text"], bold=remaining > 0,
            )
            remaining_cell.setToolTip(f"Sisa yang belum diterima {number(remaining)} {item.get('unit', '')}.")
            self.table.add_item(
                row, 8, rupiah(item.get("subtotal")) if item.get("unit_price") else "—",
                Qt.AlignmentFlag.AlignRight, bold=True,
            )
            badge = Badge(urgency_label(item.get("urgency")), URGENCY_TONES.get(item.get("urgency", ""), "neutral"))
            holder = QWidget()
            holder_layout = QHBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 0)
            holder_layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignCenter)
            self.table.setCellWidget(row, 9, holder)
            actions = QWidget()
            actions_layout = QHBoxLayout(actions)
            actions_layout.setContentsMargins(0, 0, 0, 0)
            actions_layout.setSpacing(2)
            detail = IconButton("info", "Detail perhitungan", "info_text", 30, 16, "ghost")
            detail.clicked.connect(lambda _checked=False, value=item: self._open_detail(value))
            actions_layout.addWidget(detail)
            if self.is_admin and status == "draft":
                edit = IconButton("pencil-line", "Ubah jumlah final", "primary", 30, 16, "ghost")
                edit.clicked.connect(lambda _checked=False, value=item: self._edit_item(value))
                actions_layout.addWidget(edit)
            self.table.setCellWidget(row, 10, actions)
        self.table.scrollToTop()
        notes = data.get("notes")
        footer = (
            f"{len(items)} item · total {number(data.get('total_units', 0))} unit · "
            f"estimasi {cost_text}."
        )
        if data.get("receipt_count"):
            footer += (
                f" Penerimaan: {number(data.get('total_received_qty', 0))} dari "
                f"{number(data.get('total_units', 0))} unit dalam {data.get('receipt_count')} transaksi."
            )
        if notes:
            footer += f" Catatan: {notes}"
        self.detail_footer.setText(footer)

    def _render_history(self) -> None:
        self.history_table.setRowCount(0)
        self.history_table.setRowCount(len(self._history))
        for row, item in enumerate(self._history):
            status = item.get("status", "draft")
            self.history_table.add_item(row, 0, item.get("code", "-"), bold=True)
            self.history_table.add_item(row, 1, format_datetime(item.get("created_at")))
            self.history_table.add_item(row, 2, f"{item.get('period_weeks', '-')} pekan")
            label = procurement_status_label(status)
            badge = Badge(label, procurement_status_tone(status))
            holder = QWidget()
            holder_layout = QHBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 0)
            holder_layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignCenter)
            self.history_table.setCellWidget(row, 3, holder)
            self.history_table.add_item(row, 4, number(item.get("total_items", 0)), Qt.AlignmentFlag.AlignRight)
            missing = (item.get("assumptions") or {}).get("missing_costs", 0)
            value = budget_total(item.get("total_estimated_cost", 0), missing, item.get("total_items", 0))
            self.history_table.add_item(row, 5, value + (" *" if missing else ""), Qt.AlignmentFlag.AlignRight)
            actions = QWidget()
            actions_layout = QHBoxLayout(actions)
            actions_layout.setContentsMargins(0, 0, 0, 0)
            actions_layout.setSpacing(2)
            open_button = IconButton("folder-open", "Buka rekomendasi", "primary", 28, 14, "ghost")
            open_button.clicked.connect(lambda _checked=False, value=item: self._open_recommendation(value))
            actions_layout.addWidget(open_button)
            export_button = IconButton("download", "Ekspor PDF", "muted", 28, 14, "ghost")
            export_button.clicked.connect(
                lambda _checked=False, value=item: self._export_for(value.get("id"), "pdf", value.get("code", "pengadaan"))
            )
            actions_layout.addWidget(export_button)
            self.history_table.setCellWidget(row, 6, actions)
        if not self._history:
            self.history_table.setRowCount(1)
            self.history_table.setSpan(0, 0, 1, 7)
            self.history_table.add_item(
                0, 0, "Belum ada riwayat rekomendasi pengadaan.",
                Qt.AlignmentFlag.AlignCenter, color=theme.tokens["muted"],
            )

    # ------------------------------------------------------------------
    def _simulate(self) -> None:
        period = self._current.get("period_weeks") if self._current else None
        dialog = ProcurementSimulationDialog(self.api, period, self)
        dialog.exec()

    def _generate(self) -> None:
        dialog = GenerateDialog(self.api, self, on_saved=self._generated)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            pass

    def _generated(self, result: dict) -> None:
        self.toast(f"Rekomendasi {result.get('code', 'baru')} berhasil dibuat.", "success")
        self._current = result
        self._selected_id = result.get("id")
        self._show_detail(result)
        self._refresh_history()

    def _edit_item(self, item: dict) -> None:
        if not self._current:
            return
        dialog = ProcurementEditDialog(
            self.api,
            self._current.get("id"),
            item,
            self,
            on_saved=self._item_changed,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.toast("Jumlah pembelian diperbarui.", "success")

    def _item_changed(self) -> None:
        if self._current:
            self._reload_current(self._current.get("id"))

    def _open_detail(self, item: dict) -> None:
        ItemDetailDialog(item, self).exec()

    def _detail_selected(self) -> None:
        if not self._current:
            return
        row = self.table.currentRow()
        items = self._current.get("items", [])
        if 0 <= row < len(items):
            self._open_detail(items[row])

    def _open_recommendation(self, item: dict) -> None:
        self._selected_id = item.get("id")
        self._reload_current(item.get("id"))

    def _reload_current(self, recommendation_id: int | None) -> None:
        if not recommendation_id:
            return
        self._serial += 1
        serial = self._serial
        self.notice.show_message("Memuat rincian rekomendasi...", "info")
        self.runner.submit(
            lambda: self.api.get(f"/procurement/{recommendation_id}", timeout=45),
            lambda data: self._apply_selected(data, serial),
            lambda message, status: self._failed(message, status, serial),
        )

    def _receive(self) -> None:
        if not self._current or not self.is_admin:
            return
        if not self._current.get("can_receive"):
            self.toast("Tidak ada sisa barang yang dapat diterima.", "info")
            return
        dialog = ProcurementReceiveDialog(
            self.api, self._current, self, on_saved=self._received
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.toast("Penerimaan barang dicatat.", "success")

    def _received(self, result: dict) -> None:
        if not result:
            return
        self._current = result
        self._selected_id = result.get("id")
        self._show_detail(result)
        self._refresh_history()

    def _approve(self) -> None:
        if not self._current or not self.is_admin:
            return
        warning = draft_warning(self._current)
        if not ConfirmDialog.ask(
            self,
            "Tetap setujui draf ini?" if warning else "Setujui rekomendasi?",
            (warning + " " if warning else "") + f"Rekomendasi {self._current.get('code', '')} akan ditandai disetujui dan siap diterima barangnya. "
            "Jumlah final tidak dapat diubah setelah disetujui. Gunakan tombol Terima Barang untuk mencatat barang datang.",
            "Tetap setujui" if warning else "Ya, setujui",
            danger=bool(warning),
        ):
            return
        self._action(f"/procurement/{self._current['id']}/approve", "Rekomendasi disetujui.")

    def _cancel(self) -> None:
        if not self._current or not self.is_admin:
            return
        if not ConfirmDialog.ask(
            self,
            "Batalkan rekomendasi?",
            f"Rekomendasi {self._current.get('code', '')} akan ditandai dibatalkan dan tidak dapat diaktifkan kembali.",
            "Ya, batalkan",
        ):
            return
        self._action(f"/procurement/{self._current['id']}/cancel", "Rekomendasi dibatalkan.")

    def _action(self, path: str, message: str) -> None:
        recommendation_id = self._current.get("id") if self._current else None
        self.runner.submit(
            lambda: self.api.post(path, timeout=45),
            lambda _result: (self.toast(message, "success"), self._reload_current(recommendation_id)),
            lambda error, status: self.toast(error, "error"),
        )

    def _export(self, fmt: str) -> None:
        if not self._current:
            self.toast("Belum ada rekomendasi untuk diekspor.", "error")
            return
        self._export_for(self._current.get("id"), fmt, self._current.get("code", "pengadaan"))

    def _export_for(self, recommendation_id: int | None, fmt: str, code: str) -> None:
        if not recommendation_id:
            return
        filters = {
            "pdf": ("PDF (*.pdf)", "pdf"),
            "xlsx": ("Excel (*.xlsx)", "xlsx"),
            "csv": ("CSV (*.csv)", "csv"),
        }[fmt]
        download_export(
            self,
            self.api,
            f"/procurement/{recommendation_id}/export",
            f"Pengadaan_{code}.{filters[1]}",
            params={"fmt": fmt},
            file_filter=filters[0],
        )
