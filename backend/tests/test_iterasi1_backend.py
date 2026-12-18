"""Regression test backend iterasi 1 (18 Desember 2026).

Mencakup perbaikan restore database, seed akun lewat environment
variable, secret JWT dari APOTEK_SECRET_KEY, dan kejujuran ML
(pemilihan model pada validasi + baseline seasonal-naive).
"""
from __future__ import annotations

import os
import stat

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api import settings as settings_api
from app.core import config as config_module
from app.core.config import BACKUP_DIR
from app.core.security import verify_password
from app.database.database import Base
from app.ml.features import FEATURE_COLUMNS, DatasetBundle
from app.ml.trainer import BASELINE_NAME, MODEL_LABELS, compute_metrics, train_and_evaluate
from app.seed.real_data import _create_users, _initial_admin_credentials


def _make_backup(client, auth) -> bytes:
    response = client.post("/api/settings/database/backup", headers=auth("admin"))
    assert response.status_code == 200, response.text
    path = BACKUP_DIR / response.json()["file"]
    assert path.exists()
    return path.read_bytes()


def test_restore_backup_sendiri_berhasil(client, auth):
    """Bug lama: restore berkas valid selalu gagal (koneksi tertutup)."""
    content = _make_backup(client, auth)
    response = client.post(
        "/api/settings/database/restore",
        headers=auth("admin"),
        params={"confirm": "true"},
        files={"file": ("backup.db", content, "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["backup_before_restore"]
    assert (BACKUP_DIR / payload["backup_before_restore"]).exists()
    assert payload["restored_size_bytes"] == len(content)
    # Database hasil restore tetap dapat dipakai masuk dan membaca data.
    login = client.post(
        "/api/auth/login",
        data={"username": "admin", "password": "pytest-admin-password"},
    )
    assert login.status_code == 200, login.text
    medicines = client.get("/api/medicines", headers=auth("admin"))
    assert medicines.status_code == 200
    assert len(medicines.json()) >= 2


def test_restore_butuh_konfirmasi_dan_admin(client, auth):
    content = _make_backup(client, auth)
    no_confirm = client.post(
        "/api/settings/database/restore",
        headers=auth("admin"),
        files={"file": ("backup.db", content, "application/octet-stream")},
    )
    assert no_confirm.status_code == 400
    forbidden = client.post(
        "/api/settings/database/restore",
        headers=auth("petugas"),
        params={"confirm": "true"},
        files={"file": ("backup.db", content, "application/octet-stream")},
    )
    assert forbidden.status_code == 403


def test_restore_menolak_bukan_sqlite(client, auth):
    response = client.post(
        "/api/settings/database/restore",
        headers=auth("admin"),
        params={"confirm": "true"},
        files={"file": ("palsu.db", b"bukan database" * 1000, "application/octet-stream")},
    )
    assert response.status_code == 400


def test_restore_menolak_berkas_terlalu_besar(client, auth, monkeypatch):
    monkeypatch.setattr(settings_api, "MAX_RESTORE_MB", 0)
    response = client.post(
        "/api/settings/database/restore",
        headers=auth("admin"),
        params={"confirm": "true"},
        files={"file": ("besar.db", b"x" * 8192, "application/octet-stream")},
    )
    assert response.status_code == 413


def test_restore_batal_bila_backup_pra_restore_gagal(client, auth, monkeypatch):
    content = _make_backup(client, auth)

    def gagal(*_args, **_kwargs):
        raise OSError("disk penuh (simulasi)")

    monkeypatch.setattr(settings_api, "_sqlite_backup", gagal)
    response = client.post(
        "/api/settings/database/restore",
        headers=auth("admin"),
        params={"confirm": "true"},
        files={"file": ("backup.db", content, "application/octet-stream")},
    )
    assert response.status_code == 500
    assert "dibatalkan" in response.json()["detail"]
    # Database aktif tidak berubah: login lama tetap berhasil.
    login = client.post(
        "/api/auth/login",
        data={"username": "admin", "password": "pytest-admin-password"},
    )
    assert login.status_code == 200


def test_seed_admin_dari_environment(monkeypatch):
    monkeypatch.setenv("APOTEK_ADMIN_USERNAME", "admin-uji")
    monkeypatch.setenv("APOTEK_ADMIN_PASSWORD", "kata-sandi-uji-env")
    username, password, generated = _initial_admin_credentials()
    assert username == "admin-uji"
    assert password == "kata-sandi-uji-env"
    assert generated is False


def test_seed_admin_tanpa_env_memakai_password_acak(monkeypatch):
    monkeypatch.delenv("APOTEK_ADMIN_USERNAME", raising=False)
    monkeypatch.delenv("APOTEK_ADMIN_PASSWORD", raising=False)
    username, password, generated = _initial_admin_credentials()
    _, password_lain, _ = _initial_admin_credentials()
    assert username == "admin"
    assert generated is True
    assert len(password) >= 20
    assert password != password_lain


def test_create_users_env_idempoten_tanpa_petugas_bawaan(monkeypatch):
    monkeypatch.setenv("APOTEK_ADMIN_USERNAME", "admin-seed")
    monkeypatch.setenv("APOTEK_ADMIN_PASSWORD", "kata-sandi-seed-uji")
    monkeypatch.delenv("APOTEK_PETUGAS_PASSWORD", raising=False)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        admin, petugas = _create_users(db)
        db.commit()
        assert admin.username == "admin-seed"
        assert verify_password("kata-sandi-seed-uji", admin.password_hash)
        assert petugas is None
        admin_lagi, _ = _create_users(db)
        assert admin_lagi.id == admin.id


def test_secret_dari_apotek_secret_key(monkeypatch):
    monkeypatch.setenv("APOTEK_SECRET_KEY", "nilai-uji-secret-env")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    assert config_module._load_secret() == "nilai-uji-secret-env"


def test_secret_fallback_berkas_terbatas(monkeypatch, tmp_path):
    monkeypatch.delenv("APOTEK_SECRET_KEY", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    secret_file = tmp_path / "secret.key"
    monkeypatch.setattr(config_module, "_SECRET_FILE", secret_file)
    first = config_module._load_secret()
    assert first
    assert secret_file.exists()
    if os.name == "posix":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert config_module._load_secret() == first


def _synthetic_bundle(weeks: int = 180) -> DatasetBundle:
    index = pd.date_range("2022-01-03", periods=weeks, freq="7D", name="week")
    rng = np.random.default_rng(7)
    demand = 100 + 20 * np.sin(np.arange(weeks) * 2 * np.pi / 52) + rng.normal(0, 5, weeks)
    frame = pd.DataFrame({"demand": demand}, index=index)
    for column in FEATURE_COLUMNS:
        frame[column] = frame["demand"].shift(1)
    frame["lag_52"] = frame["demand"].shift(52)
    frame = frame.dropna().copy()
    return DatasetBundle(
        features=frame,
        weekly=frame[["demand"]].copy(),
        last_week=frame.index.max(),
        weather_weekly=pd.DataFrame(columns=["temperature", "rainfall", "humidity"]),
    )


def test_auto_memilih_di_validasi_dan_baseline_dihitung():
    bundle = _synthetic_bundle()
    config = {
        "primary_model": "auto",
        "n_estimators": 16,
        "max_depth": 4,
        "min_samples_leaf": 2,
        "random_state": 42,
        "test_ratio": 0.2,
        "n_jobs": 1,
    }
    result = train_and_evaluate(bundle, config, horizon=4)
    assert result["selection_basis"] == "validation_wape"
    assert result["validation_size"] == result["test_size"]
    assert result["validation_end"] < result["test_start"]
    expected = min(
        MODEL_LABELS,
        key=lambda name: (
            result["validation_metrics"][name]["wape"],
            result["validation_metrics"][name]["mae"],
        ),
    )
    assert result["primary_model"] == expected
    assert BASELINE_NAME in result["metrics"]
    assert BASELINE_NAME in result["validation_metrics"]
    test = bundle.features.iloc[-result["test_size"]:]
    expected_baseline = compute_metrics(
        test["demand"].to_numpy(dtype=float),
        np.maximum(0, test["lag_52"].to_numpy(dtype=float)),
    )
    assert result["baseline"]["test_metrics"]["wape"] == expected_baseline["wape"]
    for name in MODEL_LABELS:
        assert result["metrics"][name]["validation_wape"] == (
            result["validation_metrics"][name]["wape"]
        )
        assert result["metrics"][name]["accuracy_indikatif"] is not None


def test_dashboard_accuracy_indikatif(client, auth):
    response = client.get("/api/dashboard/overview", headers=auth("admin"))
    assert response.status_code == 200, response.text
    kpis = response.json()["kpis"]
    assert "accuracy_indikatif" in kpis
    assert kpis["accuracy_indikatif"] == kpis["accuracy"]


def test_prediction_auto_menyertakan_validasi_dan_baseline(client, auth, ids):
    response = client.post(
        "/api/predictions/run",
        headers=auth("admin"),
        json={"medicine_id": ids["medicine_1"], "horizon_weeks": 4, "model_name": "auto"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["selection_basis"] == "validation_wape"
    assert payload["validation_size"] == payload["test_size"]
    assert payload["baseline"]["name"] == BASELINE_NAME
    assert BASELINE_NAME in payload["metrics"]
    comparison = client.get(
        "/api/predictions/comparison",
        headers=auth("admin"),
        params={"medicine_id": ids["medicine_1"]},
    )
    assert comparison.status_code == 200
    labels = {row["model_name"]: row["model_label"] for row in comparison.json()}
    assert labels[BASELINE_NAME].startswith("Baseline Seasonal-Naive")
