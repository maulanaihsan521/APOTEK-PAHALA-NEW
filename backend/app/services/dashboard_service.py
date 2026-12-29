"""Agregasi data untuk Ringkasan Dashboard."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import DATA_LABEL
from app.ml.service import latest_runs_by_medicine
from app.models.models import (
    ActivityLog,
    Medicine,
    ModelEvaluation,
    PredictionResult,
    Sale,
    User,
)
from app.services.inventory_service import inventory_rows
from app.services.settings_service import get_json


def _date_bounds(db: Session, start: date | None, end: date | None, weeks: int) -> tuple[date, date]:
    max_date = db.scalar(select(func.max(Sale.sale_date)))
    end = end or max_date or date.today()
    start = start or (end - timedelta(days=weeks * 7 - 1))
    if start > end:
        raise ValueError("Tanggal awal melebihi tanggal akhir.")
    return start, end


def _period_totals(db: Session, start: date, end: date) -> dict[str, float]:
    row = db.execute(
        select(func.coalesce(func.sum(Sale.total_price), 0), func.coalesce(func.sum(Sale.quantity), 0))
        .where(Sale.sale_date.between(start, end))
    ).one()
    return {"revenue": float(row[0]), "demand": round(float(row[1]), 3)}


def _delta(current: float, previous: float) -> float | None:
    if previous <= 0:
        return None
    return round((current - previous) / previous * 100, 1)


def _weekly_sales(db: Session, start: date, end: date, medicine_id: int | None = None) -> dict[date, float]:
    """Potong pekan kalender pada batas periode yang sama dengan total KPI."""
    query = select(Sale.sale_date, func.sum(Sale.quantity)).where(
        Sale.sale_date.between(start, end)
    ).group_by(Sale.sale_date)
    if medicine_id is not None:
        query = query.where(Sale.medicine_id == medicine_id)
    first = start - timedelta(days=start.weekday())
    values = {first + timedelta(days=k): 0 for k in range(0, (end - first).days + 1, 7)}
    for day, quantity in db.execute(query):
        values[day - timedelta(days=day.weekday())] += float(quantity)
    return values


def _forecast_summary(runs: dict) -> dict[str, Any]:
    """Jangan campur horizon berbeda atau mengartikan data yang hilang sebagai nol."""
    starts = {run.start_date for run in runs.values()}
    if len(starts) != 1:
        return {"weeks": [], "total": None, "horizon": 0, "insight_level": "warning",
                "insight": "Periode prakiraan berbeda antarobat. Latih ulang model untuk periode yang sama."
                if starts else "Belum ada prakiraan. Jalankan analisis pada menu Prediksi Permintaan."}
    first = starts.pop()
    by_date = [{row.target_date: row.predicted_value for row in run.results if row.kind == "forecast"}
               for run in runs.values()]
    rows = []
    for i in range(4):
        day = first + timedelta(weeks=i)
        if not all(day in series for series in by_date):
            break
        rows.append({"label": f"Minggu {i+1}", "date": day.isoformat(),
                     "value": round(sum(series[day] for series in by_date))})
    if not rows:
        return {"weeks": [], "total": None, "horizon": 0, "insight_level": "warning",
                "insight": "Prakiraan belum lengkap untuk pekan pertama."}
    difference = rows[-1]["value"] - rows[0]["value"]
    if len(rows) < 4:
        insight = f"Hanya {len(rows)} pekan yang tersedia untuk semua model terpilih."
    elif difference:
        direction = "naik" if difference > 0 else "turun"
        insight = f"Prakiraan pekan keempat {direction} {abs(difference):,} unit dari pekan pertama.".replace(",", ".")
    else:
        insight = "Prakiraan pekan pertama dan keempat sama."
    return {"weeks": rows, "horizon": len(rows), "total": sum(row["value"] for row in rows),
            "start": first.isoformat(), "end": (first + timedelta(days=7*len(rows)-1)).isoformat(),
            "medicine_count": len(runs), "insight": insight, "insight_level": "info"}


def dashboard_overview(
    db: Session,
    weeks: int = 4,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    weeks = max(1, min(weeks, 52))
    start, end = _date_bounds(db, start, end, weeks)
    period_days = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=period_days - 1)

    current = _period_totals(db, start, end)
    previous = _period_totals(db, prev_start, prev_end)
    priority_count = db.scalar(
        select(func.count()).select_from(Medicine).where(Medicine.is_priority.is_(True), Medicine.is_active.is_(True))
    ) or 0

    active = set(db.scalars(select(Medicine.id).where(Medicine.is_active.is_(True))))
    latest_runs = {k: v for k, v in latest_runs_by_medicine(db).items() if k in active}
    evaluations = []
    for medicine_id, run in latest_runs.items():
        row = db.execute(
            select(ModelEvaluation.mape, ModelEvaluation.wape, Medicine.is_priority)
            .join(Medicine, Medicine.id == ModelEvaluation.medicine_id)
            .where(
                ModelEvaluation.medicine_id == medicine_id,
                ModelEvaluation.model_name == run.model_name,
                ModelEvaluation.wape.is_not(None),
            )
            .limit(1)
        ).first()
        if row:
            evaluations.append(row)
    priority_wapes = [row[1] for row in evaluations if row[2]]
    all_wapes = [row[1] for row in evaluations]
    wape_values = priority_wapes or all_wapes
    wape = round(sum(wape_values) / len(wape_values), 2) if wape_values else None
    priority_mapes = [row[0] for row in evaluations if row[2] and row[0] is not None]
    all_mapes = [row[0] for row in evaluations if row[0] is not None]
    mape_values = priority_mapes or all_mapes
    mape = round(sum(mape_values) / len(mape_values), 2) if mape_values else None

    # Tren aktual mingguan dan prediksi backtest pada pekan yang sama.
    weekly = _weekly_sales(db, start, end)
    weeks_sorted = list(weekly)
    partial = {day for day in weekly if day < start or (end-day).days < 6}
    backtests = [{row.target_date: row.predicted_value for row in run.results if row.kind == "backtest"}
                 for run in latest_runs.values()]
    trend = {
        "labels": [max(day, start).strftime("%d %b") + ("*" if day in partial else "") for day in weekly],
        "weeks": [day.isoformat() for day in weeks_sorted],
        "actual": list(weekly.values()),
        # Tampilkan prediksi dari model yang tersedia; jangan hapus seluruh seri
        # hanya karena sebagian obat belum memiliki hasil uji pada hari itu.
        "predicted": [
            round(sum(series[day] for series in backtests if day in series))
            if day not in partial and any(day in series for series in backtests) else None
            for day in weekly
        ],
    }
    summary = _forecast_summary(latest_runs)
    summary["active_count"] = len(active)

    # Top obat berdasarkan kuantitas penjualan pada periode.
    top_rows = db.execute(
        select(Medicine.id, Medicine.name, Medicine.unit,
               func.sum(Sale.quantity).label("sold"))
        .join(Sale, Sale.medicine_id == Medicine.id)
        .where(Sale.sale_date.between(start, end))
        .group_by(Medicine.id)
        .order_by(func.sum(Sale.quantity).desc())
        .limit(5)
    ).all()
    top_medicines = []
    for med_id, name, unit, sold in top_rows:
        spark = list(_weekly_sales(db, start, end, med_id).values())
        run = latest_runs.get(med_id)
        predicted = None
        if run:
            rows_forecast = sorted(
                (item for item in run.results if item.kind == "forecast"),
                key=lambda item: item.week_number,
            )
            by_week = {item.week_number: item.predicted_value for item in rows_forecast}
            if all(week in by_week for week in (1, 2, 3, 4)):
                predicted = round(sum(by_week[week] for week in (1, 2, 3, 4)))
        top_medicines.append({
            "medicine_id": med_id,
            "name": name,
            "unit": unit,
            "sold": round(float(sold), 3),
            "predicted": predicted,
            "sparkline": spark,
        })

    inventory = inventory_rows(db)
    stock_counts = {"aman": 0, "perlu_perhatian": 0, "kritis": 0}
    for row in inventory:
        stock_counts[row["status"]] = stock_counts.get(row["status"], 0) + 1
    total_stock = max(sum(stock_counts.values()), 1)
    stock = {
        **stock_counts,
        "total": sum(stock_counts.values()),
        "percent_aman": round(stock_counts["aman"] / total_stock * 100, 1),
        "percent_perhatian": round(stock_counts["perlu_perhatian"] / total_stock * 100, 1),
        "percent_kritis": round(stock_counts["kritis"] / total_stock * 100, 1),
    }

    activities = db.execute(
        select(ActivityLog, User.full_name)
        .join(User, User.id == ActivityLog.user_id, isouter=True)
        .order_by(ActivityLog.created_at.desc())
        .limit(6)
    ).all()
    activity_rows = [{
        "id": log.id,
        "type": log.activity_type,
        "description": log.description,
        "user": full_name or "Sistem",
        "created_at": log.created_at.isoformat(),
    } for log, full_name in activities]

    return {
        "last_upload_sync": get_json(db, "last_upload_sync", {}).get("at"),
        "period": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "label": f"{start.strftime('%d %b')} - {end.strftime('%d %b %Y')}",
            "weeks": weeks,
            "last_sale": db.scalar(select(func.max(Sale.sale_date))),
        },
        "kpis": {
            "revenue": round(current["revenue"], 2),
            "revenue_delta": _delta(current["revenue"], previous["revenue"]),
            "demand": current["demand"],
            "demand_delta": _delta(current["demand"], previous["demand"]),
            "priority_count": priority_count,
            "mape": mape,
            "wape": wape,
            # "accuracy" dipertahankan untuk kompatibilitas klien lama;
            # nama yang benar adalah accuracy_indikatif (= 100 - WAPE),
            # bukan akurasi statistik.
            "accuracy": round(max(0.0, 100 - wape), 2) if wape is not None else None,
            "accuracy_indikatif": round(max(0.0, 100 - wape), 2) if wape is not None else None,
            "priority_only": bool(priority_wapes),
            "wape_label": "Rata-rata WAPE model utama",
            "wape_medicine_count": len(wape_values),
            "mape_label": "Rata-rata model utama",
            "mape_medicine_count": len(mape_values),
        },
        "trend": trend,
        "prediction_summary": summary,
        "top_medicines": top_medicines,
        "stock": stock,
        "activities": activity_rows,
        "is_demo": False,
        "data_label": DATA_LABEL,
        "data_note": (
            "Data aktual dari transaksi penjualan harian kasir Apotek Pahala, "
            "diagregasi mingguan untuk analitik dan prediksi."
        ),
    }
