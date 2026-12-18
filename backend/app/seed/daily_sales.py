"""Importer transaksi kasir harian Apotek Pahala.

Arsip sumber berupa ZIP berisi berkas DBF (dBase III) per hari dari
sistem kasir, misalnya ``KZ311225.001`` dan ``KZ311225.101`` untuk
tanggal yang sama. Setiap berkas berisi baris transaksi dengan status:

- ``TR`` : baris penjualan (item transaksi).
- ``RT`` : retur penjualan; kuantitas dan nilai dikurangkan (net).
- ``VD``/``BT`` : transaksi void/batal; dikeluarkan.
- ``BY``/``HL``/``RC``/kosong/lainnya : pembayaran, hold, recall, dan
  baris non-penjualan; dikeluarkan.

Berkas dengan nama ganjil (token empat digit, misalnya ``KZ0118.001``)
ternyata ekspor ganda dari satu tanggal harian yang sama. Karena itu
impor memakai tanggal internal ``TR_DATE`` (bukan nama berkas) dan
menghapus baris duplikat global berdasarkan kunci transaksi:
``(TR_DATE, TR_TIME, TR_OPER, TR_ECRN, TR_URUT, TR_CODE, TR_QTTY,
TR_JUML, TR_NFAKTUR)``. Duplikat yang bersebelahan dalam satu berkas
maupun salinan lintas-berkas hanya dihitung sekali (pertama menang).

Agregasi dilakukan per kode obat per hari. Pemodelan permintaan tetap
mingguan (pekan Senin) dan dibangun dari total harian tersebut.
"""
from __future__ import annotations

import hashlib
import re
import struct
import zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Iterator


WANTED_FIELDS = (
    "TR_URUT", "TR_CODE", "TR_QTTY", "TR_JUML", "TR_DATE", "TR_TIME",
    "TR_OPER", "TR_ECRN", "TR_STAT", "TR_HJL", "TR_HBL", "TR_DESC",
    "TR_SATUAN", "TR_NFAKTUR",
)
_SUFFIX_ORDER = {"001": 0, "101": 1, "201": 2, "002": 3, "102": 4, "202": 5}


def parse_qty(raw: str | None) -> float | None:
    """Parse kuantitas DBF; spasi internal dibuang (mis. ``'0  10'`` -> 10)."""
    text = re.sub(r"\s+", "", raw or "")
    if not text:
        return None
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def parse_date8(raw: str | None) -> date | None:
    """Parse tanggal DBF format ``YYYYMMDD``; nilai lain dianggap tidak valid."""
    text = re.sub(r"\s+", "", raw or "")
    if len(text) != 8 or not text.isdigit():
        return None
    try:
        return date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        return None


def parse_dbf_header(raw: bytes) -> tuple[int, int, int, dict[str, tuple[int, int]]]:
    """Baca header DBF III, kembalikan (jumlah record, header len, record len, offset field)."""
    if len(raw) < 32:
        raise ValueError("Berkas DBF terlalu pendek.")
    count = struct.unpack("<I", raw[4:8])[0]
    header_len, record_len = struct.unpack("<HH", raw[8:12])
    wanted = set(WANTED_FIELDS)
    offsets: dict[str, tuple[int, int]] = {}
    pos = 32
    offset = 1
    while pos < header_len and pos + 32 <= len(raw) and raw[pos] != 0x0D:
        chunk = raw[pos:pos + 32]
        name = chunk[:11].split(b"\x00")[0].decode("latin1")
        length = chunk[16]
        if name in wanted:
            offsets[name] = (offset, length)
        offset += length
        pos += 32
    return count, header_len, record_len, offsets


def iter_dbf_rows(raw: bytes) -> Iterator[dict[str, str]]:
    """Hasilkan baris DBF (field yang diperlukan), melewati record terhapus."""
    count, header_len, record_len, offsets = parse_dbf_header(raw)
    for index in range(count):
        start = header_len + index * record_len
        record = raw[start:start + record_len]
        if len(record) < record_len or record[:1] == b"*":
            continue
        yield {
            name: record[off:off + length].decode("cp1252", "replace").strip()
            for name, (off, length) in offsets.items()
        }


def _zip_sort_key(name: str) -> tuple[int, int, str]:
    base = Path(name).name
    match = re.match(r"KZ\d{6}\.(\d{3})$", base)
    if match:
        return (0, _SUFFIX_ORDER.get(match.group(1), 9), base)
    return (1, 9, base)


def iter_zip_rows(zf: zipfile.ZipFile) -> Iterator[tuple[str, int, dict[str, str]]]:
    """Iterasi baris semua berkas DBF dalam ZIP dengan urutan deterministik."""
    names = sorted(
        (n for n in zf.namelist() if not n.endswith("/")),
        key=_zip_sort_key,
    )
    for name in names:
        try:
            raw = zf.read(name)
            rows = list(iter_dbf_rows(raw))
        except Exception:  # noqa: BLE001 - berkas rusak dilewati
            continue
        for index, values in enumerate(rows):
            yield name, index, values


def _money(raw: str | None) -> float:
    value = parse_qty(raw)
    return value if value is not None and value > 0 else 0.0


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def aggregate_daily_sales(
    rows: Iterable[tuple[str, int, dict[str, str]]],
    target_codes: Iterable[str],
) -> dict[str, Any]:
    """Agregasikan baris kasir menjadi total harian per obat (kode target)."""
    targets = {str(code).strip() for code in target_codes}
    daily: dict[str, dict[date, dict[str, float]]] = {
        code: defaultdict(lambda: {"quantity": 0.0, "revenue": 0.0, "cost": 0.0})
        for code in targets
    }
    descriptions: dict[str, Counter] = defaultdict(Counter)
    sell_samples: dict[str, list[tuple[date, float]]] = defaultdict(list)
    cost_samples: dict[str, list[tuple[date, float]]] = defaultdict(list)
    by_status_qty: dict[str, Counter] = defaultdict(Counter)
    seen: set[bytes] = set()
    quality: Counter = Counter()
    first_date: date | None = None
    last_date: date | None = None

    for _source, _index, values in rows:
        quality["rows_seen"] += 1
        stat = (values.get("TR_STAT") or "").strip().upper()
        quality[f"status_{stat or 'KOSONG'}"] += 1
        code = (values.get("TR_CODE") or "").strip()
        if stat not in ("TR", "RT"):
            quality["excluded_status_rows"] += 1
            if code in targets:
                qty = parse_qty(values.get("TR_QTTY"))
                if qty is not None and qty > 0:
                    by_status_qty[code][stat or "KOSONG"] += qty
            continue
        if code not in targets:
            quality["non_target_rows"] += 1
            continue
        sale_date = parse_date8(values.get("TR_DATE"))
        if sale_date is None:
            quality["invalid_date_rows"] += 1
            continue
        qty = parse_qty(values.get("TR_QTTY"))
        if qty is None or qty <= 0:
            quality["bad_qty_rows"] += 1
            continue
        key = (
            stat,
            values.get("TR_DATE", ""), values.get("TR_TIME", ""),
            values.get("TR_OPER", ""), values.get("TR_ECRN", ""),
            values.get("TR_URUT", ""), code, values.get("TR_QTTY", ""),
            values.get("TR_JUML", ""), values.get("TR_NFAKTUR", ""),
        )
        digest = hashlib.blake2b(repr(key).encode("utf-8"), digest_size=16).digest()
        if digest in seen:
            quality["duplicate_rows_dropped"] += 1
            by_status_qty[code]["DUPLICATE"] += qty
            continue
        seen.add(digest)
        sign = 1.0 if stat == "TR" else -1.0
        bucket = daily[code][sale_date]
        bucket["quantity"] += sign * qty
        bucket["revenue"] += sign * _money(values.get("TR_JUML"))
        unit_cost = _money(values.get("TR_HBL"))
        bucket["cost"] += sign * unit_cost * qty
        quality[f"{'tr' if stat == 'TR' else 'rt'}_accepted_rows"] += 1
        by_status_qty[code][stat] += sign * qty
        if first_date is None or sale_date < first_date:
            first_date = sale_date
        if last_date is None or sale_date > last_date:
            last_date = sale_date
        if stat == "TR":
            desc = (values.get("TR_DESC") or "").strip()
            if desc:
                descriptions[code][desc] += 1
            sell = _money(values.get("TR_HJL"))
            if sell > 0:
                sell_samples[code].append((sale_date, sell))
            if unit_cost > 0:
                cost_samples[code].append((sale_date, unit_cost))

    prices: dict[str, dict[str, float | None]] = {}
    for code in targets:
        sells = sell_samples.get(code, [])
        costs = cost_samples.get(code, [])
        max_sell_date = max((d for d, _ in sells), default=None)
        max_cost_date = max((d for d, _ in costs), default=None)
        recent_sells = [
            v for d, v in sells
            if max_sell_date is not None and (max_sell_date - d).days <= 365
        ]
        recent_costs = [
            v for d, v in costs
            if max_cost_date is not None and (max_cost_date - d).days <= 365
        ]
        prices[code] = {
            "sell_median_recent": _median(recent_sells),
            "cost_median_recent": _median(recent_costs),
            "sell_last": _median([v for d, v in sells if d == max_sell_date]) if sells else None,
            "cost_last": _median([v for d, v in costs if d == max_cost_date]) if costs else None,
        }

    quality["first_date"] = first_date.isoformat() if first_date else None
    quality["last_date"] = last_date.isoformat() if last_date else None
    return {
        "daily": {code: dict(days) for code, days in daily.items()},
        "descriptions": {code: dict(counter) for code, counter in descriptions.items()},
        "prices": prices,
        "by_status_qty": {code: dict(counter) for code, counter in by_status_qty.items()},
        "quality": dict(quality),
    }


def load_daily_sales(zip_path: Path, target_codes: Iterable[str]) -> dict[str, Any]:
    """Muat ZIP kasir dan agregasikan; urutan berkas deterministik."""
    with zipfile.ZipFile(zip_path) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        result = aggregate_daily_sales(iter_zip_rows(zf), target_codes)
    result["quality"]["files"] = len(names)
    result["quality"]["zip_name"] = Path(zip_path).name
    return result


def weekly_from_daily(daily_qty: dict[date, float]) -> pd.Series:
    """Jumlahkan kuantitas harian menjadi pekan Senin-Minggu (indeks Senin)."""
    import pandas as pd
    if not daily_qty:
        return pd.Series(dtype=float, name="week")
    series = pd.Series(daily_qty).sort_index()
    series.index = pd.to_datetime(series.index)
    weekly = series.resample("W-MON", label="left", closed="left").sum()
    full_index = pd.date_range(weekly.index.min(), weekly.index.max(), freq="7D")
    weekly = weekly.reindex(full_index, fill_value=0.0)
    weekly.index.name = "week"
    return weekly
