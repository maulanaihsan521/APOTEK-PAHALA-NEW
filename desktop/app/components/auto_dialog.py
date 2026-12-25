"""Pratinjau otomatis yang terpisah dari transaksi operasional."""
import csv
from datetime import date, timedelta
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog,QLabel,QVBoxLayout,QHBoxLayout,QComboBox,QLineEdit,
                               QFileDialog,QHeaderView,QProgressBar)
from app.core.async_worker import AsyncRunner
from app.core.archive import process,restore
from app.components.upload_history import UploadHistory
from app.core.dbf import fmt
from app.core.theme import theme
from app.components.dbf_dialog import safe
from app.components.widgets import ThemedButton,Table,InlineBanner,fit_dialog_to_screen

TITLE = "Apotek Pahala · Analisis AI"
COLUMNS = [
    ["Kode","Nama barang","Mulai","Pekan 1","Pekan 2","Pekan 3","Pekan 4","Total","Galat"],
    ["Kode","Nama barang","Sumber","Jual neto","Pembelian","Stok","Opname","Prediksi","Harga"],
    ["Berkas atau lembar","Jenis data","Terbaca","Dilewati","Duplikat"],
]
WIDTHS = [[80,210,110,90,90,90,90,94,84],[75,175,98,99,130,75,105,164,85],[330,250,105,105,105]]
NOTES = [
    "Jumlah per pekan mulai Senin. Galat adalah rata-rata selisih absolut per pekan saat menguji 4 pekan terakhir. Model Extra Trees memakai hingga 104 pekan lengkap. Pekan berjalan dilewati.",
    "Syarat prediksi minimal 16 pekan berurutan, penjualan positif pada 6 dari 16 pekan terakhir dan aktif dalam 4 pekan terakhir. Prioritas per kode dari kasir, lalu harian, lalu mingguan.",
    "NTX adalah indeks pendamping DBF. Dilewati mencakup status selain penjualan atau retur dan baris tidak valid. Tabel tanggal, kode dan jumlah tanpa jenis diperlakukan sebagai penjualan.",
]


class AutoDialog(QDialog):
    progress = Signal(str)
    entry_ready = Signal(int)
    monthly_requested = Signal(str)

    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.setStyleSheet(f"QDialog {{background:{theme.tokens['surface']};}}")
        self.resize(1130,700)
        self.setAcceptDrops(True)
        self.runner = AsyncRunner(self)
        self.cancel = Event()
        self.busy = False
        self.paths = []
        self.data = None
        self.filtered = []
        body = QVBoxLayout(self)
        body.setContentsMargins(22,18,22,18)
        body.setSpacing(12)
        top = QHBoxLayout()
        title = QLabel("Prediksi permintaan otomatis")
        title.setStyleSheet("font-size:21px;font-weight:700;")
        top.addWidget(title,1)
        self.choose = ThemedButton("Pilih file","primary","upload")
        self.folder = ThemedButton("Pilih folder","outline")
        self.add = ThemedButton("Tambah file","outline","plus")
        self.add.setEnabled(False)
        self.choose.clicked.connect(lambda:self.select(False))
        self.add.clicked.connect(lambda:self.select(True))
        self.folder.clicked.connect(self.select_folder)
        for b in (self.choose,self.folder,self.add):
            top.addWidget(b)
        body.addLayout(top)
        self.entry = None
        self.history = UploadHistory("ai",lambda key:self.load([],restore_key=key))
        body.addWidget(self.history)
        self.info = InlineBanner("Seret file atau folder ke sini. Sumber terbaca dan hasil otomatis disimpan di riwayat lokal. Stok aktif tetap terpisah.","info")
        self.info.text.setTextFormat(Qt.TextFormat.PlainText)
        body.addWidget(self.info)
        self.summary = QLabel("DBF, NTX dengan DBF, ZIP kasir, Excel, CSV, TSV, TXT dan JSON")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setStyleSheet("font-weight:600;font-size:14px;")
        self.summary.setWordWrap(True)
        self.progress.connect(self.summary.setText)
        body.addWidget(self.summary)
        self.bar = QProgressBar()
        self.bar.setRange(0,0)
        self.bar.setFixedHeight(5)
        self.bar.hide()
        body.addWidget(self.bar)
        filters = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["Prediksi 4 pekan","Ringkasan barang","Pemeriksaan file"])
        self.mode.currentIndexChanged.connect(self.refresh)
        self.search = QLineEdit()
        self.search.textChanged.connect(self.refresh)
        self.export_btn = ThemedButton("Ekspor CSV","outline","download",compact=True)
        self.export_btn.clicked.connect(self.export)
        filters.addWidget(self.mode)
        filters.addWidget(self.search,1)
        filters.addWidget(self.export_btn)
        body.addLayout(filters)
        self.table = Table(COLUMNS[0])
        self.table.verticalHeader().setDefaultSectionSize(35)
        body.addWidget(self.table,1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setObjectName("MutedSmall")
        body.addWidget(self.note)
        footer = QHBoxLayout()
        self.prev = ThemedButton("Sebelumnya","outline","chevron-left",compact=True)
        self.next = ThemedButton("Berikutnya","outline","chevron-right",compact=True)
        self.prev.clicked.connect(lambda:self.show_page(self.page-1))
        self.next.clicked.connect(lambda:self.show_page(self.page+1))
        self.count = QLabel()
        for w in (self.prev,self.count,self.next):
            footer.addWidget(w)
        footer.addStretch()
        self.close_btn = ThemedButton("Tutup","primary")
        self.close_btn.clicked.connect(self.reject)
        footer.addWidget(self.close_btn)
        body.addLayout(footer)
        self.refresh()
        for b in self.findChildren(ThemedButton):
            b.setAutoDefault(False)

    def showEvent(self,event):
        super().showEvent(event)
        fit_dialog_to_screen(self)
        if not self.busy and self.data is None:
            self.history.latest()

    def reject(self):
        if self.busy:
            self.cancel.set()
            self.summary.setText("Menghentikan pemrosesan…")
            return
        super().reject()

    def dragEnterEvent(self,event):
        urls = event.mimeData().urls()
        if not self.busy and urls and all(u.isLocalFile() for u in urls):
            event.acceptProposedAction()

    def dropEvent(self,event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths and not self.busy:
            event.acceptProposedAction()
            self.load(paths)

    def select(self,append):
        paths,_ = QFileDialog.getOpenFileNames(self,"Pilih satu atau beberapa sumber","","Data apotek (*.zip *.dbf *.ntx *.001 *.002 *.101 *.xls *.xlsx *.xlsm *.csv *.tsv *.txt *.json *.jsonl);;Semua file (*)")
        if paths:
            self.load(paths,append=append)

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(self,"Pilih folder data apotek")
        if folder:
            self.load([folder])

    def load(self,paths,append=False,restore_key=None,notify=False):
        if self.busy or (not paths and not restore_key):
            return
        # Hanya unggahan baru atau permintaan eksplisit yang mengubah sumber Dashboard.
        # Membuka riwayat lama di dalam dialog tidak boleh membajak tampilan Ringkasan.
        self._notify_parent = bool(notify or paths)
        if paths:
            from app.core.monthly import is_model
            if any(is_model(path) for path in paths):
                if len(paths) != 1 or append:
                    self.info.set_message("Buka paket model sendiri melalui Pilih file, tanpa data tambahan.", "warning")
                elif self.parent() is not None:
                    self.monthly_requested.emit(str(paths[0]))
                    self.accept()
                else:
                    self.info.set_message("Masuk sebagai admin di aplikasi utama, lalu buka Prediksi Permintaan → Bulanan.", "info")
                return
        previous = self.entry if append else None
        self.entry = None
        self.history.setEnabled(False)
        self.history.select.setCurrentIndex(-1)
        self.history.status.setText("Membuka riwayat…" if restore_key else "Memproses…")
        self.paths = list(dict.fromkeys(map(str,paths)))
        self.busy = True
        self.cancel.clear()
        self.setWindowTitle(TITLE+" · Memproses")
        self.data = None
        self.search.clear()
        self.refresh()
        self.bar.show()
        self.close_btn.setText("Batalkan")
        for b in (self.choose,self.folder,self.add):
            b.setEnabled(False)
        self.info.set_message("Membaca sumber lokal, memeriksa transaksi ganda dan mencari riwayat penjualan.","info")
        self.summary.setText("Mengenali isi file…")

        def update(message):
            if self.cancel.is_set():
                raise InterruptedError("Dibatalkan")
            self.progress.emit(message)

        if restore_key:
            self.summary.setText("Membuka hasil tersimpan…")
            self.info.set_message("Membaca riwayat lokal tanpa mengunggah ulang.","info")

        def run():
            if restore_key:
                return restore("ai",restore_key),restore_key
            return process("ai",self.paths,update,previous)
        self.runner.submit(run,self.ready,self.failed,self.end_load)

    def end_load(self):
        self.busy = False
        self.bar.hide()
        self.close_btn.setText("Tutup")
        for b in (self.choose,self.folder,self.add):
            b.setEnabled(True)
        self.history.setEnabled(True)
        from app.core import daily
        pinned = self.entry and daily.selected("ai:" + str(self.entry))
        self.add.setEnabled(bool(self.entry) and not pinned)
        self.add.setToolTip("Pilih ulang folder harian untuk memuat berkas KZ baru." if pinned else "")
        if self.cancel.is_set() and not self.entry:
            self.data = None
            self.refresh()
            self.setWindowTitle(TITLE)
            self.info.set_message("Analisis dibatalkan. Tidak ada perubahan pada data.","info")
            self.summary.setText("Pilih sumber untuk memulai lagi.")
            self.history.reload(None)

    def failed(self,message,status):
        self.history.reload(None)
        self.history.status.setText("Gagal memuat atau menyimpan")
        self.setWindowTitle(TITLE)
        self.info.set_message(message[:230],"danger")
        self.summary.setText("Pilih file lain atau periksa format data.")

    def ready(self,result):
        data,self.entry = result
        notify = getattr(self,"_notify_parent",False)
        self._notify_parent = False
        self.history.reload(self.entry)
        if self.entry and notify:
            self.entry_ready.emit(self.entry)
        if not self.entry:
            self.history.status.setText("Tidak ada data untuk disimpan")
        self.data = data
        items,files = data["items"],data["files"]
        from app.core import daily
        if self.entry and daily.selected("ai:" + str(self.entry)):
            items.sort(key=lambda row: ("pred" not in row, -sum(row.get("pred", [])), row["code"]))
        preds = [r for r in items if "pred" in r]
        skipped = sum(1 for f in files if f[1] not in ("Kasir","Penjualan","Mingguan","Pembelian","Stok","Indeks NTX","Salinan identik","Katalog"))
        self.summary.setText(f"{fmt(len(preds))} prediksi  ·  {fmt(len(items))} barang  ·  {fmt(sum(f[2] for f in files))} baris terbaca  ·  {fmt(sum(f[4] for f in files))} duplikat  ·  {fmt(skipped)} sumber tak terbaca")
        self.setWindowTitle(f"{TITLE} · {len(preds)} prediksi")
        tone = "warning"
        if preds:
            start = min(r["start"] for r in preds)
            end = max(r["start"] for r in preds)+timedelta(days=27)
            if start < date.today()-timedelta(days=6):
                msg = "Simulasi historis. Tambahkan penjualan terbaru untuk prediksi terkini."
            else:
                msg = "Prediksi berdasarkan penjualan bersih."
                tone = "success"
            msg += f"  Periode {start:%d/%m/%Y} – {end:%d/%m/%Y}."
        elif data["last"]:
            msg = "Riwayat belum cukup. Tambahkan penjualan hingga tersedia 16 pekan lengkap berturut-turut."
        elif items:
            msg = "Belum ada transaksi penjualan. Klik Tambah file dan pilih ZIP penjualan harian, CSV atau Excel untuk prediksi."
        else:
            msg = "Tidak ada data yang cocok. Pilih DBF pendamping NTX atau tabel dengan tanggal, kode atau nama barang, dan jumlah terjual."
        self.info.set_message(msg,tone)
        self.mode.setCurrentIndex(0 if preds else 1 if items else 2)
        if getattr(self,"initial_mode",None) is not None:
            self.mode.setCurrentIndex(self.initial_mode)
            self.initial_mode=None
        self.refresh()

    def refresh(self,*_):
        mode = self.mode.currentIndex()
        self.search.setPlaceholderText("Cari nama file atau jenis data" if mode==2 else "Cari kode atau nama barang")
        s = self.search.text().strip().casefold()
        data = self.data or {"files":[],"items":[]}
        if mode==2:
            self.filtered = [f for f in data["files"] if s in (f[0]+" "+f[1]).casefold()]
        else:
            self.filtered = [r for r in data["items"] if (mode==1 or "pred" in r)
                             and s in (r["code"]+" "+r["name"]).casefold()]
        self.export_btn.setEnabled(bool(self.filtered))
        self.note.setText(NOTES[mode])
        self.table.setColumnCount(len(COLUMNS[mode]))
        self.table.setHorizontalHeaderLabels(COLUMNS[mode])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for col,width in enumerate(WIDTHS[mode]):
            self.table.setColumnWidth(col,width)
        header.setSectionResizeMode(0 if mode==2 else 1,QHeaderView.ResizeMode.Stretch)
        self.show_page(0)

    def values(self,r,export=False):
        mode = self.mode.currentIndex()
        if mode==2:
            return r if export else (Path(r[0]).name,r[1],*r[2:])
        title = r["name"] or r["code"]
        if r["unit"]:
            title += " · "+r["unit"]
        if mode==1:
            return (r["code"],title,r["kind"],r["net"],r["purchases"],r["stock"],r["stamp"],r.get("reason","Tersedia"),r["price"])
        return (r["code"],title,r["start"].strftime("%d/%m/%Y"),*r["pred"],round(sum(r["pred"]),2),r["mae"])

    def show_page(self,n):
        self.page = max(0,n)
        start = self.page*50
        rows = self.filtered[start:start+50]
        mode = self.mode.currentIndex()
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for i,r in enumerate(rows):
            for j,v in enumerate(self.values(r)):
                numeric = isinstance(v,(int,float))
                item = self.table.add_item(i,j,fmt(v) if numeric else v or "—",
                    Qt.AlignmentFlag.AlignRight if numeric else Qt.AlignmentFlag.AlignLeft,bold=mode==0 and j==7)
                if mode==2 and j==0:
                    item.setToolTip(r[0])
        self.table.scrollToTop()
        self.prev.setEnabled(start>0)
        self.next.setEnabled(start+50<len(self.filtered))
        self.count.setText(f"{start+1 if rows else 0}–{start+len(rows)} dari {fmt(len(self.filtered))}")

    def export(self):
        path,_ = QFileDialog.getSaveFileName(self,"Simpan hasil",self.mode.currentText()+".csv","CSV (*.csv)")
        if not path:
            return
        try:
            with open(path,"w",encoding="utf-8-sig",newline="") as f:
                writer = csv.writer(f,delimiter=";")
                writer.writerow(COLUMNS[self.mode.currentIndex()])
                for r in self.filtered:
                    writer.writerow([str(v).replace(".",",") if isinstance(v,float) else safe(v) for v in self.values(r,True)])
            self.note.setText(f"{fmt(len(self.filtered))} baris tersimpan dalam CSV.")
        except OSError:
            self.info.set_message("Tidak dapat menyimpan CSV. Tutup file jika masih terbuka atau pilih lokasi lain.","danger")
