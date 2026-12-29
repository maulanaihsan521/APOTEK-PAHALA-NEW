"""Periksa runtime yang sudah terpasang tanpa membuka profil kasir."""
import ctypes
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


def check():
    root = Path(sys.executable).resolve().parent.parent
    if not (root / "ApotekPahala.exe").is_file():
        raise RuntimeError("Gunakan pemeriksa yang disertakan sesudah instalasi.")
    os.chdir(root)
    win = sys.getwindowsversion()
    print("Windows", win.major, win.minor, "build", win.build, "SP", win.service_pack_major)
    print("Proses", struct.calcsize("P") * 8, "bit")
    if struct.calcsize("P") != 4:
        raise RuntimeError("Pilih paket x86.")
    if not hasattr(ctypes.windll.kernel32, "AddDllDirectory"):
        raise RuntimeError("Windows memerlukan pembaruan untuk AddDllDirectory.")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["LOCALAPPDATA"] = tmp
        sys.path.insert(0, str(root))
        import bootstrap
        bootstrap.configure()
        os.environ["APOTEK_BMKG_AUTO"] = "0"
        sys.path.insert(0, str(root / "desktop"))
        import run
        from app.core.fixed_model import FixedModel
        from PySide2.QtCore import qVersion
        ui = run.QApplication([])
        run.theme.apply(ui, "light", "normal")
        print("Antarmuka Qt", qVersion(), "OK")
        for year in (2025, 2026):
            model = FixedModel(year)
            if not len(model.leaves):
                raise RuntimeError("Model kosong")
            print("Pemuatan model", year, "OK")
            del model
        code = """
import sys
sys.path.insert(0, 'backend')
from app.main import app
from sklearn.ensemble import ExtraTreesRegressor
import pandas, sqlite3
r = ExtraTreesRegressor(n_estimators=2, n_jobs=1, random_state=42)
r.fit([[0],[1],[2]], [0,1,2])
assert r.predict([[1]])[0] == 1
from app.ml.features import DatasetBundle, add_calendar, forecast_recursive
idx = pandas.date_range('2024-12-30', periods=52, freq='W-MON')
weekly = pandas.DataFrame({'demand': range(52)}, index=idx)
calendar = add_calendar(weekly.copy())
if not calendar['sin_week'].notna().all():
    raise RuntimeError('Kalender mingguan tidak valid.')
weather = pandas.DataFrame({'temperature': 24., 'rainfall': 0., 'humidity': 70.}, index=idx)
test = DatasetBundle(pandas.DataFrame(), weekly, idx[-1], weather)
forecast = forecast_recursive(test, 4, lambda x: [7.0])
if forecast['week_of_year'].tolist() != [1, 2, 3, 4]:
    raise RuntimeError('Perhitungan pekan pergantian tahun berbeda.')
print('Layanan lokal, perhitungan uji dan pergantian tahun OK')
"""
        subprocess.run([sys.executable, "-B", "-c", code], check=True, timeout=120)
    print("LULUS - Lanjutkan uji masuk dan impor salinan data.")


if __name__ == "__main__":
    check()
