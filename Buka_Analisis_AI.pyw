"""Analisis mandiri lokal untuk mencoba arsip Apotek Pahala."""
import os
from pathlib import Path
import sys
here = Path(__file__).resolve().parent
paths = [Path(s).resolve() for s in sys.argv[1:]]
os.chdir(here)
sys.path.insert(0,str(here/"desktop"))
os.environ["APOTEK_DESKTOP_INI"] = str(here/"work"/"analysis.ini")
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from app.core.theme import theme
from app.components.auto_dialog import AutoDialog
from app.core.config import LOGO_PATH

app = QApplication([])
app.setStyle("Fusion")
app.setWindowIcon(QIcon(str(LOGO_PATH)))
theme.apply(app,"light","normal")
dialog = AutoDialog()
if not paths and not dialog.history.select.count():
    sales = here.parent/"Data Penjualan Perhari.zip"
    sources = [
        here.parent/"Paket_Full_Size_Capstone_Apotek_Pahala"/"CAPSTON PITON"/"DATA APOTEK PAHALA",
        sales if sales.is_file() else Path.home()/"Downloads"/"Data Penjualan Perhari.zip",
    ]
    paths = [p for p in sources if p.exists()]
if paths:
    dialog.load(paths)
dialog.show()
sys.exit(app.exec())
