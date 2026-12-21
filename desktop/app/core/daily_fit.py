"""Analisis Apotek Pahala hanya dari transaksi KZ harian. Tidak membaca paket model."""

import json
import sqlite3
from collections import Counter
from functools import lru_cache

import numpy as np


def matrix(folder, summary, row_count):
    from contextlib import closing

    with closing(sqlite3.connect((folder / "kz.sqlite").as_uri() + "?mode=ro", uri=True)) as c:
        _read_months(c, folder, summary, row_count)


def _read_months(c, folder, summary, row_count):
    c.execute("pragma cache_size=-16000")
    codes = [s[0] for s in c.execute("select distinct code from sales order by code")]
    if len(codes) != summary[3]:
        raise ValueError("Jumlah kode berbeda dari arsip harian.")
    pos = {s: i for i, s in enumerate(codes)}
    dates = [s[0] for s in c.execute("select distinct day from sales order by day")]
    months = sorted({s[:7] for s in dates})
    days = Counter(s[:7] for s in dates)
    if len(months) < 38 or not dates[-1].endswith("-12-31"):
        raise ValueError("Riwayat bulanan belum lengkap.")
    if not all(
        int(s[:4]) * 12 + int(s[5:]) == int(months[0][:4]) * 12 + int(months[0][5:]) + i
        for i, s in enumerate(months)
    ):
        raise ValueError("Ada satu bulan penuh tanpa data. Periksa arsip harian.")
    m = {s: i for i, s in enumerate(months)}
    shape = (len(codes), len(months))
    mat = np.zeros((6, *shape))
    net, count, ps, ps2, observed, revenue = mat
    names = [""] * len(codes)
    sql = """select code,day, max(name),sum(sold-returned),sum(tr+rt),sum(amount_cents)
             from sales group by code,day order by code,day"""
    for code, day, name, q, rn, amt in c.execute(sql):
        i = pos[code]
        j = m[day[:7]]
        if name:
            names[i] = name
        net[i, j] += q
        observed[i, j] += rn
        if q > 0:
            count[i, j] += 1
            ps[i, j] += q
            ps2[i, j] += q * q
        if amt is not None:
            revenue[i, j] += amt / 100
    if abs(net.sum() - summary[6] + summary[7]) >= 0.01 or int(observed.sum()) != row_count:
        raise ValueError("Total penjualan berbeda dari arsip harian.")
    np.savez_compressed(
        folder / "series.npz",
        mat=mat,
        codes=codes,
        months=months,
        days=[days[s] for s in months],
        names=names,
    )


def run(folder, year):
    import pandas as pd
    from catboost import CatBoostRegressor, Pool
    from sklearn.cluster import KMeans
    from sklearn.preprocessing import StandardScaler
    from threadpoolctl import threadpool_limits

    za = np.load(folder / "series.npz", allow_pickle=False)
    months = za["months"].tolist()
    codes = za["codes"]
    days = za["days"]
    net, n, s, ss, observed, revenues = za["mat"]
    del revenues
    cut = months.index(str(year - 1) + "-12") + 1
    final = cut == len(months)
    known = observed[:, :cut].sum(axis=1) > 0

    Y = np.maximum(0.0, net[:, :cut])
    a, b, c, e = [np.cumsum(x[:, :cut], axis=1) for x in (n, s, ss, observed)]
    D = np.cumsum(days[:cut])

    @lru_cache(maxsize=2)
    def profile(j):
        live = e[:, j - 1] > 0
        nn = a[live, j - 1]
        su = b[live, j - 1]
        s2 = c[live, j - 1]
        T = D[j - 1]
        active = nn > 0
        adi = T / np.maximum(1, nn)
        cv = np.zeros(len(nn))
        valid = nn > 1
        cv[valid] = np.maximum(
            0, (s2[valid] * nn[valid] / su[valid] ** 2 - 1) * nn[valid] / (nn[valid] - 1)
        )
        rate = su / T
        pattern = np.select(
            [~active, (adi < 1.32) & (cv < 0.49), adi < 1.32, cv < 0.49],
            ["Tanpa aktivitas", "Smooth", "Erratic", "Intermittent"],
            default="Lumpy",
        )
        X = StandardScaler().fit_transform(np.log1p(np.stack([adi, cv, rate], axis=1)))
        if len(np.unique(X, axis=0)) < 3:
            raise ValueError("Tiga kelompok memerlukan sedikitnya tiga profil penjualan berbeda.")
        with threadpool_limits(limits=1):
            labels = KMeans(n_clusters=3, n_init=20, random_state=42).fit_predict(X)
        order = sorted(range(3), key=lambda l: (-rate[labels == l].mean(), l))
        cluster = np.array([order.index(l) for l in labels])
        return live, {
            "KODE_NORM": codes[live],
            "POLA_JUAL": pattern,
            "CLUSTER_KMEANS": cluster.astype(str),
            "ADI_JUAL": adi,
            "CV2_JUAL": cv,
            "RATA_HARIAN_JUAL": rate,
        }

    def features(j, month, h, level):
        live, profile_fields = profile(j)
        last = h[live, :]
        values = dict(profile_fields)
        values.update(
            BULAN_ANGKA=month,
            SIN_BLN=np.sin(2 * np.pi * month / 12),
            COS_BLN=np.cos(2 * np.pi * month / 12),
        )
        for lag in (1, 2, 3, 12):
            values[f"LAG_{lag}B"] = last[:, -lag]
        for t in (3, 6, 12):
            values[f"ROLL_MEAN_{t}B"] = last[:, -t:].mean(axis=1)
        base = values["ROLL_MEAN_12B"]
        values.update(
            TREN_3_12=np.divide(values["ROLL_MEAN_3B"], base, out=np.ones(len(base)), where=base > 0),
            EWMA_3B=level[live],
        )
        out = pd.DataFrame(values)
        for k in out.columns[:3]:
            out[k] = out[k].astype("object")
        return out, live

    frames = []
    targets = []
    first_j = 13 if months[0] == "2017-08" else 12
    for j in range(first_j, cut):
        hist = Y[:, max(0, j - 24) : j]
        level = hist[:, 0].copy()
        for prev in hist[:, 1:].T:
            level = 0.5 * (level + prev)
        df, mask = features(j, int(months[j][5:]), hist, level)
        frames.append(df)
        targets.append((Y[:, j] - level)[mask])
    train = pd.concat(frames, ignore_index=True)
    sample_count = len(train)
    features_names = list(train.columns)
    assert train.shape[1] == 18
    del frames, df
    pool = Pool(
        train,
        np.concatenate(targets),
        cat_features=["KODE_NORM", "POLA_JUAL", "CLUSTER_KMEANS"],
        thread_count=2,
    )
    del train, targets
    model = CatBoostRegressor(
        loss_function="MAE",
        iterations=350,
        learning_rate=0.04,
        depth=6,
        l2_leaf_reg=12,
        thread_count=2,
        random_seed=42,
        verbose=False,
        allow_writing_files=False,
    )
    model.fit(pool)
    del pool
    model.save_model(str(folder / f"harian_{year}.cbm"))
    h = Y[:, -24:]
    level = h[:, 0].copy()
    for prev in h[:, 1:].T:
        level = 0.5 * (level + prev)
    baseline_ewma = np.repeat(level[known, None], 12, axis=1)
    baseline_naive = Y[known, -12:]
    baseline_avg = np.repeat(Y[known, -3:].mean(axis=1)[:, None], 12, axis=1)
    forecast = []
    for month in range(1, 13):
        df, l = features(cut, month, h, level)
        assert np.array_equal(l, known)
        p = np.zeros(len(Y))
        p[l] = np.maximum(0, (level[l] + model.predict(df, thread_count=2)) * 1.025)
        forecast.append(p[l])
        h = np.column_stack([h[:, 1:], p])
        level = 0.5 * (level + p)
    pred = np.column_stack(forecast)
    profile_data = profile(cut)[1]
    assert np.isfinite(pred).all()

    np.savez_compressed(
        folder / f"pred_{year}.npz",
        **profile_data,
        pred=pred,
        ewma=baseline_ewma,
        naive=baseline_naive,
        ma3=baseline_avg,
    )
    info = {
        "year": year,
        "cut": months[cut - 1],
        "n": int(known.sum()),
        "pairs": int(pred.size),
        "sample_count": sample_count,
        "features": features_names,
        "total": int(np.rint(pred).sum()),
        "month": np.rint(pred).sum(0).astype(int).tolist(),
        "clusters": dict(Counter(profile_data["CLUSTER_KMEANS"].tolist())),
        "patterns": dict(Counter(profile_data["POLA_JUAL"].tolist())),
        "days": int(D[-1]),
    }
    if not final:
        actual = np.maximum(0, net[known, cut : cut + 12])
        assert actual.shape == pred.shape and actual.sum() > 0
        info.update(
            actual=actual.sum(0).tolist(),
            new=int((~known & (observed[:, cut : cut + 12].sum(axis=1) > 0)).sum()),
            new_sales=float(net[~known, cut : cut + 12].sum()),
        )

        def metric(p, y):
            err = p - y
            return {
                "mae": float(np.abs(err).mean()),
                "rmse": float(np.sqrt((err**2).mean())),
                "wmape": float(100 * np.abs(err).sum() / y.sum()),
                "month": (100 * np.abs(err).sum(axis=0) / y.sum(axis=0)).tolist(),
                "sum": float(p.sum()),
                "bias": float(100 * err.sum() / y.sum()),
            }

        info["metrics"] = {
            method: metric(pp, actual)
            for method, pp in zip(
                ("CatBoost", "EWMA", "Musiman", "Rerata 3 bulan"),
                (pred, baseline_ewma, baseline_naive, baseline_avg),
            )
        }
        info["cluster_metrics"] = {}
        info["pattern_metrics"] = {}
        for key, field in [("cluster_metrics", "CLUSTER_KMEANS"), ("pattern_metrics", "POLA_JUAL")]:
            for value in set(profile_data[field]):
                idx = profile_data[field] == value
                ya = actual[idx]
                info[key][str(value)] = {
                    "n": int(idx.sum()),
                    "actual": float(ya.sum()),
                    "pred": float(pred[idx].sum()),
                    "mae": float(abs(pred[idx] - ya).mean()),
                    "wmape": float(100 * abs(pred[idx] - ya).sum() / ya.sum()) if ya.sum() > 0 else None,
                }
        info["inactive"] = {
            "n": int((actual.sum(axis=1) == 0).sum()),
            "pred": float(pred[actual.sum(axis=1) == 0].sum()),
        }

    (folder / f"model_{year}.json").write_text(
        json.dumps(info, indent=2, allow_nan=False, ensure_ascii=False), encoding="utf8"
    )
