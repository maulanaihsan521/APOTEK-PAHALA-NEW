"""Tinjau data pembelian dan opname kasir secara lokal."""
import csv
from pathlib import Path

from PySide6.QtCore import Qt,Signal
from PySide6.QtWidgets import (QDialog,QLabel,QVBoxLayout,QHBoxLayout,QComboBox,QLineEdit,
                               QFileDialog,QHeaderView)
from app.core.async_worker import AsyncRunner
from app.core.dbf import FOCUS, fmt
from app.core.archive import process,restore
from app.components.upload_history import UploadHistory
from app.core.theme import theme
from app.components.widgets import ThemedButton,Table,InlineBanner,fit_dialog_to_screen


def safe(value):
    if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")):
        return "'"+value
    return value


class FolderDialog(QDialog):
    entry_ready = Signal(int)
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle("Apotek Pahala · Olah folder DBF")
        self.setStyleSheet(f"QDialog {{background:{theme.tokens['surface']};}}")
        self.resize(1090,678)
        self.runner=AsyncRunner(self)
        self.data=None
        self.busy=False
        self.page=0
        self.filtered=[]
        body=QVBoxLayout(self)
        body.setContentsMargins(22,18,22,18)
        body.setSpacing(12)
        top=QHBoxLayout()
        title=QLabel("Pembelian dan stok opname")
        title.setStyleSheet("font-size:21px;font-weight:700;")
        top.addWidget(title,1)
        self.choose=ThemedButton("Pilih folder","primary","upload")
        self.choose.clicked.connect(self.select)
        top.addWidget(self.choose)
        body.addLayout(top)
        self.history=UploadHistory("dbf",lambda key:self.load(None,key))
        body.addWidget(self.history)
        self.info=InlineBanner("Pilih DATA APOTEK PAHALA. File BL dan ST serta hasilnya disimpan otomatis di riwayat lokal.","info")
        body.addWidget(self.info)
        self.summary=QLabel("Kode barang menjadi penghubung antara faktur dan stok opname.")
        self.summary.setStyleSheet("font-weight:600;font-size:14px;")
        self.summary.setWordWrap(True)
        body.addWidget(self.summary)
        filters=QHBoxLayout()
        self.search=QLineEdit()
        self.search.setPlaceholderText("Cari nama atau kode barang")
        self.search.textChanged.connect(self.apply_filter)
        filters.addWidget(self.search,1)
        self.mode=QComboBox()
        self.mode.addItems(["Semua barang","Obat fokus capstone","Ada selisih stok","Belum ada opname"])
        self.mode.currentIndexChanged.connect(self.apply_filter)
        filters.addWidget(self.mode)
        self.issues=ThemedButton("Baris dilewati","outline","download",compact=True)
        self.issues.clicked.connect(lambda:self.export(True))
        self.issues.setEnabled(False)
        filters.addWidget(self.issues)
        self.export_btn=ThemedButton("Ekspor CSV","outline","download",compact=True)
        self.export_btn.clicked.connect(lambda:self.export(False))
        self.export_btn.setEnabled(False)
        filters.addWidget(self.export_btn)
        body.addLayout(filters)
        self.table=Table(["Kode","Nama barang","Pembelian bersih","Opname","Sistem","Fisik","Selisih"])
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        for col,w in ((0,82),(2,175),(3,112),(4,88),(5,88),(6,88)):
            self.table.setColumnWidth(col,w)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.cellDoubleClicked.connect(self.detail)
        body.addWidget(self.table,1)
        self.note=QLabel("Pembelian mencakup semua faktur terbaca, per satuan. Stok memakai tanggal opname terakhir tiap kode. Selisih = fisik − sistem. Klik ganda untuk detail.")
        self.note.setObjectName("MutedSmall")
        self.note.setWordWrap(True)
        body.addWidget(self.note)
        foot=QHBoxLayout()
        self.prev=ThemedButton("Sebelumnya","outline","chevron-left",compact=True)
        self.prev.clicked.connect(lambda:self.show_page(self.page-1))
        self.next=ThemedButton("Berikutnya","outline","chevron-right",compact=True)
        self.next.clicked.connect(lambda:self.show_page(self.page+1))
        self.count=QLabel()
        for w in (self.prev,self.count,self.next):
            foot.addWidget(w)
        foot.addStretch()
        close=ThemedButton("Tutup","primary")
        close.clicked.connect(self.reject)
        foot.addWidget(close)
        body.addLayout(foot)
        self.apply_filter()

    def showEvent(self,event):
        super().showEvent(event)
        fit_dialog_to_screen(self)
        if not self.busy and self.data is None:
            self.history.latest()

    def reject(self):
        if not self.busy:
            super().reject()

    def select(self):
        folder=QFileDialog.getExistingDirectory(self,"Pilih DATA APOTEK PAHALA")
        if folder:self.load(folder)

    def load(self,folder,restore_key=None,notify=False):
        if self.busy:return
        self._notify_parent = bool(notify or folder)
        self.busy=True
        self.history.setEnabled(False)
        self.history.status.setText("Membuka riwayat…" if restore_key else "Memproses…")
        self.choose.setEnabled(False)
        self.data=None
        self.issues.setEnabled(False)
        self.search.clear()
        self.mode.setCurrentIndex(0)
        self.apply_filter()
        self.summary.setText("Mengelompokkan barang berdasarkan kode…")
        self.info.set_message("Membaca file DBF lokal. Berkas asli tetap utuh.","info")
        def ok(result):
            data,key=result
            notify = getattr(self,"_notify_parent",False)
            self._notify_parent = False
            self.history.reload(key)
            if key and notify:self.entry_ready.emit(key)
            self.data=data
            c=data["counts"]
            rows=data["items"]
            dates=[r["first"] for r in rows if r["first"]]
            last=max((r["last"] for r in rows if r["last"]),default=None)
            period=f"  ·  Faktur {min(dates):%d/%m/%Y} – {last:%d/%m/%Y}" if dates else ""
            self.info.set_message(f"{fmt(c['BL'])} file pembelian  ·  {fmt(c['ST'])} file opname{period}  ·  {data['bad']} baris dilewati  ·  {len(data['errors'])} file gagal","warning" if data['bad'] or data['errors'] else "success")
            self.issues.setEnabled(bool(data['bad'] or data['errors']))
            self.setWindowTitle("Olah DBF  ·  "+(Path(folder).name if folder else "Riwayat unggahan"))
            self.apply_filter()
        def failed(message,status):
            self.history.reload(None)
            self.history.status.setText("Gagal memuat atau menyimpan")
            self.summary.setText("Pilih folder lain untuk mencoba lagi.")
            self.info.set_message(message,"danger")
        def finished():
            self.busy=False
            self.history.setEnabled(True)
            self.choose.setEnabled(True)
        def run():
            if restore_key:return restore("dbf",restore_key),restore_key
            return process("dbf",[folder])
        self.runner.submit(run,ok,failed,finished)

    def apply_filter(self,*_):
        needle=self.search.text().strip().casefold()
        test=[lambda r:True,lambda r:r["code"] in FOCUS,
              lambda r:r["diff"] not in (0,None),lambda r:r["opname"] is None][self.mode.currentIndex()]
        self.filtered=[r for r in (self.data or {}).get("items",[]) if test(r)
            and needle in (r["code"]+" "+r["name"]).casefold()]
        if self.data:
            total=self.data["totals"]
            diff=sum(r["diff"] not in (None,0) for r in self.filtered)
            self.summary.setText(f"{fmt(len(self.filtered))} barang ditampilkan   ·   {fmt(diff)} dengan selisih stok   ·   {fmt(sum(total.values()))} baris sumber valid")
        self.export_btn.setEnabled(bool(self.filtered))
        self.show_page(0)

    def show_page(self,n):
        self.page=max(0,n)
        start=self.page*50
        rows=self.filtered[start:start+50]
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for i,r in enumerate(rows):
            for j,v in enumerate((r["code"],r["name"],r["purchase_text"],r["opname"].strftime("%d/%m/%Y") if r["opname"] else "—",fmt(r["system"]),fmt(r["physical"]),fmt(r["diff"]))):
                self.table.add_item(i,j,v,Qt.AlignmentFlag.AlignRight if j>=4 else Qt.AlignmentFlag.AlignLeft)
                self.table.item(i,j).setToolTip(v)
        self.count.setText(f"{start+1 if rows else 0}–{start+len(rows)} dari {fmt(len(self.filtered))}")
        self.prev.setEnabled(n>0)
        self.next.setEnabled(start+len(rows)<len(self.filtered))

    def detail(self,row,col):
        item=self.filtered[self.page*50+row]
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setText(f"{item['name']}  ·  Faktur {item['first'] or '—'} hingga {item['last'] or '—'}  ·  Pembelian {item['purchase_text']}  ·  Harga jual saat opname {fmt(item['price'])}  ·  Harga beli {fmt(item['cost'])}")

    def export(self,issues):
        path,_=QFileDialog.getSaveFileName(self,"Simpan hasil","Pemeriksaan.csv" if issues else "Ringkasan_Apotek.csv","CSV (*.csv)")
        if not path:return
        if Path(path).suffix.lower()!=".csv":
            self.info.set_message("Pilih nama berkas dengan akhiran .csv.","warning")
            return
        try:
            with open(path,"w",newline="",encoding="utf-8-sig") as f:
                out=csv.writer(f)
                if issues:
                    out.writerow(["file","urutan_aktif","kode","alasan"])
                    for r in self.data["issues"]:out.writerow([safe(v) for v in r])
                    for msg in self.data["errors"]:out.writerow(["","","",safe(msg)])
                else:
                    out.writerow(["kode","nama","pembelian_bersih","awal_faktur","akhir_faktur","tanggal_opname","stok_sistem","stok_fisik","selisih","harga_jual","harga_beli"])
                    for r in self.filtered:
                        out.writerow([safe(r[k]) for k in ("code","name","purchase_text","first","last","opname","system","physical","diff","price","cost")])
            self.info.set_message("CSV tersimpan di "+path,"success")
        except OSError:
            self.info.set_message("Gagal menyimpan CSV. Tutup berkas atau pilih lokasi lain.","danger")
