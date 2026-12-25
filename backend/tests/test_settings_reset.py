"""Tes fitur Reset Data di Pengaturan: konfirmasi, backup otomatis, akun tetap ada."""
from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import func, select

from app.api.settings import _sqlite_backup
from app.core.config import BACKUP_DIR, DB_PATH
from app.database.database import SessionLocal, engine
from app.models.models import (
    ActivityLog,
    Inventory,
    Medicine,
    ProcurementRecommendation,
    Sale,
    User,
    WeatherData,
)


@pytest.fixture
def preserve_db():
    snapshot = DB_PATH.with_name(f"test_keep_snapshot_{id(DB_PATH)}.db")
    _sqlite_backup(DB_PATH, snapshot)
    try:
        yield snapshot
    finally:
        engine.dispose()
        _sqlite_backup(snapshot, DB_PATH)
        snapshot.unlink(missing_ok=True)


def test_reset_requires_admin_and_confirm_and_empties_data(client, auth, preserve_db):
    # Petugas tidak boleh reset.
    r = client.post("/api/settings/database/reset?confirm=true", headers=auth("petugas"))
    assert r.status_code in (401, 403)

    # Tanpa confirm=true ditolak, data tetap utuh.
    with SessionLocal() as db:
        sales_before = db.scalar(select(func.count()).select_from(Sale)) or 0
        users_before = db.scalar(select(func.count()).select_from(User)) or 0
    assert sales_before > 0
    r400 = client.post("/api/settings/database/reset", headers=auth("admin"))
    assert r400.status_code == 400
    with SessionLocal() as db:
        assert (db.scalar(select(func.count()).select_from(Sale)) or 0) == sales_before

    # Dengan konfirmasi: berhasil, membuat backup berisi data lama, dan tabel operasional kosong.
    resp = client.post("/api/settings/database/reset?confirm=true", headers=auth("admin"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    backup_name = body.get("backup_before_reset")
    assert backup_name and backup_name.startswith("before_reset_")
    backup_path = BACKUP_DIR / backup_name
    assert backup_path.exists() and backup_path.stat().st_size > 0

    with sqlite3.connect(backup_path) as con:
        assert (con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] or 0) >= sales_before

    with SessionLocal() as db:
        for model in (Sale, Medicine, Inventory, WeatherData, ProcurementRecommendation):
            assert (db.scalar(select(func.count()).select_from(model)) or 0) == 0
        # Akun dan pengaturan sesi tidak ikut terhapus; jejak aktivitas berisi catatan reset.
        assert (db.scalar(select(func.count()).select_from(User)) or 0) == users_before
        logs = [row[0] for row in db.execute(select(ActivityLog.description)).all()]
        assert any("di-reset" in text for text in logs)

    # Sesi admin masih berlaku tanpa perlu login ulang.
    me = client.get("/api/auth/me", headers=auth("admin"))
    assert me.status_code == 200 and me.json()["username"] == "admin"
