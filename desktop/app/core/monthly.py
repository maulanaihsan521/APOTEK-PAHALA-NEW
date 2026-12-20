"""Model bulanan tetap 2026. Tidak pernah mengeksekusi skrip atau pickle dari ZIP."""
from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

# Hanya tujuh berkas yang diaudit untuk rilis ini. Arsip boleh dikompresi ulang.
FILES = {
    "models/metadata_model.json": "6a9d418890c42474700cbf6e19bad9fe06d77cd3c130928cd78a4d9a768b5210",
    "models/residual_catboost_final.cbm": "21b25d0ddb084623e06234d94c14dc501b878da0c3415e62933c6415c99cb2c7",
    "data/clean/cuaca/klimatologi_banjarnegara.parquet": "7345a3a87f360e0867038060387e245735735c52ec19608540754318155d2599",
    "data/clean/penjualan/master_obat.parquet": "d044a005193fc21449e50498f8bc7c8603eab844ba05a12d3e2375e48ce77a50",
    "data/clean/output_final/panel_historis_bulanan_final.parquet": "2c6dd75e91b01268cd8c2053f2a9b46cf6f5734deb4f7dc348ac7dab02e5fee0",
    "data/clean/output_final/proyeksi_2026_final.parquet": "e66d9f9fa5b8063d73241f97d56c9f887606b72344a67af71c201010d7ff22c5",
    "data/clean/output_final/segmentasi_produk_final.parquet": "1a8be2cba7001ce9f757de3d8e6fe3157323c14fb1136930afd22a9b6deba1e6",
}
CLUSTERS = ["Cepat", "Sedang / musiman", "Lambat"]
CACHE = "hasil-2026.json"


def location():
    home = Path(os.getenv("LOCALAPPDATA", Path.home())) / "ApotekPahalaDesktop" / "Data"
    if os.getenv("APOTEK_STORAGE_DIR"):
        home = Path(os.environ["APOTEK_STORAGE_DIR"])
    elif os.getenv("APOTEK_DESKTOP_INI"):
        home = Path(os.environ["APOTEK_DESKTOP_INI"]).with_suffix(".data")
    return Path(os.getenv("APOTEK_MODEL_DIR", home / "models")) / "bulanan-2026.zip"


def is_model(path):
    if Path(path).suffix.lower() != ".zip":
        return False
    try:
        with ZipFile(path) as z:
            return "models/metadata_model.json" in z.namelist()
    except (BadZipFile, OSError):
        return False


def checked_files(path):
    try:
        with ZipFile(path) as z:
            names = z.namelist()
            result = {}
            for name, expected in FILES.items():
                if names.count(name) != 1 or z.getinfo(name).file_size > 4_000_000:
                    raise ValueError(f"Paket model tidak lengkap atau ganda. Periksa {name}.")
                data = z.read(name)
                if hashlib.sha256(data).hexdigest() != expected:
                    raise ValueError(f"Berkas {name} berbeda dari paket final 2026.")
                result[Path(name).stem] = data
            return result
    except (BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError("Gunakan ZIP pemodelan asli yang tidak rusak dan tanpa kata sandi.") from exc


def calculate(files, tmp):
    # Impor berat hanya saat menghitung ulang, bukan ketika memulai aplikasi.
    import io
    import numpy as np
    import pandas as pd
    import pyarrow.parquet as pq
    from catboost import CatBoostRegressor

    def frame(key):
        return pq.read_table(io.BytesIO(files[key]), use_threads=False).to_pandas()

    meta = json.loads(files["metadata_model"])
    seg = frame("segmentasi_produk_final").set_index("KODE_NORM").sort_index()
    codes = seg.index
    climate = frame("klimatologi_banjarnegara").set_index("BULAN_ANGKA")
    panel = frame("panel_historis_bulanan_final")
    ref = frame("proyeksi_2026_final")
    if len(codes) != meta["jumlah_sku"] or not codes.is_unique:
        raise ValueError("Kode produk pada segmentasi tidak sesuai.")
    model = CatBoostRegressor()
    cb = tmp / "model.cbm"
    cb.write_bytes(files["residual_catboost_final"])
    model.load_model(str(cb))
    if model.feature_names_ != meta["fitur_model"]:
        raise ValueError("Urutan fitur berbeda dengan model CatBoost.")
    actual = panel.pivot(index="KODE_NORM", columns="BULAN_TGL", values="QTY_JUAL").loc[codes]
    history = actual.loc[:, "2024-01-01":"2025-12-01"].to_numpy(dtype=float)
    if history.shape != (len(codes), 24) or not np.isfinite(history).all():
        raise ValueError("Panel penjualan harus lengkap untuk 2024 dan 2025.")
    last = panel[panel.BULAN_TGL == pd.Timestamp("2025-12-01")].set_index("KODE_NORM").loc[codes]
    x = seg.reset_index()
    x["STOK_MASUK_LAG1"] = last.STOK_MASUK_BLN.to_numpy()
    x["HARGA_BELI_LAG1"] = last.HARGA_BELI_BLN.to_numpy()
    smooth = history[:, 0].copy()
    for values in history[:, 1:].T:
        smooth = 0.5 * smooth + 0.5 * values
    predictions = []
    for month in range(1, 13):
        x["BULAN_ANGKA"] = month
        x["SIN_BLN"] = np.sin(2 * np.pi * month / 12)
        x["COS_BLN"] = np.cos(2 * np.pi * month / 12)
        x["IS_RAMADAN_LEBARAN"] = int(month in (2, 3))
        for col, value in climate.loc[month].items():
            x[col] = float(value)
        for lag in (1, 2, 3, 12):
            x[f"LAG_{lag}B"] = history[:, -lag]
        for window in (3, 6, 12):
            x[f"ROLL_MEAN_{window}B"] = history[:, -window:].mean(axis=1)
        x["EWMA_3B"] = smooth
        x["TREN_3_12"] = np.divide(x.ROLL_MEAN_3B.to_numpy(), x.ROLL_MEAN_12B.to_numpy(),
                                    out=np.ones(len(codes)), where=x.ROLL_MEAN_12B.to_numpy() > 0)
        residual = model.predict(x[meta["fitur_model"]], thread_count=2)
        qty = np.maximum(0, (smooth + residual) * 1.025)
        predictions.append(np.rint(qty).astype(int))
        # Simpan presisi penuh untuk masukan bulan berikutnya.
        history = np.column_stack([history, qty])
        smooth = 0.5 * smooth + 0.5 * qty
    pred = np.column_stack(predictions)
    expected = ref.pivot(index="KODE_NORM", columns="BULAN_TGL", values="PREDIKSI_UNIT").loc[codes]
    if not expected.columns.equals(pd.date_range("2026-01-01", periods=12, freq="MS")):
        raise ValueError("Periode proyeksi paket tidak sesuai.")
    if not np.array_equal(pred, expected.to_numpy()):
        diff = int(np.count_nonzero(pred != expected.to_numpy()))
        raise ValueError(f"{diff} hasil berbeda dari proyeksi final. Model tersimpan tidak diubah.")
    capital = pred * seg.HARGA_BELI_TERAKHIR.to_numpy()[:, None]
    ref_cap = ref.pivot(index="KODE_NORM", columns="BULAN_TGL", values="ESTIMASI_MODAL_RP").loc[codes]
    if not np.allclose(capital, ref_cap.to_numpy(), atol=0.005, rtol=0):
        raise ValueError("Modal proyeksi tidak cocok dengan harga dalam paket.")
    master = frame("master_obat")
    master["kode_obat"] = master.kode_obat.astype(str).str.strip().str.upper().str.lstrip("0")
    names = master.drop_duplicates("kode_obat").set_index("kode_obat").nama.to_dict()
    products = []
    for i, (code, row) in enumerate(seg.iterrows()):
        name = row.NAMA_OBAT
        if name.startswith("Obat Kode ") and isinstance(names.get(code), str):
            name = names[code].strip() or name
        products.append(dict(code=code, name=name, cluster=int(row.CLUSTER_KMEANS),
                             pattern=row.POLA_JUAL, supply=row.POLA_STOK, price=float(row.HARGA_BELI_TERAKHIR),
                             adi=float(row.ADI_JUAL), cv2=float(row.CV2_JUAL),
                             units=pred[i].tolist(), actual=history[i, 12:24].tolist()))
    return {"products": products, "metrics": meta["metrik_evaluasi_2025"],
            "total": int(pred.sum()), "capital": float(capital.sum())}


def install(source):
    files = checked_files(source)
    dest = location()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as folder:
        tmp = Path(folder)
        result = calculate(files, tmp)
        with ZipFile(tmp / "new.zip", "w", ZIP_DEFLATED, compresslevel=2) as z:
            for path in FILES:
                z.writestr(path, files[Path(path).stem])
            z.writestr(CACHE, json.dumps(result, allow_nan=False, ensure_ascii=False))
        os.replace(tmp / "new.zip", dest)
    return result


def load():
    with ZipFile(location()) as z:
        if z.getinfo(CACHE).file_size > 5_000_000:
            raise ValueError("Hasil tidak valid. Impor ulang paket model.")
        return json.loads(z.read(CACHE))


def filtered(data, query="", cluster=-1, month=0):
    query = query.strip().casefold()
    rows = [(p, p["units"][month-1] if month else sum(p["units"])) for p in data["products"]
            if (cluster < 0 or p["cluster"] == cluster)
            and query in (p["code"] + " " + p["name"]).casefold()]
    return sorted(rows, key=lambda row: (-row[1], row[0]["code"]))


def export_csv(path, rows, month=0):
    def safe(text):
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text
    with open(path, "w", newline="", encoding="utf-8-sig") as stream:
        out = csv.writer(stream, delimiter=";")
        out.writerow(["Kode", "Nama obat", "Bulan", "Prediksi unit", "Harga beli (Rp)", "Estimasi modal (Rp)",
                      "Klaster", "Pola jual", "Pola stok", "ADI jual", "CV² jual"])
        for product, _ in rows:
            for m in ([month] if month else range(1, 13)):
                units = product["units"][m-1]
                price = product["price"]
                out.writerow([safe(product["code"]), safe(product["name"]), f"2026-{m:02}", units,
                              price if price > 0 else "", round(units * price, 2) if price > 0 else "",
                              CLUSTERS[product["cluster"]], product["pattern"], product["supply"],
                              round(product["adi"], 4), round(product["cv2"], 4)])
