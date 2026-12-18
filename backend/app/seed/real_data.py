"""Importer data aktual Apotek Pahala.

Sumber utama permintaan saat ini adalah transaksi kasir harian
(arsip ZIP ``KZ*.DBF``; lihat ``app.seed.daily_sales``). Penjualan
diagregasikan per obat per hari, lalu per pekan Senin untuk pemodelan.
Stok terakhir, harga jual, dan harga pokok master obat tetap diambil
dari observasi stok opname terakhir (``ST*.DBF``) bila tersedia.

Bila ZIP kasir tidak ditemukan, impor memakai jalur lama: estimasi
permintaan mingguan dari perubahan stok opname ditambah pembelian
bersih (``BL*.DBF``), dialokasikan merata ke hari interval, sebagai
fallback yang transparan (bukan transaksi kasir).

Cuaca historis memakai ``datasets/cuaca_banjarnegara_harian.csv``
(Open-Meteo ERA5, koordinat Krandegan, Banjarnegara).

Perintah:
    python -m app.seed.real_data --reset
    python -m app.seed.real_data --reset --skip-train
    python -m app.seed.real_data --export-only
    python -m app.seed.real_data --export-only --daily-zip <path.zip>
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import os
import secrets
import struct
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import (
    APP_VERSION,
    DATASET_DIR,
    DEFAULT_MODEL_SETTINGS,
    DEFAULT_PROCUREMENT_SETTINGS,
    ROOT_DIR,
    STORAGE_DIR,
)
from app.core.security import hash_password
from app.database.database import Base, SessionLocal, engine, ensure_schema
from app.ml.service import run_prediction
from app.models.models import (
    ActivityLog,
    ApplicationSetting,
    Inventory,
    InventoryMovement,
    Medicine,
    Notification,
    Role,
    Sale,
    User,
    WeatherData,
)
from app.services.activity_service import log_activity, notify
from app.services.demand_stats import recompute_demand_stats
from app.services.procurement_service import create_recommendation
from app.seed.daily_sales import load_daily_sales, weekly_from_daily
from app.services.settings_service import set_json

REAL_LABEL = "AKTUAL"
START_DATE = date(2022, 1, 1)
# Sejak iterasi 1 tidak ada kata sandi bawaan ter-hardcode. Akun awal
# di-seed dari environment variable; bila kata sandi env kosong, kata
# sandi acak dibuat dan hanya ditampilkan sekali di log lokal saat seed.

SOURCE_DIR = Path(os.getenv("APOTEK_SOURCE_DIR", ROOT_DIR / "DATA APOTEK PAHALA"))
CACHE_DIR = STORAGE_DIR / "source_cache"
REAL_DATASET_DIR = DATASET_DIR / "real"
WEATHER_BASE = DATASET_DIR / "cuaca_banjarnegara_harian.csv"
WEATHER_LOCATION = {
    "name": "Banjarnegara",
    "latitude": -7.3956,
    "longitude": 109.6983,
    "source": "Open-Meteo ERA5",
}
WEATHER_LOCATION_BANDUNG = {
    "name": "Bandung",
    "latitude": -6.9175,
    "longitude": 107.6191,
    "source": "NASA POWER MERRA-2",
}


def resolve_weather_base(explicit: Path | str | None = None) -> tuple[Path, dict]:
    """Pilih berkas cuaca dasar; utamakan Banjarnegara, lalu Bandung lama."""
    candidates: list[tuple[Path, dict]] = []
    if explicit:
        path = Path(explicit)
        location = WEATHER_LOCATION_BANDUNG if "bandung" in path.name.lower() else WEATHER_LOCATION
        candidates.append((path, location))
    candidates.append((WEATHER_BASE, WEATHER_LOCATION))
    candidates.append((DATASET_DIR / "cuaca_bandung_harian.csv", WEATHER_LOCATION_BANDUNG))
    for path, location in candidates:
        if path.exists():
            return path, location
    raise FileNotFoundError(
        "Cuaca belum tersedia. Jalankan scripts/fetch_weather.py terlebih dahulu."
    )


def find_daily_sales_zip() -> Path | None:
    """Temukan ZIP transaksi kasir harian dari env, root proyek, atau Downloads."""
    env_value = os.getenv("APOTEK_DAILY_SALES_ZIP", "").strip()
    if env_value:
        path = Path(env_value)
        if not path.exists():
            raise FileNotFoundError(f"ZIP penjualan harian tidak ditemukan: {path}")
        return path
    candidates = [
        ROOT_DIR / "Data Penjualan Perhari.zip",
        Path.home() / "Downloads" / "Data Penjualan Perhari.zip",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None

# Enam obat prioritas yang diminta pengguna + 14 obat volume tertinggi dengan
# data stok memadai. Nama prioritas memakai penulisan yang diminta pengguna;
# nama asli dari DBF disimpan pada metadata.
MEDICINE_SPECS = [
    {"code": "40100", "name": "AMLODIPINE 5MG 30'S", "category": "Kardiovaskular", "unit": "Tablet", "priority": True},
    {"code": "2640", "name": "VOLTADEX 50MG 50'S", "category": "Analgesik & Antiinflamasi", "unit": "Tablet", "priority": True},
    {"code": "695", "name": "DEXTEEM PLUS 100'S", "category": "Vitamin & Suplemen", "unit": "Tablet", "priority": True},
    {"code": "4576", "name": "AMLODIPINE 10MG 30'S", "category": "Kardiovaskular", "unit": "Tablet", "priority": True},
    {"code": "7059", "name": "METFORMIN 500MG", "category": "Antidiabetes", "unit": "Tablet", "priority": True},
    {"code": "2970", "name": "METHYLPREDNISOLON 4MG", "category": "Kortikosteroid", "unit": "Tablet", "priority": True},
    {"code": "1722", "name": "NEURALGIN RX KAPLET 100'S", "category": "Analgesik & Antiinflamasi", "unit": "Kapsul", "priority": False},
    {"code": "1885", "name": "PARACETAMOL 500MG 100'S", "category": "Analgesik & Antiinflamasi", "unit": "Tablet", "priority": False},
    {"code": "1264", "name": "KALMETHASONE 200'S", "category": "Kortikosteroid", "unit": "Tablet", "priority": False},
    {"code": "7079", "name": "CETIRIZINE TAB 10MG", "category": "Antihistamin", "unit": "Tablet", "priority": False},
    {"code": "2110", "name": "RENADINAC 50 100'S", "category": "Analgesik & Antiinflamasi", "unit": "Tablet", "priority": False},
    {"code": "8908", "name": "LICODEXON 0.5MG 200'S", "category": "Kortikosteroid", "unit": "Tablet", "priority": False},
    {"code": "22", "name": "TEOSAL", "category": "Saluran Pernapasan", "unit": "Tablet", "priority": False},
    {"code": "8001", "name": "DEXAHARSEN 0.5 200'S", "category": "Kortikosteroid", "unit": "Tablet", "priority": False},
    {"code": "73", "name": "ALLOPURINOL 100MG 100'S", "category": "Asam Urat", "unit": "Tablet", "priority": False},
    {"code": "3343", "name": "SIMVASTATIN 10MG", "category": "Kardiovaskular", "unit": "Tablet", "priority": False},
    {"code": "1705", "name": "NEO RHEUMACYL 20'S", "category": "Analgesik & Antiinflamasi", "unit": "Tablet", "priority": False},
    {"code": "2044", "name": "PROMAG TAB 4X30 TAB", "category": "Saluran Cerna", "unit": "Tablet", "priority": False},
    {"code": "1985", "name": "NA.DIKLOFENAK 50MG 50'S", "category": "Analgesik & Antiinflamasi", "unit": "Tablet", "priority": False},
    {"code": "2195", "name": "SANMOL TAB 100'S", "category": "Analgesik & Antiinflamasi", "unit": "Tablet", "priority": False},
]


# ---------------------------------------------------------------------------
# Pembacaan DBF dan cache
# ---------------------------------------------------------------------------

def read_dbf(path: Path) -> list[dict[str, str]]:
    """Membaca file DBF (dBase III/IV) tanpa dependensi eksternal."""
    raw = path.read_bytes()
    count = struct.unpack("<I", raw[4:8])[0]
    header_len, record_len = struct.unpack("<HH", raw[8:12])
    fields: list[tuple[str, int]] = []
    pos = 32
    while pos < header_len and raw[pos] != 0x0D:
        chunk = raw[pos:pos + 32]
        name = chunk[:11].split(b"\x00")[0].decode("latin1")
        fields.append((name, chunk[16]))
        pos += 32
    rows: list[dict[str, str]] = []
    for index in range(count):
        record = raw[header_len + index * record_len:header_len + (index + 1) * record_len]
        if not record or record[:1] == b"*":
            continue
        offset = 1
        values: dict[str, str] = {}
        for name, length in fields:
            values[name] = record[offset:offset + length].decode("cp1252", "replace").strip()
            offset += length
        rows.append(values)
    return rows


def dbf_date(path: Path) -> date | None:
    token = path.stem[2:]
    try:
        if len(token) == 4:  # BLMMYY -> awal bulan
            return date(2000 + int(token[2:4]), int(token[0:2]), 1)
        if len(token) == 6:  # DDMMYY
            return date(2000 + int(token[4:6]), int(token[2:4]), int(token[0:2]))
    except ValueError:
        return None
    return None


def number(value: str | None) -> float:
    try:
        return float((value or "0").replace(",", "."))
    except ValueError:
        return 0.0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Format cache sumber sejak iterasi 2: JSON tervalidasi. Cache lama
# berformat biner serialisasi objek Python TIDAK PERNAH dimuat lagi karena
# berkas cache yang ditukar pihak lain dapat mengeksekusi kode saat dimuat;
# berkas lama diabaikan dan boleh dihapus manual oleh tim.
CACHE_FORMAT = "apotek-source-cache-v1"
_CACHE_KINDS = ("ST", "BL")


def _read_json_cache(cache_file: Path, kind: str) -> list[tuple[date, dict[str, str]]] | None:
    """Baca cache JSON; kembalikan None bila rusak/tidak sesuai format."""
    try:
        payload = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("format") != CACHE_FORMAT or payload.get("kind") != kind:
        return None
    raw_rows = payload.get("rows")
    if not isinstance(raw_rows, list):
        return None
    rows: list[tuple[date, dict[str, str]]] = []
    for item in raw_rows:
        if not (isinstance(item, list) and len(item) == 2):
            return None
        day_text, row = item
        if not isinstance(day_text, str) or not isinstance(row, dict):
            return None
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in row.items()):
            return None
        try:
            day = date.fromisoformat(day_text)
        except ValueError:
            return None
        rows.append((day, dict(row)))
    return rows


def _write_json_cache(
    cache_file: Path, kind: str, rows: list[tuple[date, dict[str, str]]]
) -> None:
    payload = {
        "format": CACHE_FORMAT,
        "kind": kind,
        "rows": [[day.isoformat(), row] for day, row in rows],
    }
    tmp_file = cache_file.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp_file.replace(cache_file)


def load_source_rows(kind: str, refresh: bool = False) -> list[tuple[date, dict[str, str]]]:
    """Muat baris ST/BL dari cache JSON, atau baca seluruh DBF bila perlu."""
    if kind not in _CACHE_KINDS:
        raise ValueError(f"Jenis sumber tidak dikenal: {kind}")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{kind}.json"
    if cache_file.exists() and not refresh:
        cached = _read_json_cache(cache_file, kind)
        if cached is not None:
            return cached
        print(f"  Cache {cache_file.name} rusak/format lama; membaca ulang DBF.")
    if not SOURCE_DIR.exists():
        raise FileNotFoundError(f"Folder sumber tidak ditemukan: {SOURCE_DIR}")
    rows: list[tuple[date, dict[str, str]]] = []
    files = sorted(SOURCE_DIR.glob(f"{kind}*.DBF"))
    for index, path in enumerate(files, start=1):
        day = dbf_date(path)
        if day is None:
            continue
        for row in read_dbf(path):
            rows.append((day, row))
        if index % 200 == 0:
            print(f"  {kind}: {index}/{len(files)} file")
    _write_json_cache(cache_file, kind, rows)
    return rows


# ---------------------------------------------------------------------------
# Derivasi permintaan mingguan
# ---------------------------------------------------------------------------

def aggregate_observations(st_rows: list[tuple[date, dict[str, str]]]) -> dict[str, dict[date, dict]]:
    observations: dict[str, dict[date, dict]] = defaultdict(dict)
    for day, row in st_rows:
        if day < START_DATE:
            continue
        code = row.get("ST_KODEBR", "").strip()
        if not code:
            continue
        target = observations[code].setdefault(day, {
            "pc": 0.0,
            "physical": 0.0,
            "price": 0.0,
            "prices": [],
            "costs": [],
            "names": Counter(),
            "rows": 0,
        })
        target["pc"] += number(row.get("ST_PC"))
        target["physical"] += number(row.get("ST_PHISIC"))
        target["rows"] += 1
        name = row.get("ST_NAMABRG", "").strip()
        if name:
            target["names"][name] += 1
        price = number(row.get("ST_PRICE"))
        if price > 0:
            target["price"] = price
            target["prices"].append(price)
        cost = number(row.get("ST_COST"))
        if cost > 0:
            target["costs"].append(cost)
    return observations


def aggregate_purchases(bl_rows: list[tuple[date, dict[str, str]]]) -> dict[str, dict[date, float]]:
    purchases: dict[str, dict[date, float]] = defaultdict(lambda: defaultdict(float))
    for day, row in bl_rows:
        if day < START_DATE:
            continue
        code = row.get("BL_KODEBR", "").strip()
        if code:
            purchases[code][day] += number(row.get("BL_JML"))
    return purchases


def derive_weekly(
    code: str,
    observations: dict[str, dict[date, dict]],
    purchases: dict[str, dict[date, float]],
) -> tuple[pd.Series | None, dict]:
    """Hitung deret permintaan mingguan dari interval stok opname.

    Nilai negatif (biasanya koreksi stok) dicoba dengan stok fisik. Bila tetap
    negatif, interval dianggap hilang dan minggu yang tidak tercakup penuh
    diinterpolasi. Untuk obat bervolume tinggi, minggu bernilai nol yang
    tersisa juga diinterpolasi karena bukan permintaan riil.
    """
    import pandas as pd
    records = sorted(observations.get(code, {}).items())
    stats = {
        "observations": len(records),
        "negative_intervals": 0,
        "sum_negative": 0.0,
        "max_gap_days": 0,
        "first_date": records[0][0] if records else None,
        "last_date": records[-1][0] if records else None,
        "last_stock": 0.0,
        "last_system": 0.0,
        "last_price": 0.0,
        "last_cost": 0.0,
        "last_name": "",
        "coverage_days": 0,
    }
    if len(records) < 2:
        return None, stats

    latest = records[-1][1]
    stats["last_stock"] = latest["physical"]
    stats["last_system"] = latest["pc"]
    prices = sorted(latest.get("prices", []))
    stats["last_price"] = prices[len(prices) // 2] if prices else latest["price"]
    costs = sorted(latest.get("costs", []))
    stats["last_cost"] = costs[len(costs) // 2] if costs else 0.0
    stats["last_name"] = latest["names"].most_common(1)[0][0] if latest["names"] else ""
    if stats["last_price"] <= 0:
        for _, value in reversed(records):
            if value["price"] > 0:
                stats["last_price"] = value["price"]
                break
    if stats["last_cost"] <= 0:
        for _, value in reversed(records):
            values = sorted(value.get("costs", []))
            if values:
                stats["last_cost"] = values[len(values) // 2]
                break
    if not stats["last_name"]:
        for _, value in reversed(records):
            if value["names"]:
                stats["last_name"] = value["names"].most_common(1)[0][0]
                break

    purchase_map = purchases.get(code, {})
    purchase_days = sorted(purchase_map)
    prefix = [0.0]
    for day in purchase_days:
        prefix.append(prefix[-1] + purchase_map[day])

    def bought_between(start: date, end: date) -> float:
        left = bisect.bisect_right(purchase_days, start)
        right = bisect.bisect_right(purchase_days, end)
        return prefix[right] - prefix[left]

    daily: dict[date, float] = {}
    covered: set[date] = set()
    for (d1, v1), (d2, v2) in zip(records, records[1:]):
        span = (d2 - d1).days
        if span <= 0:
            continue
        stats["max_gap_days"] = max(stats["max_gap_days"], span)
        bought = bought_between(d1, d2)
        demand = v1["pc"] + bought - v2["pc"]
        if demand < 0:
            demand = v1["physical"] + bought - v2["physical"]
        if demand < 0:
            stats["negative_intervals"] += 1
            stats["sum_negative"] += demand
            continue
        rate = demand / span
        for offset in range(1, span + 1):
            day = d1 + timedelta(days=offset)
            daily[day] = rate
            covered.add(day)

    if not daily:
        return None, stats
    stats["coverage_days"] = len(covered)

    series = pd.Series(daily).sort_index()
    series.index = pd.to_datetime(series.index)
    weekly_sum = series.resample("W-MON", label="left", closed="left").sum()
    coverage = (
        pd.Series(1, index=pd.DatetimeIndex(sorted(covered)))
        .resample("W-MON", label="left", closed="left")
        .sum()
    )
    weekly = weekly_sum[coverage >= 7]
    if weekly.empty:
        return None, stats
    full_index = pd.date_range(weekly.index.min(), weekly.index.max(), freq="7D")
    weekly = weekly.reindex(full_index).interpolate(limit_direction="both")
    if float(weekly.median()) > 20:
        weekly = weekly.mask(weekly <= 0).interpolate(limit_direction="both")
    weekly = weekly.clip(lower=0).round().astype(int)
    weekly.index.name = "week"
    return weekly, stats


def build_dataset(weather_csv: Path | None = None) -> dict:
    import pandas as pd
    weather_path, weather_location = resolve_weather_base(weather_csv)
    weather_source_label = (
        f"{weather_location['source']} ({weather_location['name']}, "
        f"{weather_location['latitude']}, {weather_location['longitude']})"
    )
    print("[1/5] Membaca file stok dan pembelian (master & stok awal) ...")
    st_rows = load_source_rows("ST")
    bl_rows = load_source_rows("BL")
    print(f"      ST {len(st_rows):,} baris, BL {len(bl_rows):,} baris")
    observations = aggregate_observations(st_rows)
    purchases = aggregate_purchases(bl_rows)

    codes = [spec["code"] for spec in MEDICINE_SPECS]
    daily_zip = find_daily_sales_zip()
    daily_agg: dict | None = None
    if daily_zip is not None:
        print(f"[2/5] Membaca transaksi kasir harian: {daily_zip.name} ...")
        daily_agg = load_daily_sales(daily_zip, codes)
        quality = daily_agg["quality"]
        print(
            f"      {quality.get('files', 0):,} berkas, "
            f"{quality.get('rows_seen', 0):,} baris terbaca, "
            f"duplikat dibuang {quality.get('duplicate_rows_dropped', 0):,}."
        )
    else:
        print("[2/5] ZIP kasir harian tidak ditemukan; memakai jalur estimasi opname.")

    print("[3/5] Menyusun deret mingguan (Senin) ...")
    medicine_rows: list[dict] = []
    weekly_rows: list[dict] = []
    daily_rows: list[dict] = []
    details: list[dict] = []
    for spec in MEDICINE_SPECS:
        code = spec["code"]
        opname_weekly, stats = derive_weekly(code, observations, purchases)
        status_qty = (daily_agg or {}).get("by_status_qty", {}).get(code, {})
        if daily_agg is not None:
            daily_map = daily_agg["daily"].get(code, {})
            qty_by_date = {day: bucket["quantity"] for day, bucket in daily_map.items()}
            weekly_raw = weekly_from_daily(qty_by_date)
            if weekly_raw.empty or len(weekly_raw) < 120:
                raise ValueError(f"Data harian {spec['name']} ({code}) tidak cukup: {len(weekly_raw)} pekan")
            negative_weeks = int((weekly_raw < 0).sum())
            weekly = weekly_raw.clip(lower=0).round().astype(int)
            daily_prices = daily_agg["prices"].get(code, {})
            price = int(round(stats["last_price"] or daily_prices.get("sell_last") or daily_prices.get("sell_median_recent") or 0))
            if price <= 0:
                raise ValueError(f"Harga {spec['name']} tidak ditemukan")
            cost = int(round(
                stats["last_cost"]
                or daily_prices.get("cost_last")
                or daily_prices.get("cost_median_recent")
                or price
            ))
            for day in sorted(daily_map):
                bucket = daily_map[day]
                qty_float = float(bucket["quantity"])
                if qty_float <= 0:
                    continue
                qty_int = int(round(qty_float))
                if qty_int <= 0:
                    continue
                unit_price = round(float(bucket["revenue"]) / qty_float, 2) if qty_float > 0 else float(price)
                daily_rows.append({
                    "date": day.isoformat(),
                    "medicine_code": code,
                    "quantity": qty_int,
                    "unit_price": unit_price,
                    "total_price": round(float(bucket["revenue"]), 2),
                })
            sale_days_sorted = sorted(day for day, bucket in daily_map.items() if bucket["quantity"] > 0)
            max_gap = 0
            for prev_day, curr_day in zip(sale_days_sorted, sale_days_sorted[1:]):
                max_gap = max(max_gap, (curr_day - prev_day).days)
            first_sale = sale_days_sorted[0].isoformat() if sale_days_sorted else ""
            last_sale = sale_days_sorted[-1].isoformat() if sale_days_sorted else ""
        else:
            weekly = opname_weekly
            if weekly is None or len(weekly) < 120:
                raise ValueError(f"Data {spec['name']} ({code}) tidak cukup: {len(weekly) if weekly is not None else 0} pekan")
            negative_weeks = 0
            price = int(round(stats["last_price"] or 0))
            if price <= 0:
                raise ValueError(f"Harga {spec['name']} tidak ditemukan")
            cost = int(round(stats["last_cost"] or price))
            max_gap = stats["max_gap_days"]
            first_sale = stats["first_date"].isoformat() if stats["first_date"] else ""
            last_sale = stats["last_date"].isoformat() if stats["last_date"] else ""
            sale_days_sorted = []

        recent = weekly.tail(12)
        average = float(recent.mean())
        minimum = max(1, math.ceil(average * 1.2))
        safety = max(1, math.ceil(average * 0.8))
        medicine_rows.append({
            "code": code,
            "name": spec["name"],
            "category": spec["category"],
            "unit": spec["unit"],
            "price": price,
            "cost_price": cost,
            "min_stock": minimum,
            "safety_stock": safety,
            "lead_time_days": 7,
            "purchase_unit": spec["unit"],
            "is_priority": "1" if spec["priority"] else "0",
            "system_stock": int(round(stats["last_system"])),
            "physical_stock": int(round(stats["last_stock"])),
            "last_opname_date": stats["last_date"].isoformat() if stats["last_date"] else "",
            "avg_weekly_demand": round(average, 1),
            "data_start": weekly.index.min().date().isoformat(),
            "data_end": weekly.index.max().date().isoformat(),
            "source_name": stats["last_name"],
            "observations": stats["observations"],
            "negative_intervals": stats["negative_intervals"],
            "weeks": len(weekly),
        })
        for week, quantity in weekly.items():
            if quantity <= 0:
                continue
            weekly_rows.append({
                "week": week.date().isoformat(),
                "medicine_code": code,
                "quantity": int(quantity),
                "unit_price": price,
                "total_price": int(quantity) * price,
            })
        detail = {**spec, **{
            "source_name": stats["last_name"],
            "observations": stats["observations"],
            "negative_intervals": stats["negative_intervals"],
            "first_date": first_sale,
            "last_date": last_sale,
            "weeks": len(weekly),
            "total_demand": int(weekly.sum()),
            "avg_weekly": round(float(weekly.mean()), 1),
            "max_gap_days": max_gap,
            "negative_weeks_clipped": negative_weeks,
            "void_qty_excluded": float(status_qty.get("VD", 0) + status_qty.get("BT", 0)),
            "return_qty_net": float(status_qty.get("RT", 0)),
            "duplicate_qty_dropped": float(status_qty.get("DUPLICATE", 0)),
        }}
        details.append(detail)
        print(f"      {spec['name']:30} {len(weekly):3d} pekan, total {int(weekly.sum()):8,d}")

    print("[4/5] Menyiapkan cuaca harian ...")
    weather = pd.read_csv(weather_path, parse_dates=["weather_date"])
    weather["weather_date"] = weather["weather_date"].dt.date
    weather_rows = [
        {
            "weather_date": row.weather_date.isoformat(),
            "temperature": round(float(row.temperature), 2),
            "rainfall": round(float(row.rainfall), 2),
            "humidity": round(float(row.humidity), 2),
            "source": weather_source_label,
        }
        for row in weather.itertuples(index=False)
    ]
    if daily_agg is not None:
        sales_start = daily_agg["quality"].get("first_date") or min(row["week"] for row in weekly_rows)
        sales_end = daily_agg["quality"].get("last_date") or max(row["week"] for row in weekly_rows)
    else:
        sales_start = min(row["week"] for row in weekly_rows)
        sales_end = max(row["week"] for row in weekly_rows)
    weather_start = weather["weather_date"].min().isoformat()
    weather_end = weather["weather_date"].max().isoformat()

    print("[5/5] Menyusun metadata ...")
    if daily_agg is not None:
        quality = daily_agg["quality"]
        method_text = (
            "Penjualan harian aktual kasir (TR) dikurangi retur (RT), duplikat transaksi dibuang, "
            "void/batal (VD/BT) dan baris pembayaran dikeluarkan, lalu diagregasi per obat per hari "
            "dan per pekan Senin untuk pemodelan."
        )
        note_text = (
            "Data permintaan berasal dari transaksi kasir harian aktual. Stok awal dan harga/biaya "
            "master obat memakai opname terakhir bila tersedia."
        )
        source_files: dict[str, Any] = {
            "stock": len(list(SOURCE_DIR.glob("ST*.DBF"))) if SOURCE_DIR.exists() else 0,
            "purchase": len(list(SOURCE_DIR.glob("BL*.DBF"))) if SOURCE_DIR.exists() else 0,
            "daily_sales_zip": quality.get("zip_name"),
            "daily_sales": {k: quality.get(k) for k in sorted(quality)},
        }
        sales_source = "penjualan_harian_kasir"
    else:
        method_text = (
            "Permintaan mingguan = perubahan stok sistem (ST_PC) + pembelian bersih (BL_JML) "
            "antara dua tanggal opname, dialokasikan merata ke hari interval. Bila hasilnya negatif, "
            "dipakai stok fisik (ST_PHISIC); bila tetap negatif, interval dianggap hilang dan "
            "minggu yang tidak tercakup penuh diinterpolasi."
        )
        note_text = (
            "Folder sumber tidak memiliki tabel transaksi kasir. Angka permintaan adalah estimasi "
            "dari stok opname dan pembelian, bukan penjualan harian mentah."
        )
        source_files = {
            "stock": len(list(SOURCE_DIR.glob("ST*.DBF"))) if SOURCE_DIR.exists() else 0,
            "purchase": len(list(SOURCE_DIR.glob("BL*.DBF"))) if SOURCE_DIR.exists() else 0,
        }
        sales_source = "stok_opname"
    metadata = {
        "dataset_label": REAL_LABEL,
        "app_version": APP_VERSION,
        "generated_at": _utcnow().isoformat(timespec="seconds") + "Z",
        "source_folder": str(SOURCE_DIR),
        "source_files": source_files,
        "sales_source": sales_source,
        "sales_source_label": "Transaksi kasir harian" if daily_agg is not None else "Estimasi stok opname",
        "method": method_text,
        "important_note": note_text,
        "period": {"sales_start": sales_start, "sales_end": sales_end,
                   "weather_start": weather_start, "weather_end": weather_end},
        "weather": {
            **weather_location,
            "rows": len(weather_rows),
            "note": f"Lokasi acuan {weather_location['name']}; prakiraan BMKG Banjarnegara dapat disinkronkan dari halaman Data Cuaca.",
        },
        "medicines": details,
        "counts": {
            "medicines": len(medicine_rows),
            "daily_sales": len(daily_rows),
            "weekly_sales": len(weekly_rows),
            "weather_days": len(weather_rows),
            "total_demand": sum(row["quantity"] for row in weekly_rows),
        },
    }
    return {
        "medicines": medicine_rows,
        "sales": daily_rows if daily_agg is not None else weekly_rows,
        "daily_sales": daily_rows,
        "weekly_sales": weekly_rows,
        "weather": weather_rows,
        "metadata": metadata,
    }




def export_dataset(dataset: dict, out_dir: Path = REAL_DATASET_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    def write_csv(name: str, rows: list[dict]) -> None:
        if not rows:
            return
        with (out_dir / name).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    write_csv("obat.csv", dataset["medicines"])
    weekly_rows = dataset.get("weekly_sales") or []
    if not weekly_rows and dataset.get("sales") and "week" in dataset["sales"][0]:
        weekly_rows = dataset["sales"]
    write_csv("permintaan_mingguan.csv", weekly_rows)
    daily_path = out_dir / "penjualan_harian.csv"
    if dataset.get("daily_sales"):
        write_csv("penjualan_harian.csv", dataset["daily_sales"])
    else:
        daily_path.unlink(missing_ok=True)
    write_csv("cuaca_harian.csv", dataset["weather"])
    with (out_dir / "metadata.json").open("w", encoding="utf-8") as handle:
        json.dump(dataset["metadata"], handle, ensure_ascii=False, indent=2)
    print(f"      Diekspor ke {out_dir}")





# ---------------------------------------------------------------------------
# Seeding database
# ---------------------------------------------------------------------------

def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _initial_admin_credentials() -> tuple[str, str, bool]:
    """(username, password, password_dibuat_acak) untuk Admin awal."""
    username = os.getenv("APOTEK_ADMIN_USERNAME", "").strip() or "admin"
    password = os.getenv("APOTEK_ADMIN_PASSWORD", "")
    if password:
        return username, password, False
    return username, secrets.token_urlsafe(18), True


def _get_or_create_role(db: Session, name: str, description: str) -> Role:
    role = db.scalar(select(Role).where(Role.name == name))
    if role is None:
        role = Role(name=name, description=description)
        db.add(role)
        db.flush()
    return role


def _create_users(db: Session) -> tuple[User, User | None]:
    """Buat peran dan Admin awal (idempoten terhadap pengguna yang ada).

    Admin awal berasal dari APOTEK_ADMIN_USERNAME/APOTEK_ADMIN_PASSWORD.
    Bila kata sandi env kosong, kata sandi acak dibuat dan dicetak sekali
    ke log lokal proses seed ini saja. Akun Petugas tidak lagi dibuat
    otomatis dengan kata sandi bawaan: buat dari menu pengguna (Admin),
    atau tetapkan APOTEK_PETUGAS_PASSWORD (dan opsional
    APOTEK_PETUGAS_USERNAME) sebelum seed pertama.
    """
    admin_role = _get_or_create_role(
        db, "admin", "Administrator sistem dan pengadaan"
    )
    staff_role = _get_or_create_role(db, "petugas", "Petugas apotek / kasir")

    username, password, generated = _initial_admin_credentials()
    admin = db.scalar(select(User).where(User.username == username))
    if admin is None:
        # Database yang sudah punya Admin lain tidak ditambahi Admin baru.
        admin = db.scalar(
            select(User).join(Role).where(Role.name == "admin").order_by(User.id)
        )
    if admin is None:
        admin = User(
            username=username,
            full_name="Admin Apotek",
            email=f"{username}@apotekpahala.local",
            password_hash=hash_password(password),
            role_id=admin_role.id,
        )
        db.add(admin)
        db.flush()
        if generated:
            print(
                "[seed] APOTEK_ADMIN_PASSWORD kosong. Kata sandi Admin awal "
                f"acak untuk pengguna '{username}': {password} "
                "(hanya ditampilkan sekali di log lokal ini; simpan lalu "
                "ganti setelah login pertama)."
            )

    petugas = db.scalar(
        select(User).join(Role).where(Role.name == "petugas").order_by(User.id)
    )
    petugas_password = os.getenv("APOTEK_PETUGAS_PASSWORD", "")
    if petugas is None and petugas_password:
        petugas_username = (
            os.getenv("APOTEK_PETUGAS_USERNAME", "").strip() or "petugas"
        )
        petugas = User(
            username=petugas_username,
            full_name="Petugas Apotek",
            email=f"{petugas_username}@apotekpahala.local",
            password_hash=hash_password(petugas_password),
            role_id=staff_role.id,
        )
        db.add(petugas)
        db.flush()
    return admin, petugas


def ensure_initial_admin() -> bool:
    """Pastikan ada Admin awal walau dataset belum tersedia.

    Dipakai saat backend pertama kali jalan pada database kosong tanpa
    datasets/real (mis. paket sumber bersih), agar pengguna tetap bisa
    masuk dan mengimpor data. Mengembalikan True bila akun dibuat/dicek.
    """
    Base.metadata.create_all(bind=engine)
    ensure_schema()
    with SessionLocal() as db:
        if db.scalar(select(User.id).limit(1)):
            return False
        _create_users(db)
        db.commit()
    return True


def _create_medicines(db: Session, rows: list[dict]) -> list[Medicine]:
    medicines: list[Medicine] = []
    for row in rows:
        medicine = Medicine(
            code=row["code"],
            name=row["name"],
            category=row["category"],
            unit=row["unit"],
            price=float(row["price"]),
            cost_price=float(row.get("cost_price", 0) or 0),
            min_stock=int(row["min_stock"]),
            safety_stock=int(row["safety_stock"]),
            avg_weekly_demand=float(row.get("avg_weekly_demand") or 0),
            stock_thresholds_auto=True,
            lead_time_days=int(row["lead_time_days"]),
            purchase_unit=row["purchase_unit"],
            is_priority=row["is_priority"] in ("1", "true", "True"),
            is_demo=False,
        )
        db.add(medicine)
        db.flush()
        db.add(Inventory(
            medicine_id=medicine.id,
            system_stock=int(row["system_stock"]),
            physical_stock=int(row["physical_stock"]),
            last_opname_date=date.fromisoformat(row["last_opname_date"]) if row["last_opname_date"] else None,
        ))
        medicines.append(medicine)
    db.flush()
    return medicines


def _create_sales(db: Session, medicine_ids: dict[str, int], rows: list[dict], admin: User) -> int:
    payload = []
    for row in rows:
        medicine_id = medicine_ids.get(row["medicine_code"])
        if not medicine_id:
            continue
        is_daily = "date" in row and "week" not in row
        day = date.fromisoformat(row["date"] if is_daily else row["week"])
        quantity = int(row["quantity"])
        if quantity <= 0:
            continue
        prefix = "DAILY" if is_daily else "REAL"
        payload.append({
            "transaction_code": f"{prefix}-{day:%Y%m%d}-{row['medicine_code']}",
            "sale_date": day,
            "medicine_id": medicine_id,
            "quantity": quantity,
            "unit_price": float(row["unit_price"]),
            "total_price": float(row["total_price"]),
            "is_demo": False,
            "source": "penjualan_harian" if is_daily else "stok_opname",
            "created_by": admin.id,
            "created_at": _utcnow(),
        })
    for start in range(0, len(payload), 4000):
        db.bulk_insert_mappings(Sale, payload[start:start + 4000])
        db.flush()
    return len(payload)




def _create_weather(db: Session, rows: list[dict]) -> int:
    payload = [{
        "weather_date": date.fromisoformat(row["weather_date"]),
        "temperature": float(row["temperature"]),
        "rainfall": float(row["rainfall"]),
        "humidity": float(row["humidity"]),
        "source": row["source"],
        "is_demo": False,
        "updated_at": _utcnow(),
    } for row in rows]
    for start in range(0, len(payload), 4000):
        db.bulk_insert_mappings(WeatherData, payload[start:start + 4000])
        db.flush()
    return len(payload)


def _create_movements(db: Session, medicines: list[Medicine], admin: User) -> None:
    for medicine in medicines:
        inventory = medicine.inventory or db.scalar(
            select(Inventory).where(Inventory.medicine_id == medicine.id)
        )
        if not inventory:
            continue
        when = datetime.combine(inventory.last_opname_date or date.today(), time(8, 0))
        db.add(InventoryMovement(
            medicine_id=medicine.id,
            movement_date=when,
            stock_before=inventory.system_stock,
            stock_after=inventory.physical_stock,
            change_type="opname",
            quantity_change=inventory.physical_stock - inventory.system_stock,
            user_id=admin.id,
            note="Stok opname terakhir dari data aktual Apotek Pahala.",
        ))


def _create_settings(db: Session, metadata: dict) -> None:
    set_json(db, "model_settings", DEFAULT_MODEL_SETTINGS)
    set_json(db, "procurement_settings", DEFAULT_PROCUREMENT_SETTINGS)
    set_json(db, "display_settings", {
        "theme": "light", "font_scale": "normal", "chart_preference": "line",
    })
    weather_meta = metadata.get("weather", {})
    set_json(db, "weather_location", {
        "name": weather_meta.get("name", WEATHER_LOCATION["name"]),
        "latitude": weather_meta.get("latitude", WEATHER_LOCATION["latitude"]),
        "longitude": weather_meta.get("longitude", WEATHER_LOCATION["longitude"]),
        "source": weather_meta.get("source", WEATHER_LOCATION["source"]),
    })
    counts = metadata.get("counts", {})
    set_json(db, "data_source", {
        "dataset_label": REAL_LABEL,
        "dataset_type": metadata.get("sales_source_label", "Data aktual Apotek Pahala"),
        "sales_method": metadata["method"],
        "important_note": metadata["important_note"],
        "weather_source": weather_meta.get("source", "") + " - " + weather_meta.get("name", ""),
        "weather_updated_at": metadata["period"]["weather_end"],
        "sales_records": counts.get("daily_sales", counts.get("weekly_sales", 0)),
        "weekly_sales_records": counts.get("weekly_sales", 0),
        "medicine_count": counts.get("medicines", 0),
        "weather_days": counts.get("weather_days", 0),
        "period_start": metadata["period"]["sales_start"],
        "period_end": metadata["period"]["sales_end"],
        "source_folder": metadata["source_folder"],
        "generated_at": metadata["generated_at"],
    })




def _create_messages(db: Session, admin: User, metadata: dict) -> None:
    is_daily = metadata.get("sales_source") == "penjualan_harian_kasir"
    if is_daily:
        first_text = "Database data aktual Apotek Pahala disiapkan dari transaksi kasir harian."
        notify_text = (
            "Aplikasi memakai transaksi penjualan harian kasir Apotek Pahala. "
            "Pemodelan permintaan diagregasi mingguan dari data harian aktual."
        )
    else:
        first_text = "Database data aktual Apotek Pahala disiapkan dari stok opname dan pembelian."
        notify_text = (
            "Aplikasi memakai data stok opname dan pembelian Apotek Pahala. "
            "Permintaan merupakan estimasi, bukan transaksi kasir."
        )
    log_activity(
        db, admin, "system",
        first_text,
        "system", None,
    )
    log_activity(
        db, admin, "prediction",
        f"Model prediksi otomatis dilatih untuk {metadata['counts']['medicines']} obat pada data aktual.",
        "prediction_run", None,
    )
    notify(
        db, "info", "Data aktual aktif",
        notify_text,
        "info",
    )
    critical = db.execute(
        select(Medicine.name).join(Inventory, Inventory.medicine_id == Medicine.id)
        .where(Inventory.physical_stock <= Medicine.min_stock)
    ).scalars().all()
    if critical:
        notify(
            db, "stock", "Stok kritis terdeteksi",
            ", ".join(critical[:3]) + (" dan lainnya." if len(critical) > 3 else " berada pada level kritis."),
            "danger",
        )




def seed_from_dataset(dataset: dict, reset: bool = False, train: bool = True) -> dict:
    if reset:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    ensure_schema()
    db: Session = SessionLocal()
    try:
        existing = db.scalar(select(Medicine.id).limit(1))
        if existing:
            print("Database sudah berisi data. Gunakan --reset untuk membangun ulang.")
            return {"seeded": False}

        print("[1/6] Membuat akun dan peran ...")
        admin, _petugas = _create_users(db)
        print("[2/6] Membuat master obat dan stok ...")
        medicines = _create_medicines(db, dataset["medicines"])
        medicine_ids = {medicine.code: medicine.id for medicine in medicines}
        db.commit()

        print("[3/6] Menyimpan penjualan ...")
        sales_count = _create_sales(db, medicine_ids, dataset["sales"], admin)
        # Samakan avg_weekly_demand/min_stock/safety_stock dengan tabel
        # sales yang baru di-seed (sumber kebenaran), bukan sekadar CSV.
        recompute_demand_stats(db)
        _create_movements(db, medicines, admin)
        db.commit()

        print("[4/6] Menyimpan cuaca harian ...")
        weather_count = _create_weather(db, dataset["weather"])
        _create_settings(db, dataset["metadata"])
        db.commit()

        if train:
            print(f"[5/6] Melatih model untuk {len(medicines)} obat ...")
            for index, medicine in enumerate(medicines, start=1):
                try:
                    run_prediction(db, medicine, 4, None, admin, None, save=True, silent=True)
                    print(f"      {index}/{len(medicines)} {medicine.name}")
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    print(f"      ! Gagal melatih {medicine.name}: {exc}")

        print("[6/6] Membuat rekomendasi dan catatan ...")
        try:
            create_recommendation(db, 4, admin, "Rekomendasi awal berbasis prakiraan empat pekan data aktual.")
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            print(f"      ! Rekomendasi dilewati: {exc}")
        _create_messages(db, admin, dataset["metadata"])
        db.commit()
        return {
            "seeded": True,
            "medicines": len(medicines),
            "sales": sales_count,
            "weather_days": weather_count,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _load_export(export_dir: Path) -> dict:
    metadata = json.loads((export_dir / "metadata.json").read_text(encoding="utf-8"))
    daily_path = export_dir / "penjualan_harian.csv"
    weekly_path = export_dir / "permintaan_mingguan.csv"
    if daily_path.exists():
        sales = _read_csv(daily_path)
        weekly = _read_csv(weekly_path) if weekly_path.exists() else []
    else:
        sales = _read_csv(weekly_path) if weekly_path.exists() else []
        weekly = sales
    return {
        "medicines": _read_csv(export_dir / "obat.csv"),
        "sales": sales,
        "daily_sales": sales if daily_path.exists() else [],
        "weekly_sales": weekly,
        "weather": _read_csv(export_dir / "cuaca_harian.csv"),
        "metadata": metadata,
    }




def seed_from_export(export_dir: Path = REAL_DATASET_DIR, reset: bool = False, train: bool = True) -> dict:
    """Dipakai aplikasi saat database kosong; membaca CSV hasil ekspor."""
    return seed_from_dataset(_load_export(export_dir), reset=reset, train=train)


def seed_real(reset: bool = False, train: bool = True, refresh_cache: bool = False) -> dict:
    if refresh_cache:
        load_source_rows("ST", refresh=True)
        load_source_rows("BL", refresh=True)
    dataset = build_dataset()
    export_dataset(dataset)
    return seed_from_dataset(dataset, reset=reset, train=train)


def main() -> None:
    parser = argparse.ArgumentParser(description="Importer data aktual Apotek Pahala")
    parser.add_argument("--reset", action="store_true", help="Hapus database lalu buat ulang")
    parser.add_argument("--skip-train", action="store_true", help="Lewati pelatihan model")
    parser.add_argument("--refresh-cache", action="store_true", help="Baca ulang seluruh DBF")
    parser.add_argument("--export-only", action="store_true", help="Hanya ekspor CSV, tanpa mengubah database")
    parser.add_argument("--daily-zip", default="", help="Path ZIP transaksi kasir harian; kosongkan untuk auto-deteksi")
    args = parser.parse_args()
    if args.daily_zip:
        os.environ["APOTEK_DAILY_SALES_ZIP"] = args.daily_zip
    if args.export_only:
        dataset = build_dataset()
        export_dataset(dataset)
        print(json.dumps(dataset["metadata"]["counts"], indent=2, ensure_ascii=False))
        return
    result = seed_real(reset=args.reset, train=not args.skip_train, refresh_cache=args.refresh_cache)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
