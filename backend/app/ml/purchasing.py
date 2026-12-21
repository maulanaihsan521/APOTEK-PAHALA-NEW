"""Dua sumber CatBoost terpisah untuk simulasi dan draf pengadaan."""
from calendar import monthrange
from datetime import date, timedelta
from hashlib import sha256
from io import BytesIO
from threading import Lock
from zipfile import BadZipFile, ZipFile

from sqlalchemy import func, select
from app.core.config import MODEL_DIR
from app.models.models import Sale

LABELS = {"weekly": "Prediksi mingguan", "live": "CatBoost transaksi aktif",
          "fixed": "CatBoost 2026 prorata harian"}
REFERENCE = "data/clean/output_final/proyeksi_2026_final.parquet"
DIGEST = "e66d9f9fa5b8063d73241f97d56c9f887606b72344a67af71c201010d7ff22c5"
_lock = Lock()


def fixed(start, weeks):
    if start.year != 2026 or (start + timedelta(days=weeks*7-1)).year != 2026:
        raise ValueError("Periode mulai besok harus seluruhnya dalam 2026. Pilih durasi lebih pendek atau transaksi aktif.")
    try:
        with ZipFile(MODEL_DIR / "bulanan-2026.zip") as z:
            if z.getinfo(REFERENCE).file_size > 4_000_000:
                raise ValueError("Ukuran proyeksi tidak valid.")
            data = z.read(REFERENCE)
    except (BadZipFile, KeyError, OSError, RuntimeError) as exc:
        raise ValueError("Buka ZIP model di Prediksi Permintaan pada komputer server.") from exc
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("Proyeksi berbeda dari paket final. Impor ulang model.")
    import pyarrow.parquet as pq
    table = pq.read_table(BytesIO(data), columns=["KODE_NORM", "BULAN_TGL", "PREDIKSI_UNIT"]).to_pandas()
    pivot = table.pivot(index="KODE_NORM", columns="BULAN_TGL", values="PREDIKSI_UNIT")
    weights = [0] * 12
    for i in range(weeks*7):
        day = start + timedelta(days=i)
        weights[day.month-1] += 1
    return sum(pivot.iloc[:, m-1] * count / monthrange(2026, m)[1]
               for m, count in enumerate(weights, 1) if count).to_dict()


def fit(series, weeks):
    """Model residu gabungan. Satu baris per minggu, hanya memakai lag."""
    import numpy as np
    from catboost import CatBoostRegressor
    x, y = [], []
    states = {}

    def features(q, level):
        return [q[-1], q[-2], q[-4], sum(q[-4:])/4, sum(q[-8:])/8,
                sum(q[-12:])/12, level, sum(v > 0 for v in q[-12:])]

    for code, values in series.items():
        q = list(values)
        level = q[0]
        for i in range(1, len(q)):
            if i >= 12:
                x.append(features(q[:i], level))
                y.append(q[i]-level)
            level = (level + q[i])/2
        states[code] = (q, level)
    if not x:
        raise ValueError("Butuh riwayat sedikitnya 24 pekan dan penjualan dalam empat pekan terakhir.")
    model = None
    if np.ptp(y) > 1e-8 and np.ptp(np.asarray(x), axis=0).max() > 1e-8:
        model = CatBoostRegressor(iterations=80, depth=5, learning_rate=.08, loss_function="MAE",
                                  random_seed=42, thread_count=2, verbose=False, allow_writing_files=False)
        model.fit(x, y)
    result = dict.fromkeys(states, 0.)
    for _ in range(weeks):
        rows = [features(*state) for state in states.values()]
        delta = model.predict(rows, thread_count=2) if model is not None else np.full(len(rows), np.median(y))
        for code, correction in zip(states, delta):
            q, level = states[code]
            quantity = max(0., float(level + correction))
            result[code] += quantity
            q.append(quantity)
            states[code] = (q, (level+quantity)/2)
    return result, model is not None


def plan(db, medicines, weeks, source):
    start = date.today() + timedelta(days=1)
    if source == "fixed":
        lookup = fixed(start, weeks)
        values = {m.id: lookup[m.code] for m in medicines if m.code in lookup}
        if not values:
            raise ValueError("Tidak ada kode aktif yang sama persis dengan paket 2026. Periksa kode dan satuan.")
        return start, values, LABELS[source]
    # Periode tujuh hari bergulir berakhir kemarin. Abaikan hari ini yang belum lengkap.
    end = date.today()
    begin = end - timedelta(weeks=104)
    rows = db.execute(select(Sale.medicine_id, Sale.sale_date, func.sum(Sale.quantity)).where(
        Sale.sale_date >= begin, Sale.sale_date < end, Sale.is_demo.is_(False)
    ).group_by(Sale.medicine_id, Sale.sale_date).execution_options(yield_per=4000))
    active = {m.id for m in medicines}
    history = {}
    for key, day, qty in rows:
        if key in active:
            if key not in history:
                history[key] = [0.]*104
            history[key][(day-begin).days//7] += float(qty)
    series = {}
    for key, q in history.items():
        first = next((i for i, v in enumerate(q) if v > 0), len(q))
        if first <= 80 and sum(q[-4:]) > 0:
            series[key] = q[first:]
    with _lock:
        values, trained = fit(series, weeks)
    label = LABELS[source] if trained else "EWMA + median residual (data konstan)"
    return end, values, label
