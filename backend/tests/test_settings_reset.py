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


def test_restore_uploads_and_daily_cache(client, auth, preserve_db, tmp_path, monkeypatch):
    from app.api import settings
    from contextlib import closing
    import zipfile

    monkeypatch.setattr(settings, "STORAGE_DIR", tmp_path)
    path = tmp_path / "unggahan.sqlite3"
    cache = tmp_path / "harian" / ("a"*64 + ".json")
    cache.parent.mkdir()
    cache.write_text("{}")
    with closing(sqlite3.connect(path)) as con:
        con.executescript("""
            CREATE TABLE history(id,kind,title,saved,items,result,fingerprint);
            CREATE TABLE members(entry,name,digest);
            CREATE TABLE sources(digest,raw);
            INSERT INTO history VALUES(1,'ai','Data Penjualan Perhari',1,1,1,1);
            INSERT INTO members VALUES(1,'KZ251225.001',1);
            INSERT INTO sources VALUES(1,'raw');
        """)
    headers = auth("admin")
    response = client.post("/api/settings/database/reset?confirm=true", headers=headers)
    assert response.status_code == 200, response.text
    backup = BACKUP_DIR / response.json()["backup_before_reset"]
    assert zipfile.is_zipfile(backup) and not cache.exists()
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT count(*) FROM history").fetchone() == (0,)
    response = client.post("/api/settings/database/restore?confirm=true", headers=headers,
                           files={"file": (backup.name, backup.read_bytes())})
    assert response.status_code == 200, response.text
    assert cache.read_text() == "{}"
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT raw FROM sources").fetchone() == ("raw",)
        assert con.execute("SELECT title FROM history").fetchone() == ("Data Penjualan Perhari",)


def test_reset_blocked_if_archive_invalid(client, auth, preserve_db, tmp_path, monkeypatch):
    from app.api import settings

    monkeypatch.setattr(settings, "STORAGE_DIR", tmp_path)
    path = tmp_path / "unggahan.sqlite3"
    path.touch()
    with SessionLocal() as db:
        count = db.scalar(select(func.count()).select_from(Sale))
    response = client.post("/api/settings/database/reset?confirm=true", headers=auth("admin"))
    assert response.status_code == 500
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Sale)) == count


def test_sync_excludes_simultaneous_reset(client, auth):
    from app.core.profile_lock import exclusive_profile
    from contextlib import contextmanager

    with contextmanager(exclusive_profile)():
        r = client.post("/api/settings/database/reset?confirm=true", headers=auth("admin"))
        assert r.status_code == 409


def test_invalid_zip_does_not_replace_profile(client, auth, tmp_path):
    import zipfile

    invalid = tmp_path / "invalid.zip"
    with zipfile.ZipFile(invalid, "w") as z:
        z.writestr("apotek.db", "invalid")
        z.writestr("unggahan.sqlite3", "invalid")
        z.writestr("../outside.json", "{}")
    response = client.post("/api/settings/database/restore?confirm=true", headers=auth("admin"),
                           files={"file": (invalid.name, invalid.read_bytes())})
    assert response.status_code == 400
    assert client.get("/api/settings", headers=auth("admin")).status_code == 200
