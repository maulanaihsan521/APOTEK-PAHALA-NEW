"""Pilihan riwayat untuk analisis lokal dan rincian DBF."""
from datetime import datetime
import sqlite3

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QWidget
from PySide6.QtCore import Qt
from app.core.archive import history


class UploadHistory(QWidget):
    def __init__(self,kind,open_entry):
        super().__init__()
        self.kind = kind
        self.open_entry = open_entry
        row = QHBoxLayout(self)
        row.setContentsMargins(0,0,0,0)
        row.addWidget(QLabel("Riwayat unggahan"))
        self.select = QComboBox()
        self.select.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.select.setMinimumContentsLength(14)
        self.select.activated.connect(self.open_selected)
        row.addWidget(self.select,1)
        self.status = QLabel()
        self.status.setObjectName("MutedSmall")
        row.addWidget(self.status)
        self.reload(None)

    def reload(self,key):
        self.select.clear()
        try:
            rows = history(self.kind)
        except (OSError,sqlite3.Error):
            self.status.setText("Riwayat tidak tersedia")
            return
        for entry,saved,title,count in rows:
            stamp = datetime.fromisoformat(saved)
            amount = f"{count:,}".replace(",",".")
            label = f"{stamp:%d/%m/%Y %H:%M}   ·   {amount} barang   ·   {title}"
            self.select.addItem(label,entry)
            self.select.setItemData(self.select.count()-1,label,Qt.ItemDataRole.ToolTipRole)
        self.select.setPlaceholderText("Pilih riwayat" if rows else "Belum ada unggahan tersimpan")
        self.select.setCurrentIndex(self.select.findData(key) if key else -1)
        self.select.setEnabled(bool(rows))
        self.status.setText("Tersimpan di komputer ini" if key else "Simpan otomatis aktif")

    def open_selected(self,index):
        if index>=0:
            self.open_entry(self.select.itemData(index))

    def latest(self):
        if self.select.count():
            self.open_selected(0)
