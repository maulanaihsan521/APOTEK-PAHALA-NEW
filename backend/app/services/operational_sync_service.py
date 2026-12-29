"""Sinkronisasi arsip unggahan lokal ke database operasional (Penjualan, Stok, Cuaca, Pengadaan).

Arsip unggahan desktop disimpan di ``unggahan.sqlite3`` (berkas sumber asli dan
metadata hasil). Modul ini memindahkan isi yang relevan ke ``apotek.db`` secara
idempoten sehingga menu Data Penjualan, Manajemen Stok, Data Cuaca, Rekomendasi
Pengadaan, dan Laporan langsung terisi setelah unggahan selesai.
"""
from __future__ import annotations

import csv
import json
import math
import re
import os
import sqlite3
import struct
import tempfile
import time
import zlib
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import blake2b
from pathlib import Path
from typing import Any

import requests
from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import DATASET_DIR, STORAGE_DIR
from app.models.models import (
    Inventory,
    InventoryMovement,
    Medicine,
    ProcurementItem,
    ProcurementRecommendation,
    Sale,
    User,
    WeatherData,
    utcnow,
)
from app.services.activity_service import log_activity, notify
from app.services.procurement_service import line_plan
from app.services.settings_service import get_procurement_config, set_json

MAX_CODE_LEN = 30
RECOMMENDATION_MAX_ITEMS = 500


def _decode_obj(obj: Any) -> Any:
    if isinstance(obj, dict) and len(obj) == 1:
        if "$tanggal" in obj:
            return date.fromisoformat(obj["$tanggal"])
        if "$desimal" in obj:
            return Decimal(obj["$desimal"])
    return obj


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


def _float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, ArithmeticError):
        return None
    return number if math.isfinite(number) else None


def _cash_number(raw: bytes) -> float:
    """Sama dengan pembacaan angka KZ pada desktop auto_analysis.number."""
    s = raw.decode("ascii").strip().replace(" ", "")
    if "," in s and "." in s:
        s = s.replace("." if s.rfind(",") > s.rfind(".") else ",", "")
    value = float(s.replace(",", "."))
    if not math.isfinite(value) or abs(value) > 1e12:
        raise ValueError("Angka kasir tidak valid.")
    return value


def _dbf_layout(raw: bytes) -> tuple[dict[str, slice], int, int, int]:
    if len(raw) < 33:
        raise ValueError("Berkas DBF terlalu pendek.")
    count, start, width = struct.unpack_from("<IHH", raw, 4)
    if not (33 <= start <= len(raw) and width > 1 and start + count * width <= len(raw)):
        raise ValueError("Ukuran DBF tidak valid.")
    fields: dict[str, slice] = {}
    pos = 1
    i = 32
    while i < start and raw[i] != 13:
        if i + 32 > start:
            raise ValueError("Header DBF tidak lengkap.")
        name = raw[i:i + 11].split(b"\0")[0].decode("ascii").strip().upper()
        size = raw[i + 16]
        fields[name] = slice(pos, pos + size)
        pos += size
        i += 32
    if pos > width or not fields:
        raise ValueError("Struktur kolom DBF tidak valid.")
    return fields, start, width, count


def _archive_path() -> Path:
    base = Path(os.environ.get("APOTEK_STORAGE_DIR") or str(STORAGE_DIR))
    return base / "unggahan.sqlite3"


def _load_archive_row(con: sqlite3.Connection, kind: str, entry_id: int | None):
    if entry_id:
        return con.execute(
            "SELECT id, title, result FROM history WHERE id=? AND kind=?",
            (entry_id, kind),
        ).fetchone()
    if kind == "ai":
        return con.execute(
            "SELECT id,title,result FROM history WHERE kind='ai' AND lower(title)='data penjualan perhari' "
            "ORDER BY saved DESC,id DESC LIMIT 1"
        ).fetchone()
    return con.execute(
        "SELECT id, title, result FROM history WHERE kind=? ORDER BY saved DESC, id DESC LIMIT 1",
        (kind,),
    ).fetchone()


def _extract_kz_daily(con: sqlite3.Connection, entry_id: int) -> tuple[Path, int]:
    """Ekstrak transaksi kasir KZ menjadi agregat harian (day, code) di SQLite sementara."""
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", prefix="sync-kz-", delete=False)
    tmp.close()
    path = Path(tmp.name)
    out = sqlite3.connect(path, timeout=60)
    try:
        out.execute("PRAGMA synchronous=OFF")
        out.execute("PRAGMA journal_mode=OFF")
        out.execute("CREATE TABLE seen(h BLOB PRIMARY KEY) WITHOUT ROWID")
        out.execute("CREATE TABLE sales(day TEXT, code TEXT, qty REAL, val REAL)")
        out.commit()

        digests_seen: set[bytes] = set()
        total_inserted = 0
        query = (
            "SELECT m.name, m.digest, s.raw FROM members m JOIN sources s ON m.digest=s.digest "
            "WHERE m.entry=? ORDER BY m.rowid"
        )
        for name, digest, blob in con.execute(query, (entry_id,)):
            if not re.fullmatch(r"KZ[0-9]{4,6}\.[0-9]{3}", Path(name).name, re.I):
                raise ValueError("Folder harian hanya boleh berisi berkas KZ.")
            if digest in digests_seen:
                continue
            digests_seen.add(digest)
            raw = zlib.decompress(blob)
            try:
                fields, start, width, count = _dbf_layout(raw)
            except ValueError as exc:
                raise ValueError("Struktur berkas KZ rusak.") from exc
            if not {"TR_DATE", "TR_CODE", "TR_QTTY", "TR_STAT", "TR_JUML"} <= fields.keys():
                raise ValueError("Kolom KZ tidak lengkap.")
            keyfields = [
                fields[k] for k in (
                    "TR_STAT", "TR_DATE", "TR_TIME", "TR_OPER", "TR_ECRN", "TR_URUT",
                    "TR_CODE", "TR_QTTY", "TR_JUML", "TR_NFAKTUR",
                ) if k in fields
            ]
            s_stat, s_code, s_date = fields["TR_STAT"], fields["TR_CODE"], fields["TR_DATE"]
            s_qty, s_juml = fields["TR_QTTY"], fields["TR_JUML"]

            local: dict[bytes, tuple] = {}
            for n in range(count):
                off = start + n * width
                if raw[off] == 42:  # baris dihapus (deleted flag)
                    continue
                r = raw[off:off + width]
                st = r[s_stat].strip().upper()
                if st not in (b"TR", b"RT"):
                    continue
                rk = blake2b(b"\0".join(r[f].strip() for f in keyfields), digest_size=16).digest()
                if rk in local:
                    continue
                try:
                    qty = _cash_number(r[s_qty])
                    if qty <= 0:
                        continue
                except ValueError:
                    continue
                try:
                    val = abs(_cash_number(r[s_juml]))
                except ValueError:
                    val = 0.0
                day_s = r[s_date].strip().decode("ascii", errors="ignore")
                code = r[s_code].strip().decode("cp1252", errors="replace")
                if len(day_s) != 8 or not code or len(code) > MAX_CODE_LEN:
                    continue
                try:
                    day_iso = date(int(day_s[:4]), int(day_s[4:6]), int(day_s[6:])).isoformat()
                except ValueError:
                    continue
                if st == b"RT":
                    qty = -qty
                    val = -val
                local[rk] = (day_iso, code, qty, val)

            if not local:
                continue
            hashes = list(local.keys())
            existing: set[bytes] = set()
            for i in range(0, len(hashes), 500):
                part = hashes[i:i + 500]
                placeholders = ",".join("?" * len(part))
                existing.update(
                    row[0] for row in out.execute(
                        f"SELECT h FROM seen WHERE h IN ({placeholders})", part
                    )
                )
            fresh = [(h, *local[h]) for h in hashes if h not in existing]
            if fresh:
                out.executemany("INSERT OR IGNORE INTO seen VALUES (?)", [(row[0],) for row in fresh])
                out.executemany("INSERT INTO sales VALUES (?,?,?,?)", [row[1:] for row in fresh])
                total_inserted += len(fresh)
        out.commit()
        out.execute("CREATE INDEX ix_sync_sales_code ON sales(code, day)")
        out.commit()
        out.close()
        return path, total_inserted
    except Exception:
        out.close()
        path.unlink(missing_ok=True)
        raise


def _sync_weather(db: Session, min_day: date | None, max_day: date | None) -> tuple[int, str]:
    """Isi cuaca dari cuaca_harian.csv lokal atau Open-Meteo ERA5 (Banjarnegara)."""
    dataset_dir = Path(os.environ.get("APOTEK_DATASET_DIR") or str(DATASET_DIR))
    candidates = [
        dataset_dir / "cuaca_harian.csv",
        dataset_dir / "real" / "cuaca_harian.csv",
    ]
    rows: list[dict] = []
    for path in candidates:
        if path.is_file():
            with path.open(encoding="utf-8-sig", newline="") as handle:
                for item in csv.DictReader(handle):
                    day = _as_date(item.get("weather_date") or item.get("tanggal") or item.get("date"))
                    temp = _float(item.get("temperature") or item.get("suhu"))
                    hum = _float(item.get("humidity") or item.get("kelembaban"))
                    rain = _float(item.get("rainfall") or item.get("curah_hujan")) or 0.0
                    if day and temp is not None and hum is not None:
                        rows.append({
                            "weather_date": day,
                            "temperature": round(temp, 2),
                            "rainfall": round(rain, 2),
                            "humidity": round(hum, 2),
                            "source": (item.get("source") or "Import cuaca lokal")[:80],
                            "is_demo": False,
                        })
            if rows:
                break

    if not rows:
        start = min_day or date(2017, 8, 1)
        end = min(max_day or date.today(), date.today() - timedelta(days=6))
        if end < start:
            end = start
        try:
            response = requests.get(
                "https://archive-api.open-meteo.com/v1/archive",
                params={
                    "latitude": -7.3956,
                    "longitude": 109.6983,
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "daily": "temperature_2m_mean,precipitation_sum,relative_humidity_2m_mean",
                    "timezone": "Asia/Jakarta",
                },
                timeout=20,
            )
            response.raise_for_status()
            daily = response.json().get("daily", {})
            for day_s, temp, rain, hum in zip(
                daily.get("time", []),
                daily.get("temperature_2m_mean", []),
                daily.get("precipitation_sum", []),
                daily.get("relative_humidity_2m_mean", []),
            ):
                if temp is not None and hum is not None:
                    rows.append({
                        "weather_date": date.fromisoformat(day_s),
                        "temperature": round(float(temp), 2),
                        "rainfall": round(float(rain or 0), 2),
                        "humidity": round(float(hum), 2),
                        "source": "Open-Meteo ERA5 (Banjarnegara)",
                        "is_demo": False,
                    })
        except Exception as exc:  # noqa: BLE001 - cuaca tidak boleh menggagalkan penjualan/stok
            return 0, f"Cuaca belum dapat diambil: {str(exc)[:120]}"

    inserted = 0
    for i in range(0, len(rows), 400):
        chunk = rows[i:i + 400]
        res = db.execute(sqlite_insert(WeatherData).values(chunk).on_conflict_do_nothing())
        inserted += res.rowcount if res.rowcount and res.rowcount > 0 else 0
    db.commit()
    return inserted, ""


def _create_weekly_recommendation(db: Session, user: User, period_weeks: int = 4) -> ProcurementRecommendation | None:
    """Buat draf pengadaan awal dari rerata mingguan (cepat, tanpa latih ribuan model ML)."""
    medicines = db.scalars(
        select(Medicine).where(
            Medicine.is_active.is_(True), Medicine.avg_weekly_demand > 0
        ).order_by(Medicine.avg_weekly_demand.desc(), Medicine.name)
        .limit(RECOMMENDATION_MAX_ITEMS)
    ).all()
    if not medicines:
        return None
    config = get_procurement_config(db)
    safety_days = int(config.get("safety_stock_days", 14))
    lead_days = int(config.get("lead_time_days", 7))
    rounding = max(1, int(config.get("rounding_unit", 1)))

    anchor_day = db.scalar(select(func.max(Sale.sale_date))) or date.today()
    # Mulai prakiraan pada Senin berikutnya setelah tanggal penjualan terakhir.
    start = anchor_day - timedelta(days=anchor_day.weekday()) + timedelta(days=7)

    prefix = f"PRC-{date.today():%Y%m%d}"
    count_today = db.scalar(
        select(func.count()).select_from(ProcurementRecommendation)
        .where(ProcurementRecommendation.code.like(f"{prefix}-%"))
    ) or 0
    recommendation = ProcurementRecommendation(
        code=f"{prefix}-{count_today + 1:03d}",
        period_weeks=period_weeks,
        status="draft",
        assumptions_json=json.dumps({
            "forecast_source": "weekly_average",
            "forecast_label": "Rerata penjualan 12 pekan (sinkronisasi unggahan)",
            "forecast_start": start.isoformat(),
            "forecast_end": (start + timedelta(days=7 * period_weeks - 1)).isoformat(),
            "lead_time_days": lead_days,
            "safety_stock_days": safety_days,
            "rounding_unit": rounding,
        }, ensure_ascii=False),
        notes=(
            f"Draf awal dari sinkronisasi unggahan untuk {min(len(medicines), RECOMMENDATION_MAX_ITEMS)} barang "
            "dengan permintaan tertinggi (rerata 12 pekan). Gunakan Analisis/Prediksi untuk model AI."
        ),
        created_by=user.id,
    )
    db.add(recommendation)
    db.flush()

    total = 0.0
    urgency_rank = {"kritis": 0, "tinggi": 1, "sedang": 2, "rendah": 3}
    staged = []
    for medicine in medicines:
        current = medicine.inventory.physical_stock if medicine.inventory else 0
        predicted = round(float(medicine.avg_weekly_demand) * period_weeks, 2)
        plan = line_plan(predicted, current, medicine.min_stock, period_weeks, safety_days, lead_days, rounding)
        unit_price = max(0.0, medicine.cost_price or medicine.price or 0.0)
        total += plan["recommended_qty"] * unit_price
        staged.append((urgency_rank.get(plan["urgency"], 3), -predicted, medicine, current, predicted, plan, unit_price))
    staged.sort(key=lambda item: (item[0], item[1]))

    for _, _, medicine, current, predicted, plan, unit_price in staged:
        db.add(ProcurementItem(
            recommendation_id=recommendation.id,
            medicine_id=medicine.id,
            current_stock=current,
            predicted_demand=predicted,
            safety_stock=plan["safety_stock"],
            min_stock=medicine.min_stock,
            recommended_qty=plan["recommended_qty"],
            final_qty=plan["recommended_qty"],
            unit_price=unit_price,
            urgency=plan["urgency"],
            reason=(
                f"Perkiraan rerata 12 pekan {predicted:,.0f} {medicine.unit} untuk "
                f"{period_weeks} pekan; stok tercatat {current:,}; minimum stok {medicine.min_stock:,}."
            ).replace(",", "."),
            received_qty=0,
        ))
    recommendation.total_estimated_cost = round(total, 2)
    db.flush()
    return recommendation


def sync_uploads_to_operational(
    db: Session,
    user: User,
    ai_id: int | None = None,
    dbf_id: int | None = None,
    include_weather: bool = True,
    include_recommendation: bool = True,
    include_latest_dbf_stock: bool = False,
) -> dict[str, Any]:
    """Pindahkan isi unggahan ke tabel operasional dan commit secara bertahap."""
    started = time.time()
    archive_db = _archive_path()
    if not archive_db.exists():
        raise ValueError("Belum ada riwayat unggahan lokal yang dapat disinkronkan.")

    messages: list[str] = []
    summary = {
        "sales_inserted": 0,
        "sales_updated": 0,
        "sales_total": 0,
        "medicines_created": 0,
        "medicines_total": 0,
        "stock_updated": 0,
        "weather_rows": 0,
        "weather_total": 0,
        "recommendation_code": None,
        "recommendation_items": 0,
        "source_titles": [],
        "notes": messages,
    }

    tmp_path: Path | None = None
    try:
        with closing(sqlite3.connect(archive_db.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)) as con:
            ai_row = _load_archive_row(con, "ai", ai_id) if ai_id or not dbf_id else None
            if ai_id and not ai_row:
                raise ValueError("Unggahan Analisis AI tidak ditemukan.")
            if ai_row and ai_row[1].casefold() != "data penjualan perhari":
                raise ValueError("Sinkronisasi penjualan hanya menerima folder Data Penjualan Perhari.")
            want_dbf = dbf_id is not None and bool(dbf_id) or (dbf_id is None and include_latest_dbf_stock)
            dbf_row = _load_archive_row(con, "dbf", dbf_id) if want_dbf else None
            if dbf_id and not dbf_row:
                raise ValueError("Unggahan Detail DBF tidak ditemukan.")

            if not ai_row and not dbf_row:
                raise ValueError("Pilih folder Data Penjualan Perhari untuk menyinkronkan penjualan.")

            # 1. Metadata item dari hasil analisis DBF (stok, harga, modal) dan AI.
            stock_meta: dict[str, dict[str, Any]] = {}
            name_meta: dict[str, tuple[str, str]] = {}

            if dbf_row is not None:
                d_dbf = json.loads(zlib.decompress(dbf_row[2]), object_hook=_decode_obj)
                summary["source_titles"].append(f"DBF: {dbf_row[1]}")
                for item in d_dbf.get("items", []):
                    code = str(item.get("code") or "").strip()
                    if not code:
                        continue
                    units = list((item.get("purchases") or {}).keys())
                    unit = str(units[0]).capitalize() if units else "Strip"
                    name_meta[code] = (str(item.get("name") or code), unit)
                    stock_meta[code] = item

            # 2. Ekstraksi penjualan kasir KZ bila ada arsip AI.
            daily_sums: dict[str, tuple] = {}
            kz_prices: dict[str, float] = {}
            if ai_row is not None:
                d_ai = json.loads(zlib.decompress(ai_row[2]), object_hook=_decode_obj)
                summary["source_titles"].append(f"AI: {ai_row[1]}")
                for item in d_ai.get("items", []):
                    code = str(item.get("code") or "").strip()
                    if not code:
                        continue
                    if code not in name_meta or item.get("name"):
                        prev_unit = name_meta.get(code, ("", "Strip"))[1]
                        unit = str(item.get("unit") or prev_unit or "Strip")
                        name_meta.setdefault(code, (str(item.get("name") or code), unit))
                        if item.get("name") and (not name_meta[code][0] or name_meta[code][0] == code):
                            name_meta[code] = (str(item["name"]), unit)
                tmp_path, count = _extract_kz_daily(con, ai_row[0])
                if not count:
                    raise ValueError("Tidak ada transaksi KZ yang valid. Pilih folder Data Penjualan Perhari.")
                with closing(sqlite3.connect(tmp_path, timeout=30)) as tcon:
                    for code, qty_sum, val_sum in tcon.execute(
                        "SELECT code, SUM(qty), SUM(val) FROM sales GROUP BY code"
                    ):
                        daily_sums[code] = (qty_sum or 0.0, val_sum or 0.0)
                        if qty_sum and qty_sum > 0:
                            kz_prices[code] = round(max(0.0, (val_sum or 0.0) / qty_sum), 2)

        # 3. Upsert master obat dan baris inventory awal.
        codes_needed = set(daily_sums) | {
            code for code, item in stock_meta.items() if item.get("physical") is not None or _float(item.get("price"))
        }
        existing_meds = {m.code: m for m in db.scalars(select(Medicine)).all()}
        new_meds = []
        for code in sorted(codes_needed):
            if code in existing_meds or not code:
                continue
            name, unit = name_meta.get(code, (code, "Strip"))
            item_meta = stock_meta.get(code, {})
            price = _float(item_meta.get("price")) or kz_prices.get(code, 0.0) or 0.0
            cost = _float(item_meta.get("cost")) or 0.0
            med = Medicine(
                code=code[:MAX_CODE_LEN],
                name=(name or code)[:150],
                category="Umum",
                unit=(unit or "Strip")[:30],
                purchase_unit=(unit or "Strip")[:30],
                price=max(0.0, price),
                cost_price=max(0.0, cost),
                min_stock=0,
                safety_stock=0,
                stock_thresholds_auto=True,
                is_priority=False,
                is_demo=False,
                is_active=True,
            )
            new_meds.append(med)
        for i in range(0, len(new_meds), 500):
            batch = new_meds[i:i + 500]
            db.add_all(batch)
            db.flush()
            for med in batch:
                existing_meds[med.code] = med
                db.add(Inventory(medicine_id=med.id, system_stock=0, physical_stock=0))
        summary["medicines_created"] = len(new_meds)
        db.flush()

        # Pastikan Inventory ada untuk obat lama yang belum punya.
        med_id_by_code = {code: med.id for code, med in existing_meds.items()}
        med_by_id = {m.id: m for m in existing_meds.values()}
        inv_rows = db.scalars(select(Inventory)).all()
        inv_by_med = {inv.medicine_id: inv for inv in inv_rows}
        missing_inv = []
        for mid in med_id_by_code.values():
            if mid not in inv_by_med:
                inv = Inventory(medicine_id=mid, system_stock=0, physical_stock=0)
                missing_inv.append(inv)
                inv_by_med[mid] = inv
        if missing_inv:
            db.add_all(missing_inv)
            db.flush()
        db.flush()

        # 4. Isi harga, modal, dan stok dari opname DBF (tanggal opname terbaru menang).
        today_now = utcnow()
        stock_updated = 0
        movements = []
        for code, item in stock_meta.items():
            med = existing_meds.get(code)
            if med is None:
                continue
            price = _float(item.get("price"))
            cost = _float(item.get("cost"))
            if price and med.price <= 0:
                med.price = price
            if cost and med.cost_price <= 0:
                med.cost_price = cost
            physical = _float(item.get("physical"))
            if physical is None:
                continue
            inv = inv_by_med.get(med.id)
            opname = _as_date(item.get("opname"))
            if inv.last_opname_date and (not opname or opname < inv.last_opname_date):
                continue
            before = int(round(float(inv.physical_stock or 0)))
            after = int(round(physical))
            system_val = _float(item.get("system"))
            system_after = int(round(system_val)) if system_val is not None else after
            if (before, inv.system_stock, inv.last_opname_date) == (after, system_after, opname):
                continue
            inv.system_stock = system_after
            inv.physical_stock = after
            if opname:
                inv.last_opname_date = opname
            inv.updated_at = today_now
            stock_updated += 1
            if before != after:
                movements.append(InventoryMovement(
                    medicine_id=med.id,
                    stock_before=before,
                    stock_after=after,
                    change_type="import",
                    quantity_change=after - before,
                    user_id=user.id,
                    note="Sinkronisasi stok dari unggahan DBF",
                    movement_date=today_now,
                ))
        for i in range(0, len(movements), 500):
            db.add_all(movements[i:i + 500])
        db.flush()
        summary["stock_updated"] = stock_updated

        # 5. Koreksi per obat dan tanggal, termasuk jika hasil bersih menjadi nol.
        # Tanggal di luar unggahan dan transaksi manual tidak boleh berubah.
        if daily_sums and tmp_path is not None:
            conn = db.connection()
            conn.exec_driver_sql("DROP TABLE IF EXISTS temp.kz_daily")
            conn.exec_driver_sql("""
                CREATE TEMP TABLE kz_daily(
                    tx TEXT, day TEXT, mid INTEGER, qty REAL, price REAL, amount REAL,
                    PRIMARY KEY(tx, mid)) WITHOUT ROWID
            """)
            with closing(sqlite3.connect(tmp_path)) as source:
                cursor = source.execute(
                    "SELECT day, code, SUM(qty), SUM(val) FROM sales GROUP BY day, code"
                )
                while batch := cursor.fetchmany(5000):
                    conn.exec_driver_sql("INSERT INTO kz_daily VALUES (?,?,?,?,?,?)", [
                        (f"KZ-{day.replace('-', '')}-{code}", day, med_id_by_code[code],
                         round(qty, 3), round(val / qty, 4) if qty else 0, round(val, 2))
                        for day, code, qty, val in batch
                    ])
            updated = conn.exec_driver_sql("""
                UPDATE sales AS s SET quantity=k.qty, unit_price=k.price, total_price=k.amount
                FROM kz_daily AS k
                WHERE s.transaction_code=k.tx AND s.medicine_id=k.mid AND s.source='kasir'
                AND (s.quantity<>k.qty OR s.unit_price<>k.price OR s.total_price<>k.amount)
            """)
            summary["sales_updated"] = updated.rowcount
            added = conn.exec_driver_sql("""
                INSERT INTO sales(transaction_code,sale_date,medicine_id,quantity,unit_price,
                                  total_price,is_demo,source,created_by,created_at)
                SELECT tx,day,mid,qty,price,amount,0,'kasir',?,? FROM kz_daily
                WHERE qty<>0 OR amount<>0
                ON CONFLICT(transaction_code,medicine_id) DO NOTHING
            """, (user.id, today_now.strftime("%Y-%m-%d %H:%M:%S.%f")))
            summary["sales_inserted"] = added.rowcount
            conn.exec_driver_sql("DROP TABLE temp.kz_daily")
            db.expire_all()

        summary["sales_total"] = db.scalar(select(func.count()).select_from(Sale)) or 0
        summary["medicines_total"] = db.scalar(
            select(func.count()).select_from(Medicine).where(Medicine.is_active.is_(True))
        ) or 0

        # 6. Hitung ulang rata-rata mingguan 12 pekan dalam satu query group-by.
        last_sale = db.scalar(select(func.max(Sale.sale_date)))
        if last_sale:
            anchor_day = last_sale - timedelta(days=last_sale.weekday())
            win_start = anchor_day - timedelta(weeks=11)
            win_end = anchor_day + timedelta(days=6)
            totals = {
                mid: float(qty or 0) / 12.0
                for mid, qty in db.execute(
                    select(Sale.medicine_id, func.sum(Sale.quantity))
                    .where(Sale.sale_date.between(win_start, win_end))
                    .group_by(Sale.medicine_id)
                )
            }
            for med in db.scalars(select(Medicine).where(Medicine.is_active.is_(True))).all():
                average = max(0.0, totals.get(med.id, 0.0))
                med.avg_weekly_demand = round(average, 1)
                if med.stock_thresholds_auto and average > 0:
                    med.min_stock = max(1, math.ceil(average * 1.2))
                    med.safety_stock = max(1, math.ceil(average * 0.8))
            db.flush()
        db.commit()

        # 7. Cuaca historis.
        if include_weather:
            min_day = _as_date(db.scalar(select(func.min(Sale.sale_date))))
            max_day = _as_date(db.scalar(select(func.max(Sale.sale_date))))
            weather_count, weather_err = _sync_weather(db, min_day, max_day)
            summary["weather_rows"] = weather_count
            summary["weather_total"] = db.scalar(select(func.count()).select_from(WeatherData)) or 0
            if weather_err:
                messages.append(weather_err)

        # 8. Draf rekomendasi pengadaan awal agar menu Pengadaan & Laporan langsung terisi.
        if include_recommendation and summary["sales_total"] > 0:
            recommendation = None
            if not (summary["sales_inserted"] or summary["sales_updated"] or stock_updated):
                recommendation = db.scalar(
                    select(ProcurementRecommendation).where(
                        ProcurementRecommendation.status == "draft",
                        ProcurementRecommendation.assumptions_json.contains("Rerata penjualan 12 pekan (sinkronisasi unggahan)"),
                    ).order_by(ProcurementRecommendation.id.desc()).limit(1)
                )
            if recommendation is None:
                recommendation = _create_weekly_recommendation(db, user, period_weeks=4)
            if recommendation is not None:
                summary["recommendation_code"] = recommendation.code
                summary["recommendation_items"] = len(recommendation.items)
        db.commit()

        summary["synced_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        set_json(db, "last_upload_sync", {"at": summary["synced_at"]})
        log_activity(
            db, user, "import",
            f"Sinkronisasi unggahan ke data operasional: {summary['sales_inserted']} baris penjualan baru, {summary['sales_updated']} koreksi, "
            f"{summary['medicines_total']} obat, {summary['stock_updated']} stok, {summary['weather_rows']} cuaca.",
            "import", None,
        )
        notify(
            db, "import", "Sinkronisasi data selesai",
            " ".join(messages) or "Data operasional telah diperbarui.",
            "warning" if messages else "success",
        )
        db.commit()
        summary["duration_seconds"] = round(time.time() - started, 1)
        return summary
    except Exception:
        db.rollback()
        raise
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
