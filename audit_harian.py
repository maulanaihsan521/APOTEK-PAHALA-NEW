"""Reproduksi pengujian 2024–2025 dan proyeksi 2026 dari satu folder KZ.

Contoh penggunaan ada di MODEL_BULANAN.md. Tidak membaca profil pengguna.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path


def sumber(folder: Path) -> list[tuple[str, str, int]]:
    """Validasi isi dan buat inventaris tanpa mengikuti tautan ke folder lain."""
    from app.core import daily

    if folder.name.casefold() != daily.SOURCE.casefold() or not folder.is_dir():
        raise ValueError(f"Pilih satu folder bernama {daily.SOURCE}.")
    daily.check_folder(folder)
    items = []
    for path in sorted(folder.rglob("*")):
        if path.is_dir():
            continue
        if not re.fullmatch(r"KZ[0-9]{4,6}\.[0-9]{3}", path.name, re.IGNORECASE):
            raise ValueError(f"Ada berkas selain KZ di dalam folder ({path.name}).")
        if not path.resolve().is_relative_to(folder.resolve()) or not path.is_file():
            raise ValueError("Jalur di luar folder.")
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        items.append((path.relative_to(folder).as_posix(), digest, path.stat().st_size))
    return items


def rekonsiliasi(work: Path) -> dict:
    with closing(
        sqlite3.connect((work / "kz.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as data:
        days = {
            date.fromisoformat(t)
            for (t,) in data.execute("select distinct day from sales")
        }
        start, end = min(days), max(days)
        absent = [
            day.isoformat()
            for i in range((end - start).days + 1)
            if (day := start + timedelta(days=i)) not in days
        ]
        yearly = data.execute("""
            SELECT substr(day,1,4), count(distinct day), count(distinct code),
                   sum(tr), sum(rt), round(sum(sold-returned),4),
                   CASE WHEN count(amount_cents)=count(*) THEN sum(amount_cents)/100.0 END
            FROM sales GROUP BY 1 ORDER BY 1""").fetchall()
    return {
        "mulai": start.isoformat(),
        "akhir": end.isoformat(),
        "hari": len(days),
        "tanpa_transaksi_sah": absent,
        "tahunan": [
            dict(
                zip(
                    (
                        "tahun",
                        "hari",
                        "kode",
                        "transaksi_TR",
                        "transaksi_RT",
                        "unit_bersih",
                        "nilai_kasir",
                    ),
                    t,
                )
            )
            for t in yearly
        ],
    }


def buat_audit(folder: Path, output: Path, work: Path, periksa_saja: bool) -> None:
    from app.core import archive, daily, daily_fit

    if output.exists() or output.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Gunakan lokasi baru di luar folder sumber untuk hasil audit.")
    if not archive.archive_path().resolve().is_relative_to(work.resolve()):
        raise RuntimeError("Proses dibatalkan agar profil aplikasi tidak berubah.")
    print("Memeriksa folder dan menghitung sidik berkas.", flush=True)
    manifest = sumber(folder)
    print("Membaca arsip kasir di profil sementara.", flush=True)
    result, key = archive.process("ai", [folder])
    if not key or len(result["files"]) != len(manifest):
        raise ValueError("Periksa kelengkapan berkas KZ serta transaksi yang sah.")
    entry = daily.selected(f"ai:{key}")
    if not entry:
        raise ValueError("Unggahan tunggal belum tersedia.")
    rows = daily.extract(entry, work)
    summary = rekonsiliasi(work)
    summary.update(
        sumber=daily.SOURCE,
        berkas=len(manifest),
        baris=rows,
        kode=entry.items,
        duplikat_baris=sum(t[4] for t in result["files"]),
        simulasi_mingguan=sum("pred" in t for t in result["items"]),
    )
    if manifest != sumber(folder):
        raise ValueError(
            "Isi folder berubah selama pemeriksaan. Ulangi setelah ekspor kasir selesai."
        )
    if not periksa_saja:
        for year in (2024, 2025, 2026):
            print(f"Menghitung tahun {year}.", flush=True)
            daily_fit.run(work, year)
        data = daily.validate(daily.from_panel(work, entry, rows), entry)
    # Salin hanya keluaran yang diperlukan setelah seluruh tahap berhasil.
    output.mkdir(parents=True, exist_ok=False)
    with (output / "daftar_berkas.tsv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(("Lokasi relatif", "SHA-256", "Bita"))
        for label, digest, size in manifest:
            if label.lstrip().startswith(("=", "-", "+", "@")):
                label = "'" + label
            w.writerow((label, digest, size))
    (output / "ringkasan.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf8"
    )
    if not periksa_saja:
        for year in (2024, 2025, 2026):
            path = work / f"model_{year}.json"
            (output / path.name).write_bytes(path.read_bytes())
        products = sorted(data["products"], key=lambda t: -sum(t["units"]))
        daily.export_csv(output / "proyeksi_2026.csv", ((p, 0) for p in products))
    print(f"Selesai. Hasil lokal di {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Folder Data Penjualan Perhari")
    parser.add_argument("hasil", type=Path, help="Folder hasil baru di luar sumber")
    parser.add_argument(
        "--periksa-saja",
        action="store_true",
        help="Audit berkas tanpa melatih CatBoost",
    )
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent / "desktop"))
    for variable in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ[variable] = "1"
    with tempfile.TemporaryDirectory(prefix="audit-kz-") as stage:
        os.environ["APOTEK_STORAGE_DIR"] = stage
        os.environ["APOTEK_DESKTOP_INI"] = str(Path(stage) / "audit.ini")
        try:
            buat_audit(args.folder, args.hasil, Path(stage), args.periksa_saja)
        except (ValueError, OSError, sqlite3.Error) as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
