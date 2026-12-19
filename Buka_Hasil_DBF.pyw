"""Pratinjau lokal langsung tanpa mengubah profil apotek."""
from pathlib import Path
import sys,os
here=Path(__file__).resolve().parent
os.chdir(here)
sys.path.insert(0,str(here))
os.environ['APOTEK_DESKTOP_INI']=str(here/'work'/'dbf-reader.ini')
sys.path.insert(0,str(here/'desktop'))
from PySide6.QtWidgets import QApplication

from app.core.theme import theme
from app.components.dbf_dialog import FolderDialog
from app.core.config import LOGO_PATH
from PySide6.QtGui import QIcon
app=QApplication([])
app.setStyle("Fusion")
app.setWindowIcon(QIcon(str(LOGO_PATH)))
theme.apply(app,"light","normal")
dialog=FolderDialog()
source=here.parent/"Paket_Full_Size_Capstone_Apotek_Pahala"/"CAPSTON PITON"/"DATA APOTEK PAHALA"
if source.is_dir() and not dialog.history.select.count():
    dialog.load(source)
    dialog.mode.setCurrentIndex(1)
dialog.show()
sys.exit(app.exec())

