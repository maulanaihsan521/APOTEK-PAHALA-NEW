"""Semua tes Qt memakai profil sementara, terlepas dari urutan koleksi modul."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

profile = TemporaryDirectory(prefix="apotek-qt-", ignore_cleanup_errors=True)
os.environ["APOTEK_DESKTOP_INI"] = str(Path(profile.name) / "prefs.ini")
os.environ["APOTEK_MODEL_DIR"] = str(Path(profile.name) / "models")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
