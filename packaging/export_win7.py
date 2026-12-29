"""Ekspor privat di host x64 dari satu entri Data Penjualan Perhari."""
import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def centers(folder, year):
    import numpy as np
    from sklearn.cluster import KMeans
    from sklearn.preprocessing import StandardScaler
    from threadpoolctl import threadpool_limits

    with np.load(folder / f"pred_{year}.npz", allow_pickle=False) as data:
        raw = np.stack([data[k] for k in ("ADI_JUAL", "CV2_JUAL", "RATA_HARIAN_JUAL")], axis=1)
        labels = data["CLUSTER_KMEANS"].astype(int)
    scaler = StandardScaler()
    x = scaler.fit_transform(np.log1p(raw))
    with threadpool_limits(limits=1):
        model = KMeans(n_clusters=3, n_init=20, random_state=42).fit(x)
    order = []
    for i in range(3):
        ids = np.unique(model.labels_[labels == i])
        if len(ids) != 1:
            raise ValueError("Pengelompokan tidak sama dengan pelatihan.")
        order.append(ids[0])
    points = model.cluster_centers_[order]
    if not np.array_equal(((x[:, None, :] - points)**2).sum(axis=-1).argmin(axis=1), labels):
        raise ValueError("Pusat kelompok tidak mereproduksi label asli.")
    return [scaler.mean_.tolist(), scaler.scale_.tolist(), points.tolist()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--id", type=int, required=True)
    args = parser.parse_args()
    path = args.archive.resolve(strict=True)
    if not path.is_file():
        parser.error("Pilih berkas arsip SQLite.")
    target = ROOT / "work/win7/private"
    if target.exists():
        parser.error("Folder model sudah ada. Cadangkan dan pindahkan sebelum mengekspor ulang.")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    sys.path.insert(0, str(ROOT / "desktop"))
    from app.core import archive, daily, daily_fit
    from catboost import CatBoostRegressor

    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder = Path(tmp)
        with patch.object(archive, "archive_path", return_value=path):
            entry = daily.selected(f"ai:{args.id}")
            if not entry:
                parser.error("Pilih ID unggahan Data Penjualan Perhari.")
            daily.extract(entry, folder)
        out = folder / "export"
        out.mkdir()
        fit = CatBoostRegressor.fit
        for year in (2025, 2026):
            def save_fit(model, pool, *a, **kw):
                result = fit(model, pool, *a, **kw)
                model.save_model(str(out / f"model{year}.py"), format="python", pool=pool)
                return result

            with patch.object(CatBoostRegressor, "fit", save_fit):
                daily_fit.run(folder, year)
            (out / f"kmeans{year}.json").write_text(
                json.dumps(centers(folder, year), allow_nan=False), encoding="utf8")
            shutil.copy2(folder / f"model_{year}.json", out)
        out.rename(target)


if __name__ == "__main__":
    main()
