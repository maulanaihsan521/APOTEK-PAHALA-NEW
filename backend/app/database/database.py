"""Koneksi SQLite dan session SQLAlchemy."""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import DATABASE_URL


class Base(DeclarativeBase):
    pass


engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30},
    pool_pre_ping=True,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _connection_record):  # pragma: no cover
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def ensure_schema(bind=None) -> None:
    """Tambahkan kolom/tabel baru pada database lama tanpa menghapus data.

    SQLite tidak menambah kolom lewat ``create_all``. Migrasi ringan ini menjaga
    database dari versi sebelumnya tetap dapat dibuka setelah pembaruan.
    Kolom baru selalu punya DEFAULT sehingga baris lama langsung valid:
    token_version 0 (token lama tanpa klaim ver diperlakukan versi 0),
    avg_weekly_demand 0 (dihitung ulang saat startup/data berubah),
    stock_thresholds_auto 1 (ambang stok mengikuti data penjualan), dan
    received_qty 0 (rekomendasi lama belum menerima barang).
    """
    additions = {
        "medicines": {
            "cost_price": "FLOAT DEFAULT 0",
            "avg_weekly_demand": "FLOAT DEFAULT 0",
            "stock_thresholds_auto": "BOOLEAN DEFAULT 1",
        },
        "model_evaluations": {"wape": "FLOAT"},
        "users": {"token_version": "INTEGER DEFAULT 0"},
        "procurement_items": {"received_qty": "INTEGER DEFAULT 0"},
        "procurement_recommendations": {"received_at": "DATETIME", "received_by": "INTEGER"},
    }
    target = bind if bind is not None else engine
    with target.begin() as connection:
        for table, columns in additions.items():
            existing = {
                row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")
            }
            if not existing:
                continue  # tabel belum ada; create_all yang membuatnya
            for name, ddl in columns.items():
                if name not in existing:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"
                    )
    # Tabel baru (daftar cabut token iterasi 2, penerimaan barang iterasi 8);
    # checkfirst menjaga database lama maupun baru sama-sama aman.
    from app.models.models import ProcurementReceipt, ProcurementReceiptItem, RevokedToken

    RevokedToken.__table__.create(bind=target, checkfirst=True)
    ProcurementReceipt.__table__.create(bind=target, checkfirst=True)
    ProcurementReceiptItem.__table__.create(bind=target, checkfirst=True)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
