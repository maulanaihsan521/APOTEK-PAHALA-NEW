"""Statistik permintaan turunan dari data penjualan (iterasi 2).

Sumber kebenaran tunggal untuk ``avg_weekly_demand`` dan ambang stok
turunannya adalah tabel ``sales``. Sebelum iterasi 2 nilai-nilai itu hanya
dihitung sekali saat seed dari rata-rata 12 pekan terakhir lalu membeku:
penjualan baru tidak pernah mengubahnya, sehingga status stok kritis dan
minimum stok makin basi terhadap permintaan nyata.

Definisi (sama dengan formula seed lama agar angka sebanding):
- ``avg_weekly_demand`` = total kuantitas penjualan pada 12 pekan Senin
  terakhir yang berakhir pada pekan penjualan terakhir di seluruh apotek,
  dibagi 12. Pekan tanpa penjualan dihitung nol.
- Bila ``stock_thresholds_auto`` aktif dan rata-rata > 0:
  ``min_stock = ceil(avg x 1,2)`` dan ``safety_stock = ceil(avg x 0,8)``
  (masing-masing minimal 1). Ini ambang master obat; rekomendasi pengadaan
  tetap menghitung stok pengamannya sendiri dari prakiraan dan asumsi
  ``safety_stock_days``.
- Pengeditan manual min_stock/safety_stock oleh Admin mematikan mode
  otomatis untuk obat itu; ``avg_weekly_demand`` tetap selalu diperbarui.

Fungsi di sini hanya mengubah objek sesi (flush, bukan commit); pemanggil
yang meng-commit transaksinya.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.models import Medicine, Sale

WINDOW_WEEKS = 12
MIN_STOCK_FACTOR = 1.2
SAFETY_STOCK_FACTOR = 0.8


def _monday(value: date) -> date:
    return value - timedelta(days=value.weekday())


def demand_anchor(db: Session) -> date | None:
    """Senin pekan penjualan terakhir di seluruh apotek (jangkar jendela)."""
    last_sale = db.scalar(select(func.max(Sale.sale_date)))
    return _monday(last_sale) if last_sale else None


def compute_avg_weekly_demand(
    db: Session, medicine_id: int, anchor: date | None = None
) -> float:
    anchor = anchor if anchor is not None else demand_anchor(db)
    if anchor is None:
        return 0.0
    start = anchor - timedelta(weeks=WINDOW_WEEKS - 1)
    end = anchor + timedelta(days=6)
    total = db.scalar(
        select(func.coalesce(func.sum(Sale.quantity), 0)).where(
            Sale.medicine_id == medicine_id,
            Sale.sale_date >= start,
            Sale.sale_date <= end,
        )
    )
    return max(0.0, float(total or 0) / WINDOW_WEEKS)


def recompute_demand_stats(
    db: Session, medicine_ids: list[int] | tuple[int, ...] | set[int] | None = None
) -> dict[int, float]:
    """Hitung ulang avg_weekly_demand (+ambang otomatis) untuk obat terkait.

    ``medicine_ids=None`` berarti seluruh obat. Mengembalikan peta
    id obat -> rata-rata mingguan baru.
    """
    anchor = demand_anchor(db)
    query = select(Medicine)
    if medicine_ids is not None:
        ids = sorted({int(mid) for mid in medicine_ids if mid})
        if not ids:
            return {}
        query = query.where(Medicine.id.in_(ids))
    result: dict[int, float] = {}
    for medicine in db.scalars(query).all():
        average = compute_avg_weekly_demand(db, medicine.id, anchor)
        medicine.avg_weekly_demand = round(average, 1)
        if medicine.stock_thresholds_auto and average > 0:
            medicine.min_stock = max(1, math.ceil(average * MIN_STOCK_FACTOR))
            medicine.safety_stock = max(1, math.ceil(average * SAFETY_STOCK_FACTOR))
        result[medicine.id] = medicine.avg_weekly_demand
    db.flush()
    return result
