"""Model relasional Apotek Pahala.

Mencakup 19 tabel operasional: roles, users, medicines, sales, weather_data, inventory,
inventory_movements, prediction_runs, prediction_results, model_evaluations,
procurement_recommendations, procurement_items, procurement_receipts,
procurement_receipt_items, application_settings, activity_logs, notifications,
import_batches, revoked_tokens.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(200))

    users: Mapped[list["User"]] = relationship(back_populates="role")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str | None] = mapped_column(String(150), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    theme: Mapped[str] = mapped_column(String(20), default="light")
    font_scale: Mapped[str] = mapped_column(String(20), default="normal")
    last_login: Mapped[datetime | None] = mapped_column(DateTime)
    # Iterasi 2: dinaikkan saat ganti/reset kata sandi dan penonaktifan
    # akun; token dengan klaim "ver" berbeda ditolak (revokasi massal).
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    role: Mapped[Role] = relationship(back_populates="users")


class Medicine(Base):
    __tablename__ = "medicines"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(80), default="Umum")
    unit: Mapped[str] = mapped_column(String(30), default="Strip")
    price: Mapped[float] = mapped_column(Float, default=0)
    cost_price: Mapped[float] = mapped_column(Float, default=0)
    min_stock: Mapped[int] = mapped_column(Integer, default=0)
    safety_stock: Mapped[int] = mapped_column(Integer, default=0)
    # Iterasi 2: rata-rata permintaan mingguan 12 pekan terakhir, dihitung
    # ulang dari tabel sales (sumber kebenaran) oleh demand_stats setiap
    # data penjualan berubah. Bila stock_thresholds_auto True, min_stock
    # dan safety_stock ikut dihitung ulang dari nilai ini; pengeditan manual
    # oleh Admin mematikan mode otomatis untuk obat tersebut.
    avg_weekly_demand: Mapped[float] = mapped_column(Float, default=0)
    stock_thresholds_auto: Mapped[bool] = mapped_column(Boolean, default=True)
    lead_time_days: Mapped[int] = mapped_column(Integer, default=7)
    purchase_unit: Mapped[str] = mapped_column(String(30), default="Strip")
    is_priority: Mapped[bool] = mapped_column(Boolean, default=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    inventory: Mapped["Inventory | None"] = relationship(
        back_populates="medicine", cascade="all, delete-orphan", uselist=False
    )
    sales: Mapped[list["Sale"]] = relationship(back_populates="medicine")


class Sale(Base):
    __tablename__ = "sales"
    __table_args__ = (
        UniqueConstraint("transaction_code", "medicine_id", name="uq_sale_txn_medicine"),
        Index("ix_sales_date_medicine", "sale_date", "medicine_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_code: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    sale_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    medicine_id: Mapped[int] = mapped_column(ForeignKey("medicines.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[float] = mapped_column(Float, nullable=False)
    total_price: Mapped[float] = mapped_column(Float, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    source: Mapped[str] = mapped_column(String(30), default="manual")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    medicine: Mapped[Medicine] = relationship(back_populates="sales")


class WeatherData(Base):
    __tablename__ = "weather_data"
    __table_args__ = (Index("ix_weather_date", "weather_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    weather_date: Mapped[date] = mapped_column(Date, unique=True, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, nullable=False)
    rainfall: Mapped[float] = mapped_column(Float, default=0)
    humidity: Mapped[float] = mapped_column(Float, nullable=False)
    source: Mapped[str] = mapped_column(String(80), default="NASA POWER MERRA-2")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Inventory(Base):
    __tablename__ = "inventory"

    id: Mapped[int] = mapped_column(primary_key=True)
    medicine_id: Mapped[int] = mapped_column(ForeignKey("medicines.id"), unique=True, nullable=False)
    system_stock: Mapped[int] = mapped_column(Integer, default=0)
    physical_stock: Mapped[int] = mapped_column(Integer, default=0)
    last_opname_date: Mapped[date | None] = mapped_column(Date)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    medicine: Mapped[Medicine] = relationship(back_populates="inventory")

    @property
    def difference(self) -> int:
        return self.physical_stock - self.system_stock

    @property
    def status(self) -> str:
        minimum = self.medicine.min_stock if self.medicine else 0
        if self.physical_stock <= minimum:
            return "kritis"
        if self.physical_stock < minimum * 1.5:
            return "perlu_perhatian"
        return "aman"


class InventoryMovement(Base):
    __tablename__ = "inventory_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    medicine_id: Mapped[int] = mapped_column(ForeignKey("medicines.id"), nullable=False, index=True)
    movement_date: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    stock_before: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_after: Mapped[int] = mapped_column(Integer, nullable=False)
    change_type: Mapped[str] = mapped_column(String(30), nullable=False)
    quantity_change: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(String(300))

    medicine: Mapped[Medicine] = relationship()


class PredictionRun(Base):
    __tablename__ = "prediction_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    medicine_id: Mapped[int] = mapped_column(ForeignKey("medicines.id"), nullable=False, index=True)
    model_name: Mapped[str] = mapped_column(String(50), default="random_forest")
    horizon_weeks: Mapped[int] = mapped_column(Integer, default=4)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    train_start: Mapped[date | None] = mapped_column(Date)
    train_end: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="completed")
    params_json: Mapped[str | None] = mapped_column(Text)
    metrics_json: Mapped[str | None] = mapped_column(Text)
    feature_importance_json: Mapped[str | None] = mapped_column(Text)
    dataset_version: Mapped[str] = mapped_column(String(40), default="real-v1")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    medicine: Mapped[Medicine] = relationship()
    results: Mapped[list["PredictionResult"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="PredictionResult.week_number"
    )


class PredictionResult(Base):
    __tablename__ = "prediction_results"
    __table_args__ = (UniqueConstraint("run_id", "kind", "week_number", name="uq_pred_result"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("prediction_runs.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), default="forecast")  # backtest | forecast
    week_number: Mapped[int] = mapped_column(Integer, nullable=False)
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    predicted_value: Mapped[float] = mapped_column(Float, nullable=False)
    actual_value: Mapped[float | None] = mapped_column(Float)
    lower_bound: Mapped[float | None] = mapped_column(Float)
    upper_bound: Mapped[float | None] = mapped_column(Float)

    run: Mapped[PredictionRun] = relationship(back_populates="results")


class ModelEvaluation(Base):
    __tablename__ = "model_evaluations"
    __table_args__ = (UniqueConstraint("medicine_id", "model_name", name="uq_eval_medicine_model"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    medicine_id: Mapped[int] = mapped_column(ForeignKey("medicines.id"), nullable=False, index=True)
    model_name: Mapped[str] = mapped_column(String(50), nullable=False)
    mae: Mapped[float | None] = mapped_column(Float)
    rmse: Mapped[float | None] = mapped_column(Float)
    mape: Mapped[float | None] = mapped_column(Float)
    wape: Mapped[float | None] = mapped_column(Float)
    train_size: Mapped[int] = mapped_column(Integer, default=0)
    test_size: Mapped[int] = mapped_column(Integer, default=0)
    mape_zero_actual: Mapped[int] = mapped_column(Integer, default=0)
    params_json: Mapped[str | None] = mapped_column(Text)
    feature_importance_json: Mapped[str | None] = mapped_column(Text)
    trained_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    dataset_version: Mapped[str] = mapped_column(String(40), default="real-v1")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)

    medicine: Mapped[Medicine] = relationship()


class ProcurementRecommendation(Base):
    __tablename__ = "procurement_recommendations"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    period_weeks: Mapped[int] = mapped_column(Integer, default=4)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    total_estimated_cost: Mapped[float] = mapped_column(Float, default=0)
    assumptions_json: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # Iterasi 8: penerimaan barang pengadaan. received_at menyimpan waktu
    # penerimaan terakhir; status berubah menjadi partially_received /
    # received setelah stok diperbarui.
    received_at: Mapped[datetime | None] = mapped_column(DateTime)
    received_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    items: Mapped[list["ProcurementItem"]] = relationship(
        back_populates="recommendation", cascade="all, delete-orphan"
    )
    receipts: Mapped[list["ProcurementReceipt"]] = relationship(
        back_populates="recommendation", cascade="all, delete-orphan", order_by="ProcurementReceipt.id"
    )
    receiver: Mapped[User | None] = relationship(foreign_keys=[received_by])


class ProcurementItem(Base):
    __tablename__ = "procurement_items"
    __table_args__ = (UniqueConstraint("recommendation_id", "medicine_id", name="uq_proc_med"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    recommendation_id: Mapped[int] = mapped_column(
        ForeignKey("procurement_recommendations.id"), nullable=False, index=True
    )
    medicine_id: Mapped[int] = mapped_column(ForeignKey("medicines.id"), nullable=False)
    current_stock: Mapped[int] = mapped_column(Integer, default=0)
    predicted_demand: Mapped[float] = mapped_column(Float, default=0)
    safety_stock: Mapped[int] = mapped_column(Integer, default=0)
    min_stock: Mapped[int] = mapped_column(Integer, default=0)
    recommended_qty: Mapped[int] = mapped_column(Integer, default=0)
    final_qty: Mapped[int] = mapped_column(Integer, default=0)
    unit_price: Mapped[float] = mapped_column(Float, default=0)
    urgency: Mapped[str] = mapped_column(String(20), default="rendah")
    reason: Mapped[str | None] = mapped_column(String(400))
    adjustment_reason: Mapped[str | None] = mapped_column(String(400))
    # Iterasi 8: jumlah kumulatif yang sudah diterima (0..final_qty).
    received_qty: Mapped[int] = mapped_column(Integer, default=0)

    recommendation: Mapped[ProcurementRecommendation] = relationship(back_populates="items")
    medicine: Mapped[Medicine] = relationship()


class ProcurementReceipt(Base):
    """Satu transaksi penerimaan barang untuk rekomendasi yang disetujui."""

    __tablename__ = "procurement_receipts"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    recommendation_id: Mapped[int] = mapped_column(
        ForeignKey("procurement_recommendations.id"), nullable=False, index=True
    )
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    received_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(String(300))
    total_quantity: Mapped[int] = mapped_column(Integer, default=0)

    recommendation: Mapped[ProcurementRecommendation] = relationship(back_populates="receipts")
    receiver: Mapped[User | None] = relationship(foreign_keys=[received_by])
    items: Mapped[list["ProcurementReceiptItem"]] = relationship(
        back_populates="receipt", cascade="all, delete-orphan", order_by="ProcurementReceiptItem.id"
    )


class ProcurementReceiptItem(Base):
    """Rincian per item pada satu transaksi penerimaan barang."""

    __tablename__ = "procurement_receipt_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(
        ForeignKey("procurement_receipts.id"), nullable=False, index=True
    )
    item_id: Mapped[int] = mapped_column(ForeignKey("procurement_items.id"), nullable=False, index=True)
    medicine_id: Mapped[int] = mapped_column(ForeignKey("medicines.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_before: Mapped[int] = mapped_column(Integer, default=0)
    stock_after: Mapped[int] = mapped_column(Integer, default=0)

    receipt: Mapped[ProcurementReceipt] = relationship(back_populates="items")
    item: Mapped[ProcurementItem] = relationship()
    medicine: Mapped[Medicine] = relationship()


class ApplicationSetting(Base):
    __tablename__ = "application_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ActivityLog(Base):
    __tablename__ = "activity_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    activity_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    object_type: Mapped[str | None] = mapped_column(String(50))
    object_id: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(400), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    user: Mapped[User | None] = relationship()


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    message: Mapped[str] = mapped_column(String(400), nullable=False)
    level: Mapped[str] = mapped_column(String(20), default="info")
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_code: Mapped[str] = mapped_column(String(50), unique=True)
    import_type: Mapped[str] = mapped_column(String(30))
    file_name: Mapped[str] = mapped_column(String(200))
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    inserted_rows: Mapped[int] = mapped_column(Integer, default=0)
    skipped_rows: Mapped[int] = mapped_column(Integer, default=0)
    errors_json: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RevokedToken(Base):
    """Daftar cabut token (iterasi 2): satu baris per logout.

    Baris boleh dihapus setelah ``expires_at`` lewat karena tokennya sendiri
    sudah kedaluwarsa; pembersihan oportunistik dilakukan saat logout.
    """

    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
