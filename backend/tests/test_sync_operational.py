"""Regresi: unggahan disalin ke Penjualan, Stok, Cuaca, Pengadaan, dan Laporan."""
from __future__ import annotations

import json
import struct
import zlib
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.api.imports import SyncOperationalRequest, sync_operational
from app.database.database import SessionLocal
from app.models.models import Inventory, Medicine, Sale, User, WeatherData
from app.services.operational_sync_service import sync_uploads_to_operational


def _make_dbf(rows: list[dict]) -> bytes:
    cols = [
        ("TR_STAT", "C", 2),
        ("TR_DATE", "C", 8),
        ("TR_CODE", "C", 10),
        ("TR_QTTY", "N", 8),
        ("TR_JUML", "N", 14),
        ("TR_TIME", "C", 8),
        ("TR_NFAKTUR", "C", 12),
    ]
    header_len = 32 + 32 * len(cols) + 1
    record_len = 1 + sum(c[2] for c in cols)
    count = len(rows)
    buf = bytearray()
    buf += struct.pack("<B3BIHH20x", 3, 25, 12, 26, count, header_len, record_len)
    for name, typ, size in cols:
        field = bytearray(32)
        encoded = name.encode("ascii")[:10]
        field[:len(encoded)] = encoded
        field[11] = ord(typ)
        field[16] = size
        buf += field
    buf.append(13)
    for r in rows:
        buf.append(32)
        for name, typ, size in cols:
            val = str(r.get(name, ""))
            if typ == "N":
                raw = val.rjust(size).encode("ascii")[:size]
            else:
                raw = val.ljust(size).encode("ascii")[:size]
            buf += raw
    buf.append(26)
    return bytes(buf)


@pytest.fixture
def kz_archive(tmp_path, monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR", str(tmp_path))
    import sqlite3

    con = sqlite3.connect(tmp_path / "unggahan.sqlite3")
    con.executescript("""
        CREATE TABLE sources(digest BLOB PRIMARY KEY, raw BLOB NOT NULL);
        CREATE TABLE history(
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, fingerprint BLOB UNIQUE,
            title TEXT NOT NULL, saved TEXT NOT NULL, items INTEGER NOT NULL, result BLOB NOT NULL);
        CREATE TABLE members(
            entry INTEGER, name TEXT, digest BLOB,
            PRIMARY KEY(entry,name,digest));
    """)
    rows = [
        {"TR_STAT": "TR", "TR_DATE": "20251225", "TR_CODE": "9001", "TR_QTTY": "5", "TR_JUML": "50000", "TR_TIME": "090001", "TR_NFAKTUR": "A1"},
        {"TR_STAT": "TR", "TR_DATE": "20251225", "TR_CODE": "9001", "TR_QTTY": "2.5", "TR_JUML": "25000", "TR_TIME": "090100", "TR_NFAKTUR": "A2"},
        {"TR_STAT": "RT", "TR_DATE": "20251225", "TR_CODE": "9001", "TR_QTTY": "1", "TR_JUML": "10000", "TR_TIME": "090200", "TR_NFAKTUR": "A3"},
        {"TR_STAT": "TR", "TR_DATE": "20251226", "TR_CODE": "9002", "TR_QTTY": "4", "TR_JUML": "40000", "TR_TIME": "100000", "TR_NFAKTUR": "B1"},
        # Duplikat baris pertama (keyfields sama) harus dilewati.
        {"TR_STAT": "TR", "TR_DATE": "20251225", "TR_CODE": "9001", "TR_QTTY": "5", "TR_JUML": "50000", "TR_TIME": "090001", "TR_NFAKTUR": "A1"},
        # Bukan transaksi jual/retur.
        {"TR_STAT": "BK", "TR_DATE": "20251226", "TR_CODE": "9002", "TR_QTTY": "9", "TR_JUML": "90000", "TR_TIME": "100100", "TR_NFAKTUR": "B2"},
    ]
    raw = _make_dbf(rows)
    import hashlib

    digest = hashlib.sha256(raw).digest()
    con.execute("INSERT INTO sources VALUES (?,?)", (digest, zlib.compress(raw)))
    ai_result = {"items": [{"code": "9001", "name": "Obat Uji Sync", "unit": "tab"}], "files": [], "counts": {}, "last": {}}
    dbf_result = {"items": [{
        "code": "9001", "name": "Obat Uji Sync", "price": 2000, "cost": 1500,
        "physical": 120, "system": 125, "opname": date(2025, 12, 20).isoformat(),
    }]}
    for entry, kind, payload in ((10, "ai", ai_result), (11, "dbf", dbf_result)):
        data = zlib.compress(json.dumps(payload).encode())
        con.execute("INSERT INTO history VALUES (?,?,?,?,?,?,?)", (entry, kind, f"fp{entry}".encode(), "Data Penjualan Perhari" if kind == "ai" else kind.upper(), "2026-12-25T10:00:00", 1, data))
        con.execute("INSERT INTO members VALUES (?,?,?)", (entry, f"KZ251225.001" if kind == "ai" else "ST201225.DBF", digest if kind == "ai" else b"other"))
    # Pastikan anggota ai terhubung ke sumber DBF yang benar.
    con.execute("UPDATE members SET digest=? WHERE entry=10", (digest,))
    con.commit()
    con.close()
    return 10, 11


def test_sync_populates_modules_and_is_idempotent(kz_archive):
    ai_key, dbf_key = kz_archive
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "admin"))
        before_sales = db.scalar(select(func.count()).select_from(Sale)) or 0

        summary = sync_uploads_to_operational(
            db, user, ai_id=ai_key, dbf_id=dbf_key, include_weather=False
        )
        assert summary["sales_inserted"] == 2  # 25 Des (9001) dan 26 Des (9002)
        assert summary["sales_total"] == before_sales + 2

        med1 = db.scalar(select(Medicine).where(Medicine.code == "9001"))
        med2 = db.scalar(select(Medicine).where(Medicine.code == "9002"))
        assert med1 is not None and med2 is not None
        assert med1.name == "Obat Uji Sync"
        assert med1.price == 2000 and med1.cost_price == 1500

        inv1 = db.scalar(select(Inventory).where(Inventory.medicine_id == med1.id))
        assert inv1.physical_stock == 120 and inv1.system_stock == 125
        assert inv1.last_opname_date == date(2025, 12, 20)

        s1 = db.scalar(select(Sale).where(Sale.medicine_id == med1.id))
        # Net: 5 + 2.5 - 1 = 6.5 unit, nilai 50.000 + 25.000 - 10.000 = 65.000.
        assert float(s1.quantity) == pytest.approx(6.5)
        assert s1.total_price == pytest.approx(65000)

        # Rekomendasi pengadaan terisi.
        assert summary["recommendation_code"]
        latest = db.scalar(select(func.max(__import__("app.models.models", fromlist=["ProcurementRecommendation"]).ProcurementRecommendation.code)))
        assert latest == summary["recommendation_code"]

        # Laporan ringkasan juga membaca penjualan baru.
        from app.services.reports_service import build_report
        report = build_report(db, "sales", date(2025, 12, 25), date(2025, 12, 26), user)
        assert report is not None

        # Ulangi sinkronisasi -> tidak boleh menduplikasi penjualan maupun stok.
        second = sync_uploads_to_operational(
            db, user, ai_id=ai_key, dbf_id=dbf_key, include_weather=False
        )
        assert second["sales_inserted"] == second["sales_updated"] == second["stock_updated"] == 0
        assert second["recommendation_code"] == summary["recommendation_code"]
        assert second["sales_total"] == before_sales + 2


def test_sync_endpoint_weather_and_serialization(kz_archive, client, auth, monkeypatch):
    monkeypatch.setenv("APOTEK_WEATHER_TEST_OFFLINE", "1")
    resp = client.post(
        "/api/imports/sync-operational",
        json={"ai_id": kz_archive[0], "dbf_id": kz_archive[1], "weather": False},
        headers=auth("admin"),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["sales_inserted"] >= 0
    assert body["sales_total"] > 0


def test_daily_correction_and_zero_balance(kz_archive, tmp_path):
    import hashlib
    import sqlite3

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "admin"))

        def sync():
            return sync_uploads_to_operational(
                db, user, ai_id=10, include_latest_dbf_stock=False, include_weather=False,
                include_recommendation=False,
            )

        def revise(qty, returned=False):
            row = dict(TR_STAT="TR", TR_DATE="20251225", TR_CODE="9001", TR_QTTY=str(qty),
                       TR_JUML=str(qty * 10000), TR_TIME="090001", TR_NFAKTUR="A1")
            raw = _make_dbf([row, dict(row, TR_STAT="RT")] if returned else [row])
            digest = hashlib.sha256(raw).digest()
            with sqlite3.connect(tmp_path / "unggahan.sqlite3") as con:
                con.execute("INSERT INTO sources VALUES (?,?)", (digest, zlib.compress(raw)))
                con.execute("UPDATE members SET digest=? WHERE entry=10", (digest,))

        sync()
        sale = db.scalar(select(Sale).where(Sale.transaction_code == "KZ-20251225-9001"))
        assert sale.quantity == 6.5
        revise(9)
        result = sync()
        assert result["sales_updated"] == 1 and result["sales_inserted"] == 0
        assert (sale.quantity, sale.total_price) == (9, 90000)
        assert sync()["sales_updated"] == 0
        revise(9, True)
        assert sync()["sales_updated"] == 1
        assert sale.quantity == sale.total_price == 0
        sale.source = "manual"
        db.commit()
        revise(12)
        assert sync()["sales_updated"] == 0 and sale.quantity == 0
        assert db.scalar(select(Sale).where(Sale.transaction_code == "KZ-20251226-9002"))


def test_non_kz_cannot_supply_sales(kz_archive, tmp_path):
    import sqlite3

    with sqlite3.connect(tmp_path / "unggahan.sqlite3") as con:
        con.execute("UPDATE members SET name='lain.dbf'")
    with SessionLocal() as db, pytest.raises(ValueError, match="KZ"):
        sync_uploads_to_operational(db, db.scalar(select(User)), ai_id=10, include_weather=False)


def test_cash_quantity_matches_daily_model():
    from app.services.operational_sync_service import _cash_number

    assert _cash_number(b"0  30") == 30
    assert _cash_number(b" 2,5 ") == 2.5
    assert _cash_number(b"1.200,50") == 1200.5
    with pytest.raises(ValueError):
        _cash_number(b"NaN")
