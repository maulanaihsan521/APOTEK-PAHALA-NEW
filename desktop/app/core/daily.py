"""Proyeksi terpisah untuk satu folder ekspor harian. Tidak memakai basis operasional."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import zlib
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from app.core import archive

SOURCE = "Data Penjualan Perhari"
CLUSTERS = ("Cepat", "Sedang", "Lambat")
REDO = "Pilih Hitung ulang untuk melatih CatBoost dari arsip harian."


@dataclass(frozen=True)
class Entry:
    key: int
    fingerprint: str
    items: int

    @property
    def path(self):
        return archive.archive_path().parent / "harian" / (self.fingerprint + ".json")


def selected(source=None):
    if source is None:
        from app.core.config import PREFS

        source = PREFS.dashboard_source
    if source == "" and archive.archive_path().exists():
        with closing(
            sqlite3.connect(archive.archive_path().resolve().as_uri() + "?mode=ro", uri=True)
        ) as con:
            first = con.execute(
                "SELECT kind,id FROM history ORDER BY saved DESC,id DESC LIMIT 1"
            ).fetchone()
        if first:
            source = f"{first[0]}:{first[1]}"
    if not re.fullmatch(r"ai:\d+", source or ""):
        return None
    db = archive.archive_path()
    if not db.exists():
        return None
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        row = con.execute(
            "select id,lower(hex(fingerprint)),items,title from history where kind='ai' and id=?",
            (int(source[3:]),),
        ).fetchone()
    if row and row[3].casefold() == SOURCE.casefold():
        return Entry(*row[:3])
    return None


def validate(data, entry):
    if (
        data.get("source") != SOURCE
        or data.get("fingerprint") != entry.fingerprint
        or data.get("year") != 2026
    ):
        raise ValueError("Sumber proyeksi berbeda dari unggahan yang dipilih.")
    products = data["products"]
    if (
        not products
        or len(products) != entry.items
        or len({p["code"] for p in products}) != len(products)
    ):
        raise ValueError("Jumlah kode tidak sesuai dengan arsip harian.")
    for p in products:
        if (
            len(p["units"]) != 12
            or len(p["actual"]) != 12
            or not 0 <= p["cluster"] <= 2
            or any(type(x) != int or x < 0 for x in p["units"])
            or any(not math.isfinite(x) for x in p["actual"])
            or not all(math.isfinite(p[k]) and p[k] >= 0 for k in ("adi", "cv2"))
            or "price" in p
            or "supply" in p
        ):
            raise ValueError("Data produk tidak sesuai dengan format harian.")
    if data["total"] != sum(sum(p["units"]) for p in products):
        raise ValueError("Total proyeksi berbeda dari jumlah per produk.")
    if not all(math.isfinite(data["metrics"][k]) for k in ("wmape", "mae", "rmse")):
        raise ValueError("Galat proyeksi tidak lengkap.")
    return data


def load(entry):
    if entry.path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Berkas proyeksi harian terlalu besar.")
    return validate(json.loads(entry.path.read_text("utf8")), entry)


def store(data, entry):
    validate(data, entry)
    path = entry.path
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / "hasil.json"
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")), "utf8"
        )
        os.replace(tmp, path)
    return data


def from_panel(folder, entry, rows):
    import numpy as np

    test = json.loads((folder / "model_2025.json").read_text("utf8"))
    with (
        np.load(folder / "series.npz", allow_pickle=False) as za,
        np.load(folder / "pred_2026.npz", allow_pickle=False) as zp,
    ):
        codes = za["codes"]
        if not np.array_equal(codes, zp["KODE_NORM"]) or za["months"][-1] != "2025-12":
            raise ValueError("Periode atau urutan produk tidak sesuai.")
        actual = np.round(za["mat"][0, :, -12:], 4)
        pred = np.rint(zp["pred"]).astype(int)
        products = [
            {
                "code": str(k),
                "name": str(n) or str(k),
                "adi": float(a),
                "cv2": float(c),
                "cluster": int(group),
                "pattern": str(pt),
                "actual": observed.tolist(),
                "units": y.tolist(),
            }
            for k, n, a, c, group, pt, observed, y in zip(
                codes,
                za["names"],
                zp["ADI_JUAL"],
                zp["CV2_JUAL"],
                zp["CLUSTER_KMEANS"],
                zp["POLA_JUAL"],
                actual,
                pred,
            )
        ]
        return {
            "source": SOURCE,
            "fingerprint": entry.fingerprint,
            "year": 2026,
            "products": products,
            "rows": rows,
            "start": str(za["months"][0]),
            "observed_days": int(za["days"].sum()),
            "samples": test["pairs"],
            "metrics": test["metrics"]["CatBoost"],
            "total": int(pred.sum()),
        }


def extract(entry, folder):
    """Rekonstruksi dari anggota unggahan yang sama. Tanpa fitur stok, katalog, dan cuaca."""
    from app.core import daily_fit
    from app.core.auto_analysis import Analysis
    from app.core.auto_files import dbf_table

    db = archive.archive_path()
    with (
        closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as origin,
        closing(sqlite3.connect(folder / "kz.sqlite")) as out,
    ):
        row = origin.execute(
            "SELECT result FROM history WHERE id=? AND kind='ai' AND title=? COLLATE NOCASE "
            "AND lower(hex(fingerprint))=?",
            (entry.key, SOURCE, entry.fingerprint),
        ).fetchone()
        if not row:
            raise ValueError("Pilih kembali unggahan harian pada Ringkasan.")
        saved = json.loads(zlib.decompress(row[0]))
        files = saved["files"]
        if not files or any(
            t[1] not in {"Kasir", "Salinan identik"}
            or not re.fullmatch(r"KZ[0-9]{4,6}\.[0-9]{3}", Path(t[0]).name, re.IGNORECASE)
            for t in files
        ):
            raise ValueError(
                "Folder harus berisi berkas kasir KZ saja. Jangan sertakan ZIP atau sumber lain."
            )
        required = {t[0] for t in files if t[2] > 0}
        out.execute(
            "CREATE TABLE sales(day TEXT,code TEXT,name TEXT,sold REAL,returned REAL,"
            "tr INTEGER,rt INTEGER,amount_cents INTEGER)"
        )

        class DailyCollector(Analysis):
            def sale(self, kind, when, code, name, qty, unit, value=None):
                if kind != "Kasir":
                    raise ValueError("Hanya transaksi kasir yang dapat diproses.")
                batch.append(
                    (
                        when.isoformat(),
                        code,
                        name,
                        max(0, qty),
                        max(0, -qty),
                        int(qty > 0),
                        int(qty < 0),
                        round(value * 100) if value is not None else None,
                    )
                )

        collector = DailyCollector()
        signature = hashlib.sha256(b"ai")
        members = []
        for name, raw in archive._members(origin, entry.key):
            if name not in required:
                raise ValueError("Arsip mengandung anggota di luar sumber terpilih.")
            required.remove(name)
            batch = []
            members.append((Path(name).name.casefold(), hashlib.sha256(raw).digest()))
            collector.cash(name, *dbf_table(raw))
            out.executemany("INSERT INTO sales VALUES(?,?,?,?,?,?,?,?)", batch)
        for label, digest in sorted(members):
            signature.update(label.encode() + b"\0" + digest)
        count = sum(t[2] for t in files)
        if (
            required
            or signature.hexdigest() != entry.fingerprint
            or count != sum(t[2] for t in collector.files)
        ):
            raise ValueError(
                "Arsip tidak identik dengan unggahan. Pilih ulang folder Data Penjualan Perhari."
            )
        del collector
        out.execute("CREATE INDEX by_product ON sales(code,day)")
        out.commit()
        agg = out.execute(
            "select min(day),max(day),count(distinct day),count(distinct code),sum(tr),sum(rt),"
            "sum(sold),sum(returned) from sales"
        ).fetchone()
        if agg[1] != "2025-12-31" or agg[0] > "2021-12-31" or agg[3] != entry.items:
            raise ValueError(
                "Model 2026 memerlukan riwayat sampai 31 Desember 2025 dan data sebelum 2022."
            )
    daily_fit.matrix(folder, agg, count)
    return count


def recalculate(entry):
    from app.core import daily_fit

    with tempfile.TemporaryDirectory(dir=archive.archive_path().parent) as name:
        folder = Path(name)
        rows = extract(entry, folder)
        for year in (2025, 2026):
            daily_fit.run(folder, year)
        return store(from_panel(folder, entry, rows), entry)


def export_csv(path, rows, month=0):
    def safe(t):
        return "'" + t if t.lstrip().startswith(("=", "+", "-", "@")) else t

    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        out = csv.writer(stream, delimiter=";")
        out.writerow(
            [
                "Kode",
                "Nama barang",
                "Bulan",
                "Aktual 2025",
                "Proyeksi 2026",
                "Klaster",
                "Pola jual",
                "ADI",
                "CV²",
                "Sumber",
            ]
        )
        for p, _ in rows:
            for m in [month] if month else range(1, 13):
                out.writerow(
                    [
                        safe(p["code"]),
                        safe(p["name"]),
                        f"{m:02}",
                        p["actual"][m - 1],
                        p["units"][m - 1],
                        CLUSTERS[p["cluster"]],
                        p["pattern"],
                        round(p["adi"], 4),
                        round(p["cv2"], 4),
                        SOURCE,
                    ]
                )


def check_folder(path):
    """Tolak sumber tambahan sebelum importer membuka data atau menulis ke profil."""
    from zipfile import is_zipfile

    from app.core.auto_files import candidate

    def linked(p):
        return p.is_symlink() or getattr(p, "is_junction", lambda: False)()

    if linked(path):
        raise ValueError("Pilih folder asli, bukan tautan.")
    root = path.resolve(strict=True)
    found = False
    for p in path.rglob("*"):
        if linked(p) or not p.resolve().is_relative_to(root):
            raise ValueError("Tautan ke luar folder tidak diizinkan.")
        if not p.is_file() or not candidate(p):
            continue
        if not re.fullmatch(r"KZ[0-9]{4,6}\.[0-9]{3}", p.name, re.IGNORECASE):
            raise ValueError(f"{p.name} bukan berkas KZ. Pisahkan berkas lain dari folder harian.")
        if is_zipfile(p):
            raise ValueError("ZIP tidak diizinkan dalam folder harian.")
        found = True
    if not found:
        raise ValueError("Tidak ada berkas kasir KZ dalam folder harian.")
