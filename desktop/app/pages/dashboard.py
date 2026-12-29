"""Halaman Ringkasan Apotek."""
from __future__ import annotations

from typing import Any
from datetime import datetime

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QProgressBar,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.components.charts import MiniBars, Sparkline, TrendChart
from app.components.layout import PageBase
from app.components.widgets import (
    Card,
    ElidedLabel,
    IconBox,
    InlineBanner,
    KpiCard,
    ResponsiveCardRow,
    SectionHeader,
    SegmentedControl,
    SoftCard,
    Table,
    ThemedButton,
    refresh_style,
)
from app.core.async_worker import AsyncRunner
from app.core.config import PREFS
from app.core.icons import icon
from app.core.theme import theme
from app.core.utils import compact_rupiah, format_date, format_datetime, number, percent, relative_time, past_period
from app.pages.common import PageNotice, activity_icon, clear_layout, link_button


class ActivityDialog(QDialog):
    def __init__(self, api, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self._runner = AsyncRunner(self)
        self.setWindowTitle("Semua Aktivitas")
        self.setModal(True)
        self.resize(640, 600)
        self.setStyleSheet(f"QDialog {{ background: {theme.tokens['surface']}; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        head = QHBoxLayout()
        title = QLabel("Riwayat Aktivitas")
        title.setStyleSheet("font-size: 17px; font-weight: 800;")
        head.addWidget(title)
        head.addStretch(1)
        layout.addLayout(head)
        self.banner = InlineBanner("Memuat aktivitas...", "info")
        layout.addWidget(self.banner)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(2)
        holder = QWidget()
        holder.setLayout(self.rows)
        from PySide6.QtWidgets import QScrollArea

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(holder)
        layout.addWidget(scroll, 1)
        close = ThemedButton("Tutup", "outline")
        close.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(close)
        layout.addLayout(footer)
        self._load()

    def _load(self) -> None:
        def task() -> dict:
            return self.api.get("/activities", params={"page_size": 60}, timeout=30)

        def ok(payload: dict) -> None:
            items = payload.get("items", [])
            self.banner.set_message(f"{payload.get('total', len(items))} aktivitas tercatat", "info")
            clear_layout(self.rows)
            for item in items:
                icon_name, color_role, bg_role = activity_icon(item.get("type"))
                row = QFrame()
                row.setStyleSheet(f"QFrame {{ border-bottom: 1px solid {theme.tokens['border']}; }}")
                item_layout = QHBoxLayout(row)
                item_layout.setContentsMargins(2, 8, 2, 8)
                item_layout.setSpacing(10)
                item_layout.addWidget(IconBox(icon_name, color_role, bg_role, 30, 14))
                text = QVBoxLayout()
                text.setSpacing(1)
                desc = QLabel(item.get("description", ""))
                desc.setWordWrap(True)
                desc.setStyleSheet("font-size: 12px;")
                text.addWidget(desc)
                meta = QLabel(f"{item.get('user', 'Sistem')} · {relative_time(item.get('created_at'))}")
                meta.setObjectName("MutedSmall")
                text.addWidget(meta)
                item_layout.addLayout(text, 1)
                self.rows.addWidget(row)
            self.rows.addStretch(1)

        def bad(message: str, _status: int) -> None:
            self.banner.set_message(message, "danger")

        self._runner.submit(task, ok, bad)


class PeriodDialog(QDialog):
    def __init__(self, current: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Periode Analisis")
        self.setModal(True)
        self.setMinimumWidth(400)
        self.setStyleSheet(f"QDialog {{ background: {theme.tokens['surface']}; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        title = QLabel("Periode Analisis")
        title.setStyleSheet("font-size: 16px; font-weight: 800;")
        layout.addWidget(title)
        note = QLabel("Pilih panjang periode ringkasan. Grafik menggunakan pekan permintaan terakhir yang tersedia.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.segment = SegmentedControl([(4, "4 Minggu"), (12, "12 Minggu"), (52, "52 Minggu")], current)
        layout.addWidget(self.segment)
        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel = ThemedButton("Batal", "outline")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        apply = ThemedButton("Terapkan", "primary", "filter")
        apply.clicked.connect(self.accept)
        footer.addWidget(apply)
        layout.addLayout(footer)

    def weeks(self) -> int:
        return int(self.segment.value() or 4)


class DashboardPage(PageBase):
    monthly_requested = Signal(str)
    navigate = Signal(str)
    period_changed = Signal(dict)
    sync_uploaded = Signal(str, int)

    def __init__(self, api, runner, user: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.api = api
        self.runner = runner
        self.user = user
        self.weeks = 4
        self._serial = 0
        self._data: dict[str, Any] = {}
        self._period: dict[str, Any] = {}

        self.notice = PageNotice()
        self.body.addWidget(self.notice)

        self.next_route = "sales"
        self.next_action = link_button("Buka penjualan  →", lambda: self.open_auto() if self._data.get('upload') else self.navigate.emit(self.next_route))
        self.freshness = InlineBanner("", "warning", self.next_action)
        self.freshness.hide()
        self.body.addWidget(self.freshness)

        quick = QHBoxLayout()
        quick.setSpacing(7)
        self.can_upload = user.get("role")=="admin"
        if self.can_upload:
            self.sync_time = QLabel()
            self.sync_time.setObjectName("MutedSmall")
            self.sync_time.hide()
            self.body.addWidget(self.sync_time)
            self.sync_progress = QProgressBar()
            self.sync_progress.setRange(0, 0)
            self.sync_progress.setFixedHeight(5)
            self.sync_progress.setAccessibleName("Sinkronisasi unggahan sedang berlangsung")
            self.sync_progress.hide()
            self.body.addWidget(self.sync_progress)
            self.sync_banner = InlineBanner("", "info")
            self.sync_banner.hide()
            self.body.addWidget(self.sync_banner)
            action = link_button("Buka proyeksi  →", lambda: self.monthly_requested.emit(""))
            self.monthly_summary = InlineBanner("", "info", action)
            self.body.addWidget(self.monthly_summary)
            self.monthly_stamp = None
            self.refresh_monthly()
            self.source_row = QWidget()
            source_layout = QHBoxLayout(self.source_row)
            source_layout.setContentsMargins(0,0,0,0)
            source_layout.addWidget(QLabel("Sumber ringkasan"))
            self.source = QComboBox()
            self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.source.setMinimumContentsLength(16)
            self.source.activated.connect(lambda _:self._switch(self.source.currentData()))
            source_layout.addWidget(self.source,1)
            self.source_row.hide()
            self.body.addWidget(self.source_row)
            self.setAcceptDrops(True)
            self.auto_button = ThemedButton("Analisis AI","primary","chart-column",compact=True)
            self.auto_button.clicked.connect(lambda:self.open_auto())
            self.auto_button.setToolTip("Seret folder, ZIP, DBF, indeks NTX, CSV atau Excel untuk memprediksi permintaan")
            quick.addWidget(self.auto_button)
            self.upload_button = ThemedButton("Impor data","outline","upload",compact=True)
            self.upload_button.clicked.connect(lambda:self.open_upload())
            self.upload_button.setToolTip("Unggah Excel atau CSV. Baris valid otomatis masuk ke database.")
            quick.addWidget(self.upload_button)
            self.sync_button = ThemedButton("Sinkronkan data", "outline", "database-backup", compact=True)
            self.sync_button.clicked.connect(lambda: self.sync_uploaded.emit("latest", 0))
            self.sync_button.setToolTip("Sinkronkan folder Data Penjualan Perhari terbaru tanpa mencampur arsip DBF")
            quick.addWidget(self.sync_button)
            self.dbf_button = ThemedButton("Detail DBF","outline","file-spreadsheet",compact=True)
            self.dbf_button.clicked.connect(lambda:self.open_dbf())
            quick.addWidget(self.dbf_button)
        for text, icon_name, route, shortcut in [
            ("Penjualan", "plus", "sales", 3), ("Stok", "pill", "stock", 5),
            ("Prediksi", "chart-column", "prediction", 2)
        ]:
            button = ThemedButton(text, "outline", icon_name, compact=True)
            button.clicked.connect(lambda checked=False, target=route: self.navigate.emit(target))
            button.setToolTip(f"Buka {text.lower()}  ·  Ctrl+{shortcut}")
            quick.addWidget(button)
        quick.addStretch(1)
        reload_button = ThemedButton("Muat ulang", "ghost", "refresh-cw", compact=True)
        reload_button.clicked.connect(self.load)
        reload_button.setToolTip("Perbarui ringkasan  ·  F5")
        quick.addWidget(reload_button)
        self.body.addLayout(quick)
        self.kpi_revenue = KpiCard("Nilai Permintaan", "wallet", "accent")
        self.kpi_demand = KpiCard("Total Permintaan", "pill", "info")
        self.kpi_priority = KpiCard("Obat Prioritas", "triangle-alert", "warning")
        self.kpi_mape = KpiCard("Akurasi Indikatif", "target", "purple")
        self.kpi_mape.setToolTip(
            "Akurasi indikatif = 100% dikurangi WAPE (total selisih absolut "
            "prakiraan terhadap permintaan aktual). Angka indikatif, bukan jaminan."
        )
        self.kpi_row = ResponsiveCardRow(
            [self.kpi_revenue, self.kpi_demand, self.kpi_priority, self.kpi_mape],
            spacing=14,
            min_width=207,
        )
        self.body.addWidget(self.kpi_row)

        middle = QHBoxLayout()
        middle.setSpacing(14)
        self.chart_card = Card(padding=17, spacing=8)
        chart_action = QWidget()
        chart_action_layout = QHBoxLayout(chart_action)
        chart_action_layout.setContentsMargins(0, 0, 0, 0)
        chart_action_layout.setSpacing(8)
        self.range_segment = SegmentedControl(
            [(4, "4 Mgg"), (12, "12 Mgg"), (52, "1 Thn")], 4
        )
        self.range_segment.changed.connect(self._change_weeks)
        chart_action_layout.addWidget(self.range_segment)
        self.trend_header = SectionHeader("Tren mingguan", "Aktual dan prediksi uji", "chart-column", chart_action)
        self.chart_card.body.addWidget(self.trend_header)
        self.chart = TrendChart(height=245)
        self.chart.setMinimumWidth(380)
        self.chart_card.body.addWidget(self.chart, 1)
        middle.addWidget(self.chart_card, 3)

        self.prediction_card = Card(padding=17, spacing=9)
        self.forecast_header = SectionHeader("Prakiraan permintaan", "Periode model", "calendar-days")
        self.prediction_card.body.addWidget(self.forecast_header)
        self.prediction_rows_layout = QVBoxLayout()
        self.prediction_rows_layout.setSpacing(0)
        self.prediction_rows: list[tuple[QLabel, QLabel]] = []
        self.unit_label = "unit"
        for index in range(4):
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(2, 9, 2, 9)
            row_layout.setSpacing(8)
            label = QLabel(f"Minggu {index + 1}")
            label.setObjectName("Muted")
            row_layout.addWidget(label, 1)
            value = QLabel("—")
            value.setStyleSheet("font-size: 17px; font-weight: 800;")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row_layout.addWidget(value)
            self.prediction_rows_layout.addWidget(row)
            if index < 3:
                divider = QFrame()
                divider.setFixedHeight(1)
                divider.setStyleSheet(f"background: {theme.tokens['border']};")
                self.prediction_rows_layout.addWidget(divider)
            self.prediction_rows.append((label, value))
        self.prediction_card.body.addLayout(self.prediction_rows_layout)
        self._insight_message = "Menunggu data prediksi..."
        self._insight_level = "success"
        self.insight = QFrame()
        self.insight.setObjectName("SoftCard")
        self.insight_layout = QHBoxLayout(self.insight)
        self.insight_layout.setContentsMargins(12, 10, 12, 10)
        self.insight_layout.setSpacing(9)
        self.insight_icon = IconBox("sparkles", "success", "success_bg", 31, 15)
        self.insight_layout.addWidget(self.insight_icon, 0, Qt.AlignmentFlag.AlignTop)
        self.insight_text = QLabel("Menunggu data prediksi...")
        self.insight_text.setWordWrap(True)
        self.insight_text.setStyleSheet("font-size: 12px;")
        self.insight_layout.addWidget(self.insight_text, 1)
        self.prediction_card.body.addWidget(self.insight)
        footer_row = QHBoxLayout()
        self.prediction_total = QLabel("Total —")
        self.prediction_total.setObjectName("MutedSmall")
        footer_row.addWidget(self.prediction_total)
        footer_row.addStretch(1)
        footer_row.addWidget(link_button("Lihat detail  →", lambda: self._detail("prediction")))
        self.prediction_card.body.addLayout(footer_row)
        middle.addWidget(self.prediction_card, 2)
        self.body.addLayout(middle)

        bottom = QHBoxLayout()
        bottom.setSpacing(14)
        self.top_card = Card(padding=17, spacing=8)
        top_action = link_button("Lihat semua  →", lambda: self._detail("sales"))
        self.top_card.body.addWidget(
            SectionHeader(
                "Obat dengan Permintaan Tertinggi",
                "Berdasarkan penjualan aktual pada periode aktif.",
                "chart-column",
                top_action,
            )
        )
        self.top_table = Table(["Nama Obat", "Permintaan", "Prediksi", "Tren"])
        self.top_table.setMinimumHeight(230)
        self.top_table.horizontalHeader().setSectionResizeMode(0, self.top_table.horizontalHeader().ResizeMode.Stretch)
        for column, width in ((1, 96), (2, 76), (3, 88)):
            self.top_table.setColumnWidth(column, width)
        self.top_table.verticalHeader().setDefaultSectionSize(46)
        self.top_card.body.addWidget(self.top_table)
        bottom.addWidget(self.top_card, 3)

        self.stock_card = Card(padding=17, spacing=8)
        self.stock_header = SectionHeader(
                "Status Persediaan",
                "Ringkasan status stok seluruh obat aktif.",
                "boxes",
                link_button("Lihat Detail  →", lambda: self._detail("stock")),
            )
        self.stock_card.body.addWidget(self.stock_header)
        self.stock_bars = MiniBars()
        self.stock_bars.setMinimumHeight(126)
        self.stock_card.body.addWidget(self.stock_bars)
        stock_footer = QHBoxLayout()
        self.stock_total = QLabel("—")
        self.stock_total.setObjectName("MutedSmall")
        stock_footer.addWidget(self.stock_total)
        stock_footer.addStretch(1)
        self.stock_period = QLabel("")
        self.stock_period.setObjectName("MutedSmall")
        stock_footer.addWidget(self.stock_period)
        self.stock_card.body.addLayout(stock_footer)
        bottom.addWidget(self.stock_card, 2)
        self.body.addLayout(bottom)

        self.activity_card = Card(padding=17, spacing=6)
        activity_action = link_button("Lihat semua  →", self._open_activities)
        self.activity_card.body.addWidget(
            SectionHeader(
                "Aktivitas Terbaru",
                "Jejak audit perubahan data dan proses sistem.",
                "activity",
                activity_action,
            )
        )
        self.activities_layout = QVBoxLayout()
        self.activities_layout.setSpacing(0)
        self.activity_card.body.addLayout(self.activities_layout)
        self.body.addWidget(self.activity_card)
        self.body.addStretch(1)
        theme.changed.connect(self._refresh_footer_text)
        theme.changed.connect(self._restyle_insight)

    def _switch(self,source):
        if self.can_upload and source:
            PREFS.dashboard_source=source
            self.load()

    def _detail(self,route):
        upload=self._data.get("upload")
        if not upload:
            self.navigate.emit(route)
        elif upload["kind"]=="dbf":
            self.open_dbf()
        else:
            self.open_auto(mode=0 if route=="prediction" else 1)

    def open_upload(self, path=None):
        if not self.can_upload:return
        from app.components.dialogs import ImportWizardDialog
        dialog=ImportWizardDialog(self.api,None,self,on_done=lambda:self._switch("active"))
        if path:dialog.use_file(path)
        dialog.exec()
        dialog.deleteLater()

    def _entry_uploaded(self, kind, key):
        self._switch(f"{kind}:{key}")
        if kind == "ai":
            from app.core.daily import selected
            if not selected(f"ai:{key}"):
                self.sync_banner.set_message(
                    "Analisis disimpan terpisah. Untuk memperbarui penjualan, pilih folder Data Penjualan Perhari.",
                    "info",
                )
                self.sync_banner.show()
                return
        self.sync_uploaded.emit(kind, int(key))

    def open_dbf(self, folder=None):
        if not self.can_upload:return
        from app.components.dbf_dialog import FolderDialog
        dialog=FolderDialog(self)
        dialog.entry_ready.connect(lambda key:self._entry_uploaded("dbf",key))
        if folder:dialog.load(folder)
        elif self._data.get("upload",{}).get("kind")=="dbf":
            dialog.load(None,self._data["upload"]["id"])
        dialog.exec()
        dialog.deleteLater()

    def refresh_monthly(self):
        if not self.can_upload:
            return
        from app.core import monthly
        try:
            from app.core import daily
            entry = daily.selected()
            if entry:
                try:
                    stamp = (entry, entry.path.stat().st_mtime_ns)
                    if self.monthly_stamp == stamp:
                        return
                    result = daily.load(entry)
                    self.monthly_summary.set_message(
                        f"Data Penjualan Perhari   •   CatBoost 2026   •   {number(entry.items)} kode   •   "
                        f"{number(result['total'])} unit diproyeksikan   •   tanpa data stok dan cuaca", "info")
                    self.monthly_stamp = stamp
                except (OSError, ValueError, KeyError, TypeError):
                    self.monthly_stamp = None
                    self.monthly_summary.set_message(
                        "Data Penjualan Perhari · Buka proyeksi untuk melatih CatBoost hanya dari unggahan ini.", "info")
                return
            stamp = monthly.location().stat().st_mtime_ns
            if self.monthly_stamp == stamp:
                return
            result = monthly.load()
            self.monthly_summary.set_message(
                f"CatBoost · Jan–Des 2026   •   {number(len(result['products']))} produk   •   "
                f"{number(result['total'])} unit diproyeksikan   •   terpisah dari transaksi aktif", "info")
            self.monthly_stamp = stamp
        except FileNotFoundError:
            self.monthly_stamp = None
            self.monthly_summary.set_message("Proyeksi bulanan 2026 · Buka paket model final untuk memulai.", "info")
        except Exception:
            self.monthly_summary.set_message("Sumber belum dapat diperiksa. Muat ulang Ringkasan.", "warning")

    def open_auto(self,paths=(),mode=None):
        if not self.can_upload:return
        if paths and len(paths) == 1:
            from app.core.monthly import is_model
            if is_model(paths[0]):
                self.monthly_requested.emit(str(paths[0]))
                return
        from app.components.auto_dialog import AutoDialog
        dialog=AutoDialog(self)
        dialog.monthly_requested.connect(self.monthly_requested.emit)
        dialog.entry_ready.connect(lambda key:self._entry_uploaded("ai",key))
        dialog.initial_mode=mode
        if paths:dialog.load(paths)
        elif self._data.get("upload",{}).get("kind")=="ai":
            dialog.load([],restore_key=self._data["upload"]["id"])
        dialog.exec()
        dialog.deleteLater()

    def dragEnterEvent(self,event):
        urls=event.mimeData().urls()
        if self.can_upload and urls and all(url.isLocalFile() for url in urls):
            event.acceptProposedAction()

    def dropEvent(self,event):
        from PySide6.QtCore import QTimer
        paths=[url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if not paths or not self.can_upload:return
        event.acceptProposedAction()
        QTimer.singleShot(0,lambda: self.open_auto(paths))

    def on_show(self) -> None:
        self.load()

    def period_clicked(self) -> None:
        dialog = PeriodDialog(self.weeks, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            weeks = dialog.weeks()
            if weeks != self.weeks:
                self.weeks = weeks
                self.range_segment.set_value(weeks)
                self.load()

    def _change_weeks(self, weeks: Any) -> None:
        self.weeks = int(weeks)
        self.load()

    def load(self) -> None:
        self.refresh_monthly()
        self._serial += 1
        serial = self._serial
        length = self.weeks
        source = PREFS.dashboard_source if self.can_upload else "active"
        self.notice.show_message("Memuat ringkasan apotek...", "info")
        def read():
            choices = []
            if self.can_upload:
                from app.core.archive import dashboard,history
                for kind,label in (("ai","Analisis AI"),("dbf","Detail DBF")):
                    for key,saved,title,count in history(kind):
                        choices.append((saved,f"{kind}:{key}",f"{label}  ·  {title}  ·  {number(count)} barang  ·  {format_date(saved[:10])}"))
                choices.sort(reverse=True)
                if choices and source!="active":
                    chosen=next((item for item in choices if item[1]==source),None)
                    if chosen is None and source:
                        # Sumber arsip yang tersimpan sudah tidak ada lagi.
                        data=self.api.get("/dashboard/overview",params={"weeks":length},timeout=45)
                        return data,choices,"active"
                    chosen = chosen or choices[0]
                    kind,key = chosen[1].split(":")
                    data = dashboard(kind,int(key),length)
                    try:
                        acts = self.api.get("/activities",params={"page_size":6},timeout=15)
                        data["activities"] = acts.get("items",[])
                        data["last_upload_sync"] = self.api.get("/imports/last-sync", timeout=10).get("at")
                    except Exception:
                        data.setdefault("activities",[])
                    return data,choices,chosen[1]
            return self.api.get("/dashboard/overview",params={"weeks":length},timeout=45),choices,"active"

        def done(result):
            if serial!=self._serial:return
            data,choices,selected=result
            if self.can_upload:
                self.source.clear()
                self.source.addItem("Data operasional", "active")
                for _,key,title in choices:
                    self.source.addItem(title,key)
                    self.source.setItemData(self.source.count()-1,title,Qt.ItemDataRole.ToolTipRole)
                self.source.setCurrentIndex(self.source.findData(selected))
                self.source_row.setVisible(bool(choices))
            if not source and selected.startswith("ai:"):
                from app.core import daily
                if daily.selected(selected):
                    PREFS.dashboard_source = selected
                    self.refresh_monthly()
            elif selected == "active" and source not in ("", "active"):
                PREFS.dashboard_source = "active"
            self._apply(data,serial)
        self.runner.submit(
            read,done,
            lambda message, status: self._failed(message, status, serial),
        )

    def _failed(self, message: str, _status: int, serial: int) -> None:
        if serial != self._serial:
            return
        self.notice.show_message(message, "danger")

    def show_sync_time(self, value):
        if not self.can_upload:
            return
        if not value:
            self.sync_time.hide()
            return
        stamp = datetime.fromisoformat(value).astimezone()
        self.sync_time.setText(f"Sinkronisasi terakhir  ·  {stamp:%d/%m/%Y %H:%M:%S}")
        self.sync_time.show()

    def _apply(self, data: dict, serial: int) -> None:
        if serial != self._serial:
            return
        self.freshness.hide()
        self._data = data
        if not data.get("upload") or data.get("last_upload_sync"):
            self.show_sync_time(data.get("last_upload_sync"))
            if self.can_upload and not data.get("last_upload_sync") and self.sync_progress.isHidden():
                self.sync_banner.hide()
        upload = data.get("upload")
        sales_visible = not upload or bool(data.get("trend"))
        for section in (self.chart_card,self.prediction_card,self.top_card):
            section.setVisible(sales_visible)
        self.activity_card.setVisible(True)
        from app.core.daily import SOURCE
        daily_only = bool(upload and upload.get("title", "").casefold() == SOURCE.casefold())
        stock_info = data.get("stock", {})
        self.stock_card.setVisible(
            not (daily_only and stock_info.get("missing", 0) == stock_info.get("total", 0))
        )
        self.kpi_revenue.title.setText("Nilai penjualan" if upload else "Nilai Permintaan")
        self.kpi_demand.title.setText("Penjualan bersih" if upload else "Total Permintaan")
        self.kpi_priority.title.setText("Barang terdata" if upload else "Obat Prioritas")
        self.kpi_priority.icon_box.set_icon("boxes" if upload else "triangle-alert")
        self.kpi_mape.title.setText("Prediksi mingguan" if daily_only else
                                    "Barang diprediksi" if upload else "Akurasi Indikatif")
        self.stock_header.subtitle.setText("Opname terakhir per barang." if upload else "Ringkasan status stok seluruh obat aktif.")
        self.next_route = "sales"
        self.next_action.setText("Buka penjualan  →")
        self.notice.clear()
        period = data.get("period", {})
        kpis = data.get("kpis", {})
        start_label = format_date(period.get("start"))
        end_label = format_date(period.get("end"))
        range_hint = f"{start_label} – {end_label}"
        self.kpi_revenue.set_value(
            compact_rupiah(kpis.get("revenue", 0)),
            ("Harga tidak lengkap" if kpis.get("revenue") is None else "Setelah retur") if upload else "vs periode lalu",
            kpis.get("revenue_delta"),
        )
        self.kpi_demand.set_value(
            f"{number(kpis.get('demand', 0))} unit",
            "Periode terpilih" if upload else "vs periode lalu",
            kpis.get("demand_delta"),
        )
        self.kpi_priority.set_value(
            f"{number(kpis.get('priority_count', 0))} obat",
            "Dipantau khusus",
        )
        accuracy = kpis.get("accuracy")
        wape = kpis.get("wape")
        self.kpi_mape.set_value(percent(accuracy, 2), f"WAPE {percent(wape, 2)}")
        group = "obat prioritas" if kpis.get("priority_only", True) else "obat"
        self.kpi_mape.setToolTip(
            f"Akurasi indikatif = 100% dikurangi WAPE {percent(wape, 2)} dari "
            f"{kpis.get('wape_medicine_count', 0)} {group}. Angka indikatif, bukan jaminan."
        )
        trend = data.get("trend", {})
        if upload:
            self.kpi_priority.set_value(number(upload["count"]),"Dalam unggahan")
            self.kpi_mape.set_value(number(upload["forecasts"]),"Prakiraan 4 pekan")
            self.kpi_mape.setToolTip("Jumlah barang dengan riwayat penjualan yang cukup untuk diprediksi.")
            if not sales_visible:
                stock = data["stock"]
                self.kpi_revenue.title.setText("Barang dibeli")
                self.kpi_revenue.set_value(number(upload["purchased"]),"Dengan faktur")
                self.kpi_demand.title.setText("Ada stok")
                self.kpi_demand.set_value(number(stock["positive"]),"Barang dengan stok positif")
                self.kpi_mape.title.setText("Belum diopname")
                self.kpi_mape.set_value(number(stock["missing"]),"Tanpa catatan fisik")
        partial = any(label.endswith("*") for label in trend.get("labels", []))
        self.trend_header.subtitle.setText("* Pekan parsial." if partial else "Penjualan bersih per pekan." if upload else "Aktual dan prediksi uji.")
        self.chart.set_data(
            [format_date(day, with_year=False) + ("*" if label.endswith("*") else "")
             for day, label in zip([max(day, period.get("start") or day) for day in trend.get("weeks", [])],
                                   trend.get("labels", []))] or trend.get("labels", []),
            trend.get("actual", []),
            trend.get("predicted", []),
        )
        summary = data.get("prediction_summary", {})
        weeks = summary.get("weeks", [])
        totals = [item.get("value", 0) for item in weeks]
        first, last = summary.get("start"), summary.get("end")
        expired = past_period(last)
        self.forecast_header.subtitle.setText(
            f"{format_date(first)} – {format_date(last)}" if first and last else "Periode belum tersedia"
        )
        if upload:
            if not sales_visible:
                self.next_action.setText("Analisis AI  →")
                self.freshness.set_message("Unggahan ini belum memuat penjualan. Gunakan Analisis AI untuk menggabungkan arsip kasir.","info")
                self.freshness.show()
            elif expired:
                self.next_action.setText("Lihat unggahan  →")
                self.freshness.set_message(f"Data historis sampai {end_label}. Prakiraan ini merupakan simulasi untuk periode setelah arsip.","warning")
                self.freshness.show()
        elif expired:
            self.next_route = "prediction"
            self.next_action.setText("Buka prediksi  →")
            self.freshness.set_message(
                f"Prakiraan berakhir {format_date(last)}. Perbarui penjualan dan latih ulang model sebelum pengadaan.",
                "warning",
            )
            self.freshness.show()
        elif not summary.get("active_count", 0) and not data.get("stock", {}).get("total", 0):
            self.next_route = "stock"
            self.next_action.setText("Buka stok  →")
            self.freshness.set_message("Mulai dengan menambahkan obat di Manajemen Stok, lalu catat penjualan.", "info")
            self.freshness.show()
        elif "last_sale" in period and not period["last_sale"]:
            self.next_route = "sales"
            self.next_action.setText("Buka penjualan  →")
            self.freshness.set_message("Belum ada transaksi. Impor data penjualan untuk memulai.", "info")
            self.freshness.show()
        elif not weeks:
            self.next_route = "prediction"
            self.next_action.setText("Buka prediksi  →")
            self.freshness.set_message(
                summary.get("insight") or "Belum ada prakiraan untuk data terbaru. Jalankan prediksi terlebih dahulu.",
                "info",
            )
            self.freshness.show()
        for index, (label, value) in enumerate(self.prediction_rows):
            if index < len(weeks):
                day = weeks[index].get("date")
                label.setText(format_date(day, with_year=False) if day else weeks[index].get("label", "—"))
                value.setText(f"{number(totals[index],2 if upload else 0)} {self.unit_label}")
                label.show()
                value.show()
            else:
                label.hide()
                value.hide()
        total = summary.get("total", sum(totals))
        self.prediction_total.setText(
            f"Total {number(total,2 if upload else 0)} unit" if weeks else "Total belum tersedia"
        )
        insight = summary.get("insight", "Belum ada insight prediksi.")
        level = summary.get("insight_level", "info")
        count = summary.get("medicine_count", 0)
        active = summary.get("active_count", count)
        if upload:
            insight=(f"{number(count)} barang memiliki prediksi untuk periode ini." if weeks else
                     "Riwayat penjualan belum cukup untuk prediksi empat pekan.")
            level="info"
        elif weeks and count < active:
            insight, level = f"Prakiraan hanya mencakup {count} dari {active} obat aktif.", "warning"
        self._set_insight(insight, level)

        top = data.get("top_medicines", [])
        self._render_top(top, range_hint)
        self._render_stock(data.get("stock", {}), "Stok tercatat")
        self._render_activities(data.get("activities", []))
        self._refresh_footer_text()
        if not sales_visible:
            period={"label":"Stok unggahan"}
        self._period = period
        self.period_changed.emit(period)

    def _set_insight(self, text: str, level: str) -> None:
        self._insight_message = text
        self._insight_level = level
        self._restyle_insight()

    def _restyle_insight(self) -> None:
        tokens = theme.tokens
        mapping = {
            "success": ("success_bg", "success", "sparkles"),
            "warning": ("warning_bg", "warning_text", "triangle-alert"),
            "danger": ("danger_bg", "danger_text", "circle-alert"),
            "info": ("info_bg", "info_text", "info"),
        }
        bg_key, fg_key, icon_name = mapping.get(self._insight_level, mapping["info"])
        self.insight.setStyleSheet(
            f"QFrame#SoftCard {{ background: {tokens[bg_key]}; border: 1px solid {tokens[bg_key]}; border-radius: 10px; }}"
        )
        self.insight_icon._color_role = fg_key
        self.insight_icon._bg_role = bg_key
        self.insight_icon.set_icon(icon_name)
        self.insight_text.setText(self._insight_message)
        self.insight_text.setStyleSheet(f"font-size: 12px; color: {tokens[fg_key]};")

    def _render_top(self, top: list[dict], hint: str) -> None:
        self.top_table.clearSpans()
        self.top_table.setRowCount(0)
        self.top_table.setRowCount(len(top))
        for row_index, item in enumerate(top):
            name_widget = QWidget()
            name_layout = QVBoxLayout(name_widget)
            name_layout.setContentsMargins(4, 4, 4, 4)
            name_layout.setSpacing(0)
            name = ElidedLabel(item.get("name", "-"))
            name.setObjectName("TablePrimary")
            name_layout.addWidget(name)
            unit = ElidedLabel(f"{item.get('unit', '')}")
            unit.setObjectName("TableMeta")
            name_layout.addWidget(unit)
            self.top_table.setCellWidget(row_index, 0, name_widget)
            self.top_table.add_item(
                row_index, 1, number(item.get("sold", 0)), Qt.AlignmentFlag.AlignRight, color=theme.tokens["text_soft"]
            )
            self.top_table.add_item(
                row_index, 2, number(item.get("predicted", 0)), Qt.AlignmentFlag.AlignRight,
                color=theme.tokens["primary"], bold=True,
            )
            spark = Sparkline(item.get("sparkline", []), height=30)
            holder = QWidget()
            spark_layout = QHBoxLayout(holder)
            spark_layout.setContentsMargins(6, 2, 4, 2)
            spark_layout.addWidget(spark)
            self.top_table.setCellWidget(row_index, 3, holder)
        if not top:
            self.top_table.setRowCount(1)
            self.top_table.setSpan(0, 0, 1, 4)
            self.top_table.add_item(0, 0, "Belum ada data permintaan pada periode ini.", Qt.AlignmentFlag.AlignCenter, color=theme.tokens["muted"])

    def _render_stock(self, stock: dict, hint: str) -> None:
        tokens = theme.tokens
        if self._data.get("upload"):
            total = stock["total"]
            self.stock_bars.set_rows([
                (label,stock[key],100*stock[key]/max(total,1),tokens[color])
                for label,key,color in (("Tersedia","positive","success"),("Habis / minus","empty","danger"),
                                         ("Tanpa data","missing","warning"))])
            self.stock_total.setText(f"{number(total)} barang")
            self.stock_period.setText("S.d. "+format_date(stock["as_of"]) if stock["as_of"] else "Tanggal tidak tersedia")
            self.stock_period.show()
            return
        self.stock_bars.set_rows(
            [
                ("Aman", stock.get("aman", 0), stock.get("percent_aman", 0), tokens["success"]),
                ("Perlu perhatian", stock.get("perlu_perhatian", 0), stock.get("percent_perhatian", 0), tokens["warning"]),
                ("Kritis", stock.get("kritis", 0), stock.get("percent_kritis", 0), tokens["danger"]),
            ]
        )
        self.stock_total.setText(f"{stock.get('total', 0)} obat aktif dipantau")
        self.stock_period.setText(hint)
        self.stock_period.setVisible(bool(hint))

    def _render_activities(self, activities: list[dict]) -> None:
        clear_layout(self.activities_layout)
        if not activities:
            empty = QLabel("Belum ada aktivitas tercatat.")
            empty.setObjectName("Muted")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(70)
            self.activities_layout.addWidget(empty)
            return
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        for index, item in enumerate(activities[:6]):
            row, column = index % 3, index // 3
            icon_name, color_role, bg_role = activity_icon(item.get("type"))
            block = QFrame()
            block.setMinimumHeight(58)
            item_layout = QHBoxLayout(block)
            item_layout.setContentsMargins(2, 8, 2, 8)
            item_layout.setSpacing(10)
            item_layout.addWidget(IconBox(icon_name, color_role, bg_role, 32, 15), 0, Qt.AlignmentFlag.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(1)
            desc = QLabel(item.get("description", ""))
            desc.setWordWrap(True)
            desc.setStyleSheet("font-size: 12px;")
            desc.setMaximumWidth(380)
            text.addWidget(desc)
            meta = QLabel(
                f"{item.get('user', 'Sistem')} · {relative_time(item.get('created_at'))}"
            )
            meta.setObjectName("MutedSmall")
            text.addWidget(meta)
            item_layout.addLayout(text, 1)
            grid.addWidget(block, row, column)
        self.activities_layout.addLayout(grid)

    def _refresh_footer_text(self) -> None:
        # Segarkan warna teks kecil yang diset langsung saat tema berubah.
        for label in (self.prediction_total, self.stock_total, self.stock_period):
            label.setStyleSheet(f"color: {theme.tokens['muted']}; font-size: 12px;")

    def _open_activities(self) -> None:
        dialog = ActivityDialog(self.api, self)
        dialog.exec()
