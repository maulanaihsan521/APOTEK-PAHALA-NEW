"""Peluncur desktop untuk profil Windows per pengguna."""
from pathlib import Path
import os
import sys
import sqlite3
from contextlib import closing

ROOT = Path(__file__).resolve().parent
PROFILE = Path(os.environ["LOCALAPPDATA"]) / "ApotekPahalaDesktop" / "Data"


def configure(base=PROFILE):
    base.mkdir(parents=True, exist_ok=True)
    db = base / "apotek.db"
    for name in ("DATABASE_URL","APOTEK_PETUGAS_PASSWORD","APOTEK_ADMIN_PASSWORD","SECRET_KEY","APOTEK_SECRET_KEY"):
        os.environ.pop(name, None)
    os.environ.update(
        APOTEK_STORAGE_DIR=str(base), APOTEK_DATASET_DIR=str(base / "datasets"),
        APOTEK_DB_PATH=str(db), APOTEK_ADMIN_USERNAME="admin", APOTEK_REVIEW="0",
        APOTEK_DESKTOP_INI=str(base/"desktop.ini"), APOTEK_BACKUP_DIR=str(base/"backups"),
        APOTEK_MODEL_DIR=str(base/"models"), APOTEK_API_BASE="http://127.0.0.1:18464/api",
        APOTEK_HOST="127.0.0.1", APOTEK_PORT="18464", APOTEK_BMKG_AUTO="1",
        APOTEK_TRAIN_ON_SEED="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
        PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    return db


def registered(db):
    if not db.exists():
        return False
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as con:
        return bool(con.execute("select 1 from sqlite_master where type='table' and name='users'").fetchone()
                    and con.execute("select 1 from users limit 1").fetchone())


def setup(app, db):
    from PySide6.QtWidgets import (QDialog,QVBoxLayout,QLabel,QLineEdit,QPushButton,
                                   QFileDialog,QCheckBox)
    from app.core.config import PREFS
    dlg = QDialog()
    dlg.setWindowTitle("Selamat datang di Apotek Pahala")
    dlg.setFixedWidth(490)
    body = QVBoxLayout(dlg)
    body.setContentsMargins(30,28,30,28)
    body.setSpacing(12)
    title = QLabel("Siapkan akun admin")
    title.setStyleSheet("font-size:22px;font-weight:700;")
    body.addWidget(title)
    def message(s):
        label = QLabel(s)
        label.setWordWrap(True)
        body.addWidget(label)
        return label
    message("Nama pengguna Anda adalah admin. Buat kata sandi minimal 12 karakter untuk komputer ini.")
    first, second = QLineEdit(), QLineEdit()
    for box, placeholder in ((first,"Kata sandi baru"),(second,"Ulangi kata sandi")):
        box.setEchoMode(QLineEdit.EchoMode.Password)
        box.setMinimumHeight(40)
        box.setPlaceholderText(placeholder)
        body.addWidget(box)
    toggle = QCheckBox("Tampilkan kata sandi")
    toggle.toggled.connect(lambda on: [box.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password) for box in (first,second)])
    body.addWidget(toggle)
    data = QPushButton("Pilih folder data capstone (opsional)")
    data.setAutoDefault(False)
    body.addWidget(data)
    desc = message("Mulai dengan data kosong atau pilih folder real yang berisi metadata.json dan data CSV. Pelatihan awal memerlukan beberapa menit.")
    error = message("")
    error.setStyleSheet("color:#CE4444;")
    selected = []
    def browse():
        if selected:
            selected.clear()
            desc.setText("Mulai tanpa data penjualan. Data bisa diimpor setelah masuk.")
            data.setText("Pilih folder data capstone (opsional)")
            return
        folder = QFileDialog.getExistingDirectory(dlg,"Pilih folder real")
        if folder:
            path = Path(folder)
            if path.name.lower() != "real" or not all((path/f).is_file() for f in
                    ("metadata.json","obat.csv","cuaca_harian.csv","penjualan_harian.csv","permintaan_mingguan.csv")):
                error.setText("Pilih folder real yang berisi seluruh berkas data capstone.")
                return
            selected.append(path)
            data.setText("Batalkan pilihan data")
            error.clear()
            desc.setText("Data capstone akan dimuat dari " + str(path))
    data.clicked.connect(browse)
    start = QPushButton("Buat akun dan lanjutkan")
    start.setProperty("variant","primary")
    start.setMinimumHeight(42)
    start.setDefault(True)
    body.addWidget(start)
    def accept():
        if len(first.text().strip()) < 12:
            error.setText("Gunakan minimal 12 karakter.")
        elif first.text() != second.text():
            error.setText("Kedua kata sandi belum sama.")
        else:
            if selected:
                os.environ["APOTEK_DATASET_DIR"] = str(selected[0].parent)
            os.environ["APOTEK_ADMIN_PASSWORD"] = first.text()
            PREFS.last_username = "admin"
            PREFS.sync()
            dlg.accept()
    start.clicked.connect(accept)
    return bool(dlg.exec())


def main():
    os.chdir(ROOT)
    db=configure()
    sys.path.insert(0,str(ROOT/"desktop"))
    from app.core.daily import selected
    # Sumber harian tidak memerlukan unduhan prakiraan dari luar aplikasi.
    if selected():
        os.environ["APOTEK_BMKG_AUTO"] = "0"
    import run
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication, QMessageBox
    lock=QLockFile(str(PROFILE/"pahala.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        app=QApplication([])
        QMessageBox.information(None,"Apotek Pahala","Aplikasi sedang berjalan. Pilih Apotek Pahala di bilah tugas.")
        return 0
    return run.main(lambda app: registered(db) or setup(app,db))


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except Exception:
        import ctypes,traceback
        PROFILE.mkdir(parents=True,exist_ok=True)
        log=PROFILE/"startup.log"
        log.write_text(traceback.format_exc(),encoding="utf-8")
        ctypes.windll.user32.MessageBoxW(None, f"Aplikasi belum dapat dibuka. Lihat {log}", "Apotek Pahala", 16)
        raise
