"""Pengaturan model, pengadaan, tampilan, database, dan informasi aplikasi."""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import (
    APP_NAME,
    APP_SUBTITLE,
    APP_VERSION,
    APP_YEAR,
    BACKUP_DIR,
    DATABASE_URL,
    DB_PATH,
    DEVELOPER,
    MAX_RESTORE_MB,
    ROOT_DIR,
)
from app.core.deps import get_current_user, require_admin
from app.core.ratelimit import check_sensitive_action
from app.database.database import engine, ensure_schema, get_db
from app.models.models import (
    ActivityLog,
    ApplicationSetting,
    ImportBatch,
    Inventory,
    InventoryMovement,
    Medicine,
    ModelEvaluation,
    Notification,
    PredictionResult,
    PredictionRun,
    ProcurementItem,
    ProcurementReceipt,
    ProcurementReceiptItem,
    ProcurementRecommendation,
    Sale,
    User,
    WeatherData,
)
from app.schemas.schemas import (
    ModelSettings,
    ProcurementSettings,
    ProfileUpdate,
    SettingUpdate,
)
from app.services.activity_service import log_activity
from app.services.settings_service import (
    get_display_config,
    get_json,
    get_model_config,
    get_procurement_config,
    set_json,
)

router = APIRouter(prefix="/settings", tags=["Pengaturan"])


def app_info() -> dict:
    return {
        "name": APP_NAME,
        "subtitle": APP_SUBTITLE,
        "tagline": "Solusi Analitik untuk Persediaan Obat yang Lebih Tepat",
        "version": APP_VERSION,
        "year": APP_YEAR,
        "developer": DEVELOPER,
        "technology": [
            "Python", "FastAPI", "SQLAlchemy", "SQLite",
            "Qt (PySide) desktop", "React + TypeScript + Tailwind (mobile web)",
            "scikit-learn (Random Forest, Decision Tree, Linear Regression)", "Recharts", "ReportLab", "OpenPyXL",
        ],
        "roles": ["Admin", "Petugas"],
        "modules": [
            "Ringkasan Dashboard", "Prediksi Permintaan", "Data Penjualan", "Data Cuaca",
            "Manajemen Stok", "Rekomendasi Pengadaan", "Laporan", "Pengaturan",
        ],
    }


def database_info(db: Session) -> dict:
    sizes = {}
    for path in (DB_PATH, Path(f"{DB_PATH}-wal")):
        if path.exists():
            sizes[path.name] = path.stat().st_size
    counts = {
        "users": db.scalar(select(func.count()).select_from(User)) or 0,
        "medicines": db.scalar(select(func.count()).select_from(Medicine)) or 0,
        "sales": db.scalar(select(func.count()).select_from(Sale)) or 0,
        "weather_days": db.scalar(select(func.count()).select_from(WeatherData)) or 0,
        "prediction_runs": db.scalar(select(func.count()).select_from(PredictionRun)) or 0,
    }
    return {
        "path": str(DB_PATH),
        "relative_path": str(DB_PATH.relative_to(ROOT_DIR)) if DB_PATH.is_relative_to(ROOT_DIR) else str(DB_PATH),
        "size_bytes": sum(sizes.values()),
        "size_label": f"{sum(sizes.values()) / (1024 * 1024):.2f} MB",
        "connected": DB_PATH.exists(),
        "engine": "SQLite",
        "counts": counts,
        "last_modified": datetime.fromtimestamp(DB_PATH.stat().st_mtime, tz=timezone.utc).isoformat() if DB_PATH.exists() else None,
    }


def list_backups() -> list[dict]:
    backups = []
    for path in sorted(BACKUP_DIR.glob("*.db"), key=lambda item: item.stat().st_mtime, reverse=True):
        backups.append({
            "name": path.name,
            "path": str(path),
            "size_bytes": path.stat().st_size,
            "size_label": f"{path.stat().st_size / (1024 * 1024):.2f} MB",
            "created_at": datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(),
        })
    return backups


@router.get("", summary="Seluruh pengaturan")
def get_settings(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    is_admin = bool(user.role and user.role.name.lower() == "admin")
    info = database_info(db)
    if is_admin:
        database_payload = info
        backup_payload = list_backups()
    else:
        # Jangan bocorkan path berkas database/backup kepada non-admin.
        database_payload = {
            key: info.get(key)
            for key in ("engine", "size_label", "counts", "last_modified")
            if key in info
        }
        backup_payload = []
    return {
        "model": get_model_config(db),
        "procurement": get_procurement_config(db),
        "display": {
            **get_display_config(db),
            "user_theme": user.theme,
            "user_font_scale": user.font_scale,
        },
        "database": database_payload,
        "dataset": get_json(db, "data_source", {}),
        "backups": backup_payload,
        "app": app_info(),
        "profile": {
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "email": user.email,
            "role": user.role.name if user.role else "",
        },
    }


@router.put("/model", summary="Simpan parameter model (Admin)")
def update_model(payload: ModelSettings, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    set_json(db, "model_settings", payload.model_dump())
    log_activity(db, admin, "settings", "Parameter model diperbarui.", "settings", None)
    db.commit()
    return {"message": "Parameter model disimpan.", "model": payload.model_dump()}


@router.put("/procurement", summary="Simpan asumsi pengadaan (Admin)")
def update_procurement(payload: ProcurementSettings, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    set_json(db, "procurement_settings", payload.model_dump())
    log_activity(db, admin, "settings", "Asumsi pengadaan diperbarui.", "settings", None)
    db.commit()
    return {"message": "Asumsi pengadaan disimpan.", "procurement": payload.model_dump()}


@router.put("/display", summary="Simpan preferensi tampilan")
def update_display(payload: ProfileUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if payload.theme:
        user.theme = payload.theme
        display = get_display_config(db)
        display["theme"] = payload.theme
        set_json(db, "display_settings", display)
    if payload.font_scale:
        user.font_scale = payload.font_scale
        display = get_display_config(db)
        display["font_scale"] = payload.font_scale
        set_json(db, "display_settings", display)
    db.commit()
    return {"message": "Preferensi tampilan disimpan.", "theme": user.theme, "font_scale": user.font_scale}


@router.put("/profile", summary="Perbarui profil")
def update_profile(payload: ProfileUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if payload.full_name:
        user.full_name = payload.full_name.strip()
    if payload.email is not None:
        user.email = payload.email
    if payload.theme:
        user.theme = payload.theme
    if payload.font_scale:
        user.font_scale = payload.font_scale
    log_activity(db, user, "account", "Profil pengguna diperbarui.", "user", user.id)
    db.commit()
    return {"message": "Profil berhasil diperbarui."}


@router.get("/app-info", summary="Informasi aplikasi")
def get_app_info():
    return app_info()


@router.get("/database/backups", summary="Daftar backup")
def backups(_: User = Depends(require_admin)):
    return list_backups()


def _sqlite_backup(source_path: Path, target_path: Path) -> None:
    """Salin database SQLite secara konsisten memakai Online Backup API."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
    try:
        destination = sqlite3.connect(target_path)
        try:
            with destination:
                source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()


def _validate_restore_file(path: Path) -> None:
    """Validasi berkas restore dalam satu koneksi yang ditutup rapi.

    Bug lama: koneksi ditutup setelah integrity check lalu dipakai lagi
    untuk memeriksa kolom, sehingga restore berkas valid selalu gagal
    dengan "Cannot operate on a closed database".
    """
    with path.open("rb") as handle:
        header = handle.read(16)
    if header != b"SQLite format 3\x00":
        raise HTTPException(status_code=400, detail="Berkas bukan database SQLite yang valid.")
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            check = connection.execute("PRAGMA integrity_check").fetchone()
            if not check or check[0] != "ok":
                raise HTTPException(
                    status_code=400,
                    detail="Berkas database rusak (integrity check gagal).",
                )
            tables = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()}
            required_tables = {"users", "medicines", "sales", "weather_data", "inventory"}
            if not required_tables.issubset(tables):
                raise HTTPException(
                    status_code=400,
                    detail="Berkas bukan database Apotek Pahala yang valid.",
                )
            required_columns = {
                "medicines": {"code", "name"},
                "sales": {"sale_date", "quantity", "medicine_id"},
                "weather_data": {"weather_date", "temperature"},
            }
            for table_name, columns in required_columns.items():
                actual = {
                    row[1]
                    for row in connection.execute(f"PRAGMA table_info({table_name})").fetchall()
                }
                if not columns.issubset(actual):
                    raise HTTPException(
                        status_code=400,
                        detail="Skema database tidak cocok dengan versi aplikasi.",
                    )
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise HTTPException(
            status_code=400, detail=f"Berkas database tidak dapat dibaca: {exc}"
        ) from exc


@router.post("/database/backup", summary="Buat backup database (Admin)")
def backup_database(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    check_sensitive_action(admin.id, "database_backup")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"apotek_pahala_{datetime.now():%Y%m%d_%H%M%S_%f}.db"
    try:
        _sqlite_backup(DB_PATH, target)
    except sqlite3.Error as exc:
        raise HTTPException(status_code=500, detail=f"Backup gagal: {exc}") from exc
    log_activity(db, admin, "backup", f"Backup database dibuat: {target.name}.", "database", None)
    db.commit()
    return {"message": "Backup berhasil dibuat.", "file": target.name, "size_label": f"{target.stat().st_size / (1024 * 1024):.2f} MB"}


# Urutan penghapusan dari tabel anak ke tabel induk agar foreign key tidak dilanggar.
_RESET_MODEL_ORDER = (
    ProcurementReceiptItem,
    ProcurementReceipt,
    ProcurementItem,
    ProcurementRecommendation,
    PredictionResult,
    ModelEvaluation,
    PredictionRun,
    InventoryMovement,
    Inventory,
    Sale,
    WeatherData,
    Medicine,
    ImportBatch,
    Notification,
    ActivityLog,
)


@router.post("/database/reset", summary="Reset seluruh data aplikasi (Admin)")
def reset_database(
    confirm: bool = False,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Kosongkan data operasional, model, dan riwayat unggahan tanpa menghapus akun."""
    check_sensitive_action(admin.id, "database_reset")
    if not confirm:
        raise HTTPException(
            status_code=400,
            detail="Konfirmasi reset diperlukan. Data tidak dihapus tanpa konfirmasi.",
        )

    # Backup otomatis wajib berhasil sebelum satu baris pun dihapus.
    backup_path: Path | None = None
    if DB_PATH.exists():
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        backup_path = BACKUP_DIR / f"before_reset_{datetime.now():%Y%m%d_%H%M%S_%f}.db"
        try:
            _sqlite_backup(DB_PATH, backup_path)
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Backup pra-reset gagal sehingga reset dibatalkan: {exc}",
            ) from exc

    try:
        db.expire_all()
        deleted: dict[str, int] = {}
        for model in _RESET_MODEL_ORDER:
            result = db.execute(delete(model))
            count = result.rowcount if result.rowcount and result.rowcount > 0 else 0
            deleted[model.__tablename__] = count
        db.commit()
        # Bersihkan cache hasil recompute agar tidak menahan referensi lama.
        db.expire_all()
        log_activity(
            db, admin, "database",
            f"Data aplikasi di-reset oleh {admin.full_name}. Backup otomatis: {backup_path.name if backup_path else '-'}",
            "database", None,
        )
        db.commit()
        # Rapikan file SQLite agar ukuran di Pengaturan langsung mencerminkan data yang kosong.
        try:
            with sqlite3.connect(DB_PATH, timeout=60) as vacuum_con:
                vacuum_con.execute("VACUUM")
        except sqlite3.Error:
            pass
        return {
            "message": "Data aplikasi berhasil dikosongkan. Anda dapat mulai menambahkan data dari awal.",
            "backup_before_reset": backup_path.name if backup_path else None,
            "deleted": deleted,
        }
    except Exception:
        db.rollback()
        raise


@router.post("/database/restore", summary="Restore database (Admin)")
async def restore_database(
    file: UploadFile = File(...),
    confirm: bool = False,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    check_sensitive_action(admin.id, "database_restore")
    if not confirm:
        raise HTTPException(status_code=400, detail="Konfirmasi restore diperlukan. Centang konfirmasi terlebih dahulu.")
    if not file.filename or not file.filename.lower().endswith(".db"):
        raise HTTPException(status_code=400, detail="Berkas restore harus berekstensi .db.")

    max_bytes = MAX_RESTORE_MB * 1024 * 1024
    fd, temp_name = tempfile.mkstemp(prefix="apotek_restore_", suffix=".db")
    temp_path = Path(temp_name)
    total = 0
    try:
        # Baca mengalir dengan batas ukuran agar unggahan raksasa tidak
        # memenuhi memori/disk.
        with os.fdopen(fd, "wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Berkas restore melebihi batas {MAX_RESTORE_MB} MB.",
                    )
                handle.write(chunk)
        if total < 4096:
            raise HTTPException(status_code=400, detail="Berkas database tidak valid.")
        _validate_restore_file(temp_path)

        # Backup otomatis sebelum menimpa database aktif. Bila backup
        # pra-restore gagal, restore DIBATALKAN agar data aktif tidak
        # hilang tanpa jalan kembali (perilaku lama menelan error ini).
        backup_path: Path | None = None
        if DB_PATH.exists():
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            backup_path = BACKUP_DIR / f"before_restore_{datetime.now():%Y%m%d_%H%M%S_%f}.db"
            try:
                _sqlite_backup(DB_PATH, backup_path)
            except (sqlite3.Error, OSError) as exc:
                raise HTTPException(
                    status_code=500,
                    detail=(
                        "Backup pra-restore gagal sehingga restore dibatalkan "
                        f"dan database aktif tidak diubah: {exc}"
                    ),
                ) from exc

        db.close()
        engine.dispose()
        # Ganti berkas secara atomik dari direktori yang sama.
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        staging = DB_PATH.with_name(f".{DB_PATH.name}.restore-{os.getpid()}")
        shutil.copy2(temp_path, staging)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{DB_PATH}{suffix}")
            if sidecar.exists():
                sidecar.unlink()
        os.replace(staging, DB_PATH)
        engine.dispose()
        # Database hasil restore bisa berasal dari versi lama: tambahkan
        # kolom/tabel baru (token_version, revoked_tokens, statistik
        # permintaan) agar login berikutnya tidak gagal sebelum restart.
        ensure_schema()
        return {
            "message": "Database berhasil direstore. Silakan masuk kembali.",
            "backup_before_restore": backup_path.name if backup_path else None,
            "restored_size_bytes": total,
        }
    finally:
        temp_path.unlink(missing_ok=True)
