"""Proyeksi tetap bulanan di profil lokal admin."""
from pathlib import Path
from calendar import monthrange
from math import ceil
from PySide6.QtWidgets import QSpinBox

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QProgressBar, QVBoxLayout, QWidget)
from app.components.charts import TrendChart
from app.components.widgets import Card, ResponsiveCardRow, SectionHeader, StatTile, Table, ThemedButton
from app.core import monthly
from app.core.config import MONTHS_ID, MONTHS_ID_LONG
from app.core.utils import number, rupiah
from app.pages.common import PageNotice


class MonthlyPanel(QWidget):
    installed = Signal()
    size = 50

    def __init__(self, runner, parent=None):
        super().__init__(parent)
        self.runner = runner
        self.data = None
        self.rows = []
        self.page = 0
        self.busy = False
        self.stamp = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        self.choose = ThemedButton("Buka ZIP model", "primary", "upload", compact=True)
        self.choose.clicked.connect(self.select)
        self.recalc = ThemedButton("Hitung ulang", "outline", "refresh-cw", compact=True)
        self.recalc.setEnabled(False)
        self.recalc.clicked.connect(lambda: self.import_file(monthly.location()))
        head = Card(padding=14, spacing=8)
        line = QHBoxLayout()
        line.addWidget(SectionHeader("Proyeksi 2026", "ADI–CV²  ·  K-Means  ·  Residual CatBoost", "brain"), 1)
        line.addWidget(self.recalc)
        line.addWidget(self.choose)
        head.body.addLayout(line)
        root.addWidget(head)
        self.notice = PageNotice()
        root.addWidget(self.notice)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(5)
        self.progress.hide()
        root.addWidget(self.progress)
        self.results = QWidget()
        root.addWidget(self.results)
        self.results.hide()
        body = QVBoxLayout(self.results)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Cari kode atau nama obat")
        self.search.setClearButtonEnabled(True)
        self.period = QComboBox()
        self.period.addItem("Setahun penuh")
        self.period.addItems([name + " 2026" for name in MONTHS_ID_LONG.values()])
        self.group = QComboBox()
        self.group.addItems(["Semua klaster", *monthly.CLUSTERS])
        self.export = ThemedButton("Ekspor CSV", "outline", "download", compact=True)
        self.export.clicked.connect(self.save_csv)
        filters.addWidget(self.search, 1)
        for w in (self.group, self.period, self.export):
            filters.addWidget(w)
        body.addLayout(filters)
        self.count = StatTile("Produk", "boxes", "info")
        self.total = StatTile("Permintaan", "pill", "primary")
        self.capital = StatTile("Estimasi modal", "wallet", "accent")
        body.addWidget(ResponsiveCardRow([self.count, self.total, self.capital], min_width=235, spacing=12))
        results = Card(padding=14, spacing=8)
        self.heading = QLabel()
        self.heading.setStyleSheet("font-size: 16px; font-weight: 700;")
        results.body.addWidget(self.heading)
        self.table = Table(["Kode", "Nama obat", "Klaster", "Pola jual", "Unit", "Modal (Rp)"])
        self.table.setMinimumHeight(315)
        self.table.verticalHeader().setDefaultSectionSize(35)
        self.table.set_headers([], stretch_column=1)
        for col, width in [(0, 77), (2, 141), (3, 121), (4, 89), (5, 137)]:
            self.table.setColumnWidth(col, width)
        results.body.addWidget(self.table)
        footer = QHBoxLayout()
        self.prev = ThemedButton("Sebelumnya", "outline", "chevron-left", compact=True)
        self.next = ThemedButton("Berikutnya", "outline", "chevron-right", compact=True)
        self.prev.clicked.connect(lambda: self.show_page(self.page - 1))
        self.next.clicked.connect(lambda: self.show_page(self.page + 1))
        self.counter = QLabel()
        for item in (self.prev, self.counter, self.next):
            footer.addWidget(item)
        footer.addStretch()
        footer.addWidget(QLabel("Pilih baris untuk melihat tren per obat."))
        results.body.addLayout(footer)
        body.addWidget(results)
        self.detail = Card(padding=14, spacing=7)
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setStyleSheet("font-size:16px; font-weight:700;")
        self.desc = QLabel()
        self.desc.setWordWrap(True)
        self.chart = TrendChart(actual_label="Aktual 2025", predicted_label="Proyeksi 2026", height=215)
        for widget in (self.title, self.desc, self.chart):
            self.detail.body.addWidget(widget)
        self.plan_box = QWidget()
        controls = QHBoxLayout(self.plan_box)
        controls.setContentsMargins(0, 0, 0, 0)
        self.stock, self.lead, self.reserve = QSpinBox(), QSpinBox(), QSpinBox()
        for label, field, maximum, initial in [
            ("Stok fisik", self.stock, 100000000, -1), ("Tunggu (hari)", self.lead, 365, 7),
            ("Cadangan (hari)", self.reserve, 365, 14)]:
            controls.addWidget(QLabel(label))
            field.setRange(min(initial, 0), maximum)
            field.setValue(initial)
            field.valueChanged.connect(self.preview)
            controls.addWidget(field)
        self.stock.setSpecialValueText("Isi stok")
        self.plan_note = QLabel()
        self.plan_note.setWordWrap(True)
        self.detail.body.addWidget(self.plan_box)
        self.detail.body.addWidget(self.plan_note)
        body.addWidget(self.detail)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setObjectName("MutedSmall")
        body.addWidget(self.info)
        self.period.currentIndexChanged.connect(self.refresh)
        self.group.currentIndexChanged.connect(self.refresh)
        self.delay = QTimer(self, interval=150, singleShot=True)
        self.delay.timeout.connect(self.refresh)
        self.search.textChanged.connect(lambda: self.delay.start())
        self.table.currentCellChanged.connect(self.select_row)

    def on_show(self):
        if self.busy:
            return
        try:
            stamp = monthly.location().stat().st_mtime_ns
            if stamp != self.stamp:
                self.apply(monthly.load())
        except FileNotFoundError:
            self.stamp = self.data = None
            self.results.hide()
            self.recalc.setEnabled(False)
            self.notice.show_message("Pilih paket_pengolahan_model.zip untuk menghitung proyeksi. Hasil tersimpan di profil lokal.", "info")
        except Exception:
            self.results.hide()
            self.stamp = self.data = None
            self.recalc.setEnabled(False)
            self.notice.show_message("Hasil tersimpan tidak terbaca. Buka kembali ZIP model asli.", "warning")

    def select(self):
        path, _ = QFileDialog.getOpenFileName(self, "Pilih paket model final", str(Path.home() / "Downloads"), "Model bulanan (*.zip)")
        if path:
            self.import_file(path)

    def import_file(self, path):
        if self.busy:
            return
        self.busy = True
        self.choose.setEnabled(False)
        self.recalc.setEnabled(False)
        self.progress.show()
        self.notice.show_message("Menghitung proyeksi 12 bulan dan mencocokkan hasil dengan paket final…", "info")
        self.runner.submit(lambda: monthly.install(path), self.imported, self.failed, self.finished)

    def failed(self, message, status):
        self.notice.show_message("Impor gagal. " + message[:205], "danger")

    def finished(self):
        self.busy = False
        self.progress.hide()
        self.choose.setEnabled(True)
        self.recalc.setEnabled(bool(self.data))

    def imported(self, data):
        self.apply(data)
        self.installed.emit()
        self.notice.show_message("Seluruh proyeksi cocok dengan paket final dan sudah tersimpan di komputer ini.", "info")

    def apply(self, data):
        self.data = data
        self.stamp = monthly.location().stat().st_mtime_ns
        self.results.show()
        self.notice.clear()
        self.recalc.setEnabled(True)
        m = data["metrics"]
        self.info.setText(
            "Riwayat Agustus 2017–Desember 2025 · Klimatologi Banjarnegara · Harga beli terakhir dari paket. "
            "Proyeksi ini terpisah dari saldo dan pesanan aktif.\n"
            f"Evaluasi 2025 menurut paket · MAE {number(m['MAE'], 2)} · RMSE {number(m['RMSE'], 2)} · "
            f"WMAPE {number(m['WMAPE_PERSEN'], 2)}% · RAE {number(m['RAE_PERSEN'], 2)}% · "
            f"R² {number(m['R2'], 4)} · Silhouette {number(m['SILHOUETTE_KMEANS'], 4)}. "
            "Segmentasi memakai data hingga akhir 2025 sehingga hasil uji ini bersifat indikatif."
        )
        self.refresh()

    def refresh(self):
        if not self.data:
            return
        month, cluster = self.period.currentIndex(), self.group.currentIndex() - 1
        query = self.search.text().strip().casefold()
        self.rows = monthly.filtered(self.data, query, cluster, month)
        n = len(self.rows)
        missing = sum(p["price"] <= 0 for p, qty in self.rows)
        capital = sum(p["price"] * qty for p, qty in self.rows if p["price"] > 0)
        label = self.period.currentText() if month else "Januari–Desember 2026"
        self.count.set_value(number(n), self.group.currentText())
        self.total.set_value(number(sum(q for _, q in self.rows)) + " unit", label)
        self.capital.set_value(rupiah(capital) if n > missing else "—",
                               f"{number(missing)} produk tanpa harga" if missing else "Harga beli dari paket")
        self.heading.setText("Kebutuhan obat  ·  " + label)
        self.export.setEnabled(bool(n))
        self.show_page(0)

    def show_page(self, index):
        self.page = max(0, min(index, (len(self.rows) - 1) // self.size))
        start = self.page * self.size
        rows = self.rows[start:start + self.size]
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for r, (p, qty) in enumerate(rows):
            values = [p["code"], p["name"], monthly.CLUSTERS[p["cluster"]], p["pattern"],
                      number(qty), number(qty * p["price"]) if p["price"] > 0 else "—"]
            for col, value in enumerate(values):
                align = Qt.AlignmentFlag.AlignRight if col >= 4 else Qt.AlignmentFlag.AlignLeft
                self.table.add_item(r, col, value, align, bold=col == 4)
        self.table.blockSignals(False)
        self.prev.setEnabled(start > 0)
        self.next.setEnabled(start + len(rows) < len(self.rows))
        self.counter.setText(f"{start+1}–{start+len(rows)} dari {number(len(self.rows))}" if rows else "Tidak ada obat yang cocok")
        self.detail.setVisible(bool(rows))
        if rows:
            self.table.setCurrentCell(0, 0)
            self.table.scrollToTop()

    def select_row(self, row, *_):
        if row < 0:
            return
        p, _ = self.rows[self.page * self.size + row]
        self.title.setText(f"{p['name']}  ·  {p['code']}  ·  {number(sum(p['units']))} unit pada 2026")
        self.desc.setText(f"Pola jual {p['pattern']}  ·  ADI {number(p['adi'], 2)}  ·  CV² {number(p['cv2'], 2)}  ·  "
                          f"Pola stok {p['supply']}  ·  Harga beli {rupiah(p['price'], 2) if p['price'] > 0 else 'tidak tersedia'}")
        self.chart.set_data(list(MONTHS_ID.values()), p["actual"], p["units"])

        self.stock.setValue(-1)
        self.preview()

    def preview(self, *_):
        month = self.period.currentIndex()
        self.plan_box.setVisible(bool(month))
        if not month:
            self.plan_note.setText("Pilih satu bulan untuk menyimulasikan pembelian dengan stok fisik.")
            return
        row = self.table.currentRow()
        index = self.page * self.size + row
        if row < 0 or index >= len(self.rows) or self.stock.value() < 0:
            self.plan_note.setText("Isi stok dalam satuan yang sama dengan penjualan. Simulasi ini tidak menyimpan pesanan.")
            return
        product, units = self.rows[index]
        daily = units / monthrange(2026, month)[1]
        need = max(0, units + ceil(daily*self.lead.value()) + ceil(daily*self.reserve.value()) - self.stock.value())
        cost = rupiah(need * product["price"]) if product["price"] > 0 else "harga belum tersedia"
        self.plan_note.setText(f"Simulasi sebulan penuh · {number(need)} unit · {cost}. "
                               "Periksa pesanan berjalan. Stok dan draf tidak berubah.")

    def save_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Simpan proyeksi sesuai filter", "Proyeksi_2026.csv", "CSV (*.csv)")
        if path:
            try:
                monthly.export_csv(path, self.rows, self.period.currentIndex())
                self.notice.show_message("Ekspor CSV selesai.", "info")
            except OSError as error:
                self.notice.show_message(str(error), "danger")
