"""Regression test iterasi 2 backend Apotek Pahala.

Mencakup: cache sumber JSON tanpa serialisasi objek biner, rate limit
login, revokasi token saat logout dan ganti kata sandi, migrasi kolom baru
pada database lama, backtest rekursif rolling-origin + kalibrasi interval,
dan hitung ulang avg_weekly_demand/min_stock/safety_stock mengikuti data
penjualan.
"""
from __future__ import annotations

import struct
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text

from app.core.ratelimit import reset_rate_limits
from app.database.database import SessionLocal, ensure_schema
from app.ml.backtest import conformal_offsets, offsets_for_horizon
from app.ml.features import build_dataset
from app.ml.trainer import train_and_evaluate
from app.models.models import Medicine, Sale
from app.seed import real_data
from app.services.settings_service import get_model_config

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _reset_limits():
    reset_rate_limits()
    yield
    reset_rate_limits()


def _create_user(client, auth, username: str, password: str) -> dict:
    response = client.post(
        "/api/users",
        headers=auth("admin"),
        json={
            "username": username,
            "full_name": f"Pengguna {username}",
            "email": f"{username}@test.local",
            "password": password,
            "role": "petugas",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _login(client, username: str, password: str):
    return client.post(
        "/api/auth/login", data={"username": username, "password": password}
    )


# ---------------------------------------------------------------------------
# 1. Cache sumber tanpa serialisasi objek biner
# ---------------------------------------------------------------------------

def test_tidak_ada_serialisasi_objek_biner_di_kode_aplikasi():
    needle = "pick" + "le"  # hindari kata itu sendiri di berkas test ini
    offenders = []
    for path in (BACKEND_DIR / "app").rglob("*.py"):
        if needle in path.read_text(encoding="utf-8"):
            offenders.append(str(path.relative_to(BACKEND_DIR)))
    assert offenders == []


def _write_dbf(path: Path, fields: list[tuple[str, int]], rows: list[dict]) -> None:
    header_len = 32 + 32 * len(fields) + 1
    record_len = 1 + sum(length for _, length in fields)
    header = bytearray(32)
    header[0] = 0x03
    header[4:8] = struct.pack("<I", len(rows))
    header[8:10] = struct.pack("<H", header_len)
    header[10:12] = struct.pack("<H", record_len)
    body = bytearray(header)
    for name, length in fields:
        chunk = bytearray(32)
        chunk[: len(name)] = name.encode("ascii")
        chunk[11] = ord("C")
        chunk[16] = length
        body += chunk
    body.append(0x0D)
    for row in rows:
        record = bytearray(b" ")
        for name, length in fields:
            record += str(row.get(name, "")).encode("ascii")[:length].ljust(length, b" ")
        body += record
    body.append(0x1A)
    path.write_bytes(bytes(body))


def test_cache_sumber_json_dan_cache_lama_diabaikan(tmp_path, monkeypatch):
    source = tmp_path / "source"
    cache = tmp_path / "cache"
    source.mkdir()
    cache.mkdir()
    _write_dbf(
        source / "ST010126.DBF",
        [("ST_KODEBR", 8), ("ST_PC", 8)],
        [{"ST_KODEBR": "40100", "ST_PC": "120"}],
    )
    # Berkas cache format lama yang berbahaya harus diabaikan, bukan dimuat.
    (cache / "ST.pkl").write_bytes(b"bukan data yang boleh dimuat")
    monkeypatch.setattr(real_data, "SOURCE_DIR", source)
    monkeypatch.setattr(real_data, "CACHE_DIR", cache)

    rows = real_data.load_source_rows("ST")
    assert rows == [(date(2026, 1, 1), {"ST_KODEBR": "40100", "ST_PC": "120"})]
    assert (cache / "ST.json").exists()

    # Panggilan kedua membaca cache JSON walau DBF sudah hilang.
    (source / "ST010126.DBF").unlink()
    assert real_data.load_source_rows("ST") == rows

    # Cache JSON rusak -> dibaca ulang dari DBF, bukan meledak/memuat biner.
    (cache / "ST.json").write_text("{rusak", encoding="utf-8")
    # Folder sumber ada tetapi DBF kosong: hasil baca ulang daftar kosong,
    # dan cache ditulis ulang dalam format JSON yang valid.
    assert real_data.load_source_rows("ST") == []
    assert real_data.load_source_rows("ST") == []


# ---------------------------------------------------------------------------
# 2. Rate limit + revokasi token
# ---------------------------------------------------------------------------

def test_login_gagal_beruntun_dibatasi_429(client, auth):
    _create_user(client, auth, "probe_ratelimit", "probe-password-123")
    for _ in range(5):
        response = _login(client, "probe_ratelimit", "salah-terus")
        assert response.status_code == 401
    blocked = _login(client, "probe_ratelimit", "salah-terus")
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    # Bahkan kata sandi benar ditolak selama jendela batas belum lewat.
    assert _login(client, "probe_ratelimit", "probe-password-123").status_code == 429
    # Pengguna lain dari IP yang sama tidak ikut terkunci pada batas per akun.
    assert _login(client, "petugas", "pytest-petugas-password").status_code == 200


def test_token_lama_ditolak_setelah_logout(client, auth):
    _create_user(client, auth, "probe_logout", "probe-password-123")
    token_a = _login(client, "probe_logout", "probe-password-123").json()["access_token"]
    token_b = _login(client, "probe_logout", "probe-password-123").json()["access_token"]
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}
    assert client.get("/api/auth/me", headers=headers_a).status_code == 200
    assert client.post("/api/auth/logout", headers=headers_a).status_code == 200
    assert client.get("/api/auth/me", headers=headers_a).status_code == 401
    # Sesi lain pengguna yang sama tetap berlaku (revokasi per token).
    assert client.get("/api/auth/me", headers=headers_b).status_code == 200


def test_token_lama_ditolak_setelah_ganti_kata_sandi(client, auth):
    _create_user(client, auth, "probe_ganti", "probe-password-123")
    token_old = _login(client, "probe_ganti", "probe-password-123").json()["access_token"]
    token_other = _login(client, "probe_ganti", "probe-password-123").json()["access_token"]
    response = client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {token_old}"},
        json={"old_password": "probe-password-123", "new_password": "probe-baru-456"},
    )
    assert response.status_code == 200, response.text
    token_new = response.json()["access_token"]
    assert client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {token_old}"}
    ).status_code == 401
    assert client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {token_other}"}
    ).status_code == 401
    assert client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {token_new}"}
    ).status_code == 200
    assert _login(client, "probe_ganti", "probe-password-123").status_code == 401
    assert _login(client, "probe_ganti", "probe-baru-456").status_code == 200


def test_peran_dan_penolakan_401_403_tetap_jalan(client, auth):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers=auth("admin")).status_code == 200
    assert client.get("/api/auth/me", headers=auth("petugas")).status_code == 200
    assert client.post(
        "/api/settings/database/backup", headers=auth("petugas")
    ).status_code == 403


def test_migrasi_kolom_baru_aman_untuk_database_lama(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'lama.db'}")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(60))"
        ))
        connection.execute(text(
            "CREATE TABLE medicines (id INTEGER PRIMARY KEY, code VARCHAR(30))"
        ))
        connection.execute(text(
            "CREATE TABLE model_evaluations (id INTEGER PRIMARY KEY)"
        ))
        connection.execute(text("INSERT INTO users VALUES (1, 'lama')"))
        connection.execute(text("INSERT INTO medicines VALUES (1, 'OBT-1')"))
    ensure_schema(bind=engine)
    ensure_schema(bind=engine)  # idempoten
    with engine.connect() as connection:
        user = connection.execute(
            text("SELECT username, token_version FROM users")
        ).one()
        medicine = connection.execute(
            text(
                "SELECT avg_weekly_demand, stock_thresholds_auto, cost_price "
                "FROM medicines"
            )
        ).one()
        tables = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            )
        }
    assert user == ("lama", 0)
    assert medicine == (0.0, 1, 0.0)
    assert "revoked_tokens" in tables


# ---------------------------------------------------------------------------
# 3. Backtest rekursif + kalibrasi interval
# ---------------------------------------------------------------------------

def test_kalibrasi_conformal_dan_lebar_naik_dengan_horizon():
    residuals = [float(value) for value in range(-50, 51, 5)]
    low, high = conformal_offsets(residuals)
    assert low < 0 < high
    offsets, method = offsets_for_horizon(None, residuals, 4)
    assert method.startswith("fallback_conformal")
    widths = [high_ - low_ for low_, high_ in offsets]
    assert widths == sorted(widths)
    assert widths[-1] > widths[0]


def test_backtest_rekursif_tanpa_kebocoran_dan_interval_terkalibrasi(ids):
    with SessionLocal() as db:
        bundle = build_dataset(db, ids["medicine_1"])
        config = get_model_config(db)
    result = train_and_evaluate(bundle, config, horizon=4, primary_model="auto")
    recursive = result["recursive_backtest"]
    assert recursive is not None and recursive["available"]
    assert recursive["origins"] >= 8
    assert len(recursive["per_horizon"]) == 4
    # Origin pertama berada di wilayah uji, bukan wilayah latih/validasi.
    assert recursive["first_origin"] >= result["test_start"].date().isoformat()
    widths = [row["interval_width"] for row in recursive["per_horizon"]]
    assert widths == sorted(widths)
    for row in recursive["per_horizon"]:
        assert row["wape"] is not None and row["wape"] >= 0
        assert row["baseline_wape"] is not None
        assert 0.0 <= row["coverage_holdout"] <= 1.0
    assert 0.0 <= recursive["aggregate"]["coverage_holdout"] <= 1.0
    assert result["interval_method"].startswith("split_conformal")
    forecast = result["forecast"]
    forecast_widths = (forecast["upper_bound"] - forecast["lower_bound"]).tolist()
    assert forecast_widths == sorted(forecast_widths)
    assert (forecast["lower_bound"] <= forecast["predicted"]).all()
    assert (forecast["predicted"] <= forecast["upper_bound"]).all()


def test_payload_prediksi_api_menyertakan_backtest_rekursif(client, auth, ids):
    response = client.post(
        "/api/predictions/run",
        headers=auth("admin"),
        json={"medicine_id": ids["medicine_1"], "horizon_weeks": 4,
              "model_name": "auto", "save": True},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["recursive_backtest"]["available"] is True
    assert payload["interval_method"].startswith("split_conformal")
    widths = [
        row["upper_bound"] - row["lower_bound"] for row in payload["forecast"]
    ]
    assert widths == sorted(widths)
    # Run tersimpan juga membawa metrik yang sama (tanpa breaking change).
    latest = client.get(
        "/api/predictions/latest",
        headers=auth("admin"),
        params={"medicine_id": ids["medicine_1"]},
    )
    assert latest.status_code == 200
    assert latest.json()["recursive_backtest"]["available"] is True


# ---------------------------------------------------------------------------
# 4. avg_weekly_demand / min_stock / safety_stock mengikuti penjualan
# ---------------------------------------------------------------------------

def test_statistik_permintaan_berubah_mengikuti_penjualan_baru(client, auth):
    created = client.post(
        "/api/medicines",
        headers=auth("admin"),
        json={
            "code": "TEST-ITER2", "name": "Obat Iterasi Dua", "category": "Uji",
            "unit": "Strip", "price": 1000, "min_stock": 0, "safety_stock": 0,
            "system_stock": 500, "physical_stock": 500,
        },
    )
    assert created.status_code == 201, created.text
    medicine = created.json()
    assert medicine["stock_thresholds_auto"] is True
    assert medicine["avg_weekly_demand"] == 0

    with SessionLocal() as db:
        anchor = db.scalar(select(Sale.sale_date).order_by(Sale.sale_date.desc()))
    monday = anchor - timedelta(days=anchor.weekday())

    def add_sale(code: str, day: date, quantity: int):
        response = client.post(
            "/api/sales",
            headers=auth("admin"),
            json={
                "transaction_code": code,
                "sale_date": day.isoformat(),
                "medicine_id": medicine["id"],
                "quantity": quantity,
                "unit_price": 1000,
            },
        )
        assert response.status_code == 201, response.text

    # 12 pekan x 10 unit -> rata-rata 10, min ceil(12), safety ceil(8).
    for week in range(12):
        add_sale(f"ITER2-{week:02d}", monday - timedelta(weeks=11 - week), 10)
    after = client.get(f"/api/medicines/{medicine['id']}", headers=auth("admin")).json()
    assert after["avg_weekly_demand"] == 10.0
    assert after["min_stock"] == 12
    assert after["safety_stock"] == 8

    # Penjualan besar pada pekan jangkar menaikkan ketiganya.
    add_sale("ITER2-BESAR", monday, 120)
    raised = client.get(f"/api/medicines/{medicine['id']}", headers=auth("admin")).json()
    assert raised["avg_weekly_demand"] == 20.0
    assert raised["min_stock"] == 24
    assert raised["safety_stock"] == 16

    # Pengeditan manual ambang mematikan mode otomatis; rata-rata tetap jalan.
    updated = client.put(
        f"/api/medicines/{medicine['id']}",
        headers=auth("admin"),
        json={"min_stock": 99, "safety_stock": 88},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["stock_thresholds_auto"] is False
    add_sale("ITER2-BESAR-2", monday, 120)
    manual = client.get(f"/api/medicines/{medicine['id']}", headers=auth("admin")).json()
    assert manual["avg_weekly_demand"] == 30.0
    assert manual["min_stock"] == 99
    assert manual["safety_stock"] == 88

    with SessionLocal() as db:
        row = db.get(Medicine, medicine["id"])
        assert row.avg_weekly_demand == 30.0
