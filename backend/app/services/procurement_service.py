"""Perhitungan rekomendasi pengadaan yang transparan.

Formula (seluruh asumsi ditampilkan pada antarmuka):
  prediksi kebutuhan  = total prakiraan permintaan selama periode pengadaan
  rata-rata mingguan  = prediksi / periode
  stok pengaman       = ceil(rata-rata mingguan x safety_stock_days / 7)
  kebutuhan lead time = ceil(rata-rata mingguan x lead_time_days / 7)
  kebutuhan bersih    = max(0, prediksi + stok pengaman + kebutuhan lead time - stok fisik)
  rekomendasi         = dibulatkan ke atas sesuai satuan pembelian
Rekomendasi bukan keputusan otomatis; pengguna dapat mengubah jumlah dengan alasan.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, selectinload

from app.ml.service import forecast_for
from app.models.models import (
    Inventory,
    InventoryMovement,
    Medicine,
    ProcurementItem,
    ProcurementReceipt,
    ProcurementReceiptItem,
    ProcurementRecommendation,
    User,
    utcnow,
)
from app.services.activity_service import log_activity, notify
from app.services.settings_service import get_procurement_config

STATUS_LABELS = {
    "draft": "Draf",
    "approved": "Disetujui",
    "partially_received": "Diterima sebagian",
    "received": "Diterima lengkap",
    "cancelled": "Dibatalkan",
}
RECEIVABLE_STATUSES = ("approved", "partially_received")
RECEIPT_CHANGE_TYPE = "penerimaan_pengadaan"


def status_label(status: str | None) -> str:
    """Label status rekomendasi pengadaan berbahasa Indonesia."""
    value = status or "draft"
    return STATUS_LABELS.get(value, value.replace("_", " ").title())


def _urgency(current: int, min_stock: int, net: float, avg_week: float) -> str:
    if net <= 0 and current >= min_stock and avg_week <= 0:
        return "rendah"
    if current <= min_stock * 0.5 or (current < min_stock and net > 0):
        return "kritis"
    if current < min_stock or net >= avg_week * 2:
        return "tinggi"
    if net > 0:
        return "sedang"
    return "rendah"


def line_plan(
    predicted: float,
    current: int,
    min_stock: int,
    period_weeks: int,
    safety_days: int,
    lead_days: int,
    rounding: int,
) -> dict[str, Any]:
    """Hitung stok pengaman, kebutuhan waktu tunggu, dan usulan untuk satu obat.

    Dipakai bersama oleh pembuatan draf dan simulasi agar keduanya memakai
    formula yang identik.
    """
    weeks = max(period_weeks, 1)
    rounding = max(1, int(rounding))
    avg_week = predicted / weeks
    safety = math.ceil(avg_week * safety_days / 7)
    lead = math.ceil(avg_week * lead_days / 7)
    min_gap = max(0, min_stock - current)
    net = max(0.0, predicted + safety + lead - current)
    recommended = int(math.ceil(max(net, min_gap) / rounding) * rounding)
    return {
        "safety_stock": safety,
        "lead_time_need": lead,
        "net_need": net,
        "recommended_qty": recommended,
        "urgency": _urgency(current, min_stock, net, avg_week),
    }


def build_items(db: Session, period_weeks: int, config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    config = config or get_procurement_config(db)
    safety_days = int(config.get("safety_stock_days", 14))
    lead_days = int(config.get("lead_time_days", 7))
    rounding = max(1, int(config.get("rounding_unit", 1)))
    medicines = db.scalars(select(Medicine).options(selectinload(Medicine.inventory))
                           .where(Medicine.is_active.is_(True)).order_by(Medicine.name)).all()
    source = config.get("forecast_source", "weekly")
    if source != "weekly":
        from app.ml.purchasing import plan as calculate_plan
        eligible = [m for m in medicines if not m.is_demo]
        if not eligible:
            raise ValueError("Impor master obat dan stok aktif dahulu. Simulasi per obat tersedia di Prediksi Permintaan → Bulanan.")
        # Impor master membuat saldo nol sementara. Angka itu belum membuktikan stok kosong.
        confirmed = [m for m in eligible if m.inventory is not None and
                     (m.inventory.physical_stock > 0 or m.inventory.last_opname_date is not None)]
        config["unverified_inventory"] = len(eligible) - len(confirmed)
        if not confirmed:
            raise ValueError("Stok belum dikonfirmasi. Gunakan Sesuaikan Stok atau impor stok dengan tanggal opname, termasuk bila stok nol.")
        start, totals, label = calculate_plan(db, confirmed, period_weeks, source)
        config["missing_forecasts"] = len(confirmed) - len(totals)
        config["skipped_demo"] = len(medicines) - len(eligible)
        config["forecast_label"] = label
    rows: list[dict[str, Any]] = []
    for medicine in medicines:
        inventory = medicine.inventory
        current = inventory.physical_stock if inventory else 0
        if source != "weekly" and medicine.is_demo:
            continue
        if source == "weekly":
            predicted, run = forecast_for(db, medicine.id, period_weeks)
            if run is None:
                continue
            forecast_start = run.start_date
        else:
            if medicine.id not in totals or inventory is None:
                continue
            predicted, forecast_start = totals[medicine.id], start
        forecast_end = forecast_start + timedelta(days=7 * max(period_weeks, 1) - 1)
        plan = line_plan(
            predicted, current, medicine.min_stock, period_weeks,
            safety_days, lead_days, rounding,
        )
        safety = plan["safety_stock"]
        lead = plan["lead_time_need"]
        reason = (
            f"Prakiraan {period_weeks} pekan {predicted:,.0f} {medicine.unit}; "
            f"stok fisik {current:,}; stok pengaman {safety:,}; kebutuhan waktu tunggu {lead:,}; "
            f"minimum stok {medicine.min_stock:,}."
        ).replace(",", ".")
        if source != "weekly":
            reason = label + " · " + reason
        if not medicine.cost_price or medicine.cost_price <= 0:
            reason += " Harga beli belum diisi. Biaya item ini belum dihitung."
        rows.append({
            "medicine_id": medicine.id,
            "name": medicine.name,
            "code": medicine.code,
            "unit": medicine.unit,
            "current_stock": current,
            "predicted_demand": round(predicted, 2),
            "predicted_raw": predicted,
            "safety_stock": safety,
            "lead_time_need": lead,
            "min_stock": medicine.min_stock,
            "recommended_qty": plan["recommended_qty"],
            "final_qty": plan["recommended_qty"],
            "unit_price": max(0.0, medicine.cost_price or 0.0),
            "urgency": plan["urgency"],
            "reason": reason,
            "forecast_start": forecast_start,
            "forecast_end": forecast_end,
        })
    rows.sort(key=lambda row: ({"kritis": 0, "tinggi": 1, "sedang": 2, "rendah": 3}[row["urgency"]], -row["predicted_demand"]))
    return rows


SIMULATION_KEYS = ("lead_time_days", "safety_stock_days", "rounding_unit")


def _procurement_assumptions(config: dict[str, Any]) -> dict[str, int]:
    return {
        "lead_time_days": int(config.get("lead_time_days", 7)),
        "safety_stock_days": int(config.get("safety_stock_days", 14)),
        "rounding_unit": max(1, int(config.get("rounding_unit", 1))),
    }


def simulate(
    db: Session,
    period_weeks: int | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Simulasi asumsi pengadaan tanpa menulis pengaturan atau draf.

    Nilai yang tidak diberikan memakai pengaturan aktif. Basis perbandingan
    selalu pengaturan aktif pada periode yang sama.
    """
    config = get_procurement_config(db)
    active = _procurement_assumptions(config)
    overrides = overrides or {}
    scenario = {
        key: int(overrides[key]) if overrides.get(key) is not None else active[key]
        for key in SIMULATION_KEYS
    }
    weeks = int(period_weeks or config.get("default_horizon_weeks", 4))
    config = dict(config, forecast_source=overrides.get("forecast_source", "weekly"))
    rows = build_items(db, weeks, config)
    if not rows:
        if config["forecast_source"] != "weekly":
            raise ValueError("Periksa kecocokan kode dan ketersediaan saldo stok.")
        raise ValueError(
            "Belum ada prakiraan lengkap untuk periode ini. Jalankan analisis dengan horizon yang sesuai."
        )
    items: list[dict[str, Any]] = []
    baseline_units = simulated_units = 0
    baseline_cost = simulated_cost = 0.0
    increased = decreased = changed = 0
    for row in rows:
        plan = line_plan(
            row["predicted_raw"], row["current_stock"], row["min_stock"], weeks,
            scenario["safety_stock_days"], scenario["lead_time_days"], scenario["rounding_unit"],
        )
        base_qty = row["recommended_qty"]
        sim_qty = plan["recommended_qty"]
        price = row["unit_price"]
        base_subtotal = round(base_qty * price, 2)
        sim_subtotal = round(sim_qty * price, 2)
        delta_qty = sim_qty - base_qty
        delta_cost = round(sim_subtotal - base_subtotal, 2)
        baseline_units += base_qty
        simulated_units += sim_qty
        baseline_cost += base_qty * price
        simulated_cost += sim_qty * price
        if delta_qty > 0:
            increased += 1
        elif delta_qty < 0:
            decreased += 1
        if delta_qty:
            changed += 1
        items.append({
            "medicine_id": row["medicine_id"],
            "name": row["name"],
            "code": row["code"],
            "unit": row["unit"],
            "current_stock": row["current_stock"],
            "min_stock": row["min_stock"],
            "predicted_demand": row["predicted_demand"],
            "unit_price": price,
            "baseline": {
                "safety_stock": row["safety_stock"],
                "lead_time_need": row["lead_time_need"],
                "recommended_qty": base_qty,
                "urgency": row["urgency"],
                "subtotal": base_subtotal,
            },
            "simulated": {
                "safety_stock": plan["safety_stock"],
                "lead_time_need": plan["lead_time_need"],
                "recommended_qty": sim_qty,
                "urgency": plan["urgency"],
                "subtotal": sim_subtotal,
            },
            "delta_qty": delta_qty,
            "delta_cost": delta_cost,
            "changed": delta_qty != 0,
            "safety_changed": plan["safety_stock"] != row["safety_stock"] or plan["lead_time_need"] != row["lead_time_need"],
            "urgency_changed": plan["urgency"] != row["urgency"],
        })
    baseline_cost = round(baseline_cost, 2)
    simulated_cost = round(simulated_cost, 2)
    delta_cost = round(simulated_cost - baseline_cost, 2)
    starts = [row["forecast_start"] for row in rows if row.get("forecast_start")]
    ends = [row["forecast_end"] for row in rows if row.get("forecast_end")]
    return {
        "period_weeks": weeks,
        "active": active,
        "scenario": scenario,
        "forecast_label": config.get("forecast_label", "Prediksi mingguan"),
        "unverified_inventory": config.get("unverified_inventory", 0),
        "missing_forecasts": config.get("missing_forecasts", 0),
        "missing_costs": sum(row["unit_price"] <= 0 for row in rows),
        "changed": scenario != active,
        "forecast_start": min(starts).isoformat() if starts else None,
        "forecast_end": max(ends).isoformat() if ends else None,
        "mixed_periods": len(set(starts)) > 1,
        "baseline": {
            "total_items": len(items),
            "total_units": baseline_units,
            "total_estimated_cost": baseline_cost,
        },
        "simulated": {
            "total_items": len(items),
            "total_units": simulated_units,
            "total_estimated_cost": simulated_cost,
        },
        "delta": {
            "total_units": simulated_units - baseline_units,
            "total_estimated_cost": delta_cost,
            "cost_percent": round(delta_cost / baseline_cost * 100, 1) if baseline_cost else None,
            "changed_items": changed,
            "increased_items": increased,
            "decreased_items": decreased,
        },
        "items": items,
    }


def create_recommendation(
    db: Session,
    period_weeks: int,
    user: User | None,
    notes: str | None = None,
    forecast_source: str = "weekly",
) -> ProcurementRecommendation:
    config = dict(get_procurement_config(db), forecast_source=forecast_source)
    items = build_items(db, period_weeks, config)
    if not items:
        if forecast_source != "weekly":
            raise ValueError("Tidak ada produk dengan prakiraan dan saldo stok tercatat. Periksa inventaris.")
        raise ValueError(
            "Belum ada prakiraan lengkap untuk periode ini. Jalankan analisis dengan horizon yang sesuai."
        )
    prefix = f"PRC-{date.today():%Y%m%d}"
    count_today = db.scalar(
        select(func.count()).select_from(ProcurementRecommendation)
        .where(ProcurementRecommendation.code.like(f"{prefix}-%"))
    ) or 0
    code = f"{prefix}-{count_today + 1:03d}"
    assumptions = dict(config)
    if forecast_source == "weekly":
        active_count = db.scalar(select(func.count()).select_from(Medicine).where(Medicine.is_active.is_(True)))
        assumptions["missing_forecasts"] = max(0, (active_count or 0) - len(items))
    assumptions["missing_costs"] = sum(row["unit_price"] <= 0 for row in items)
    starts = [row.get("forecast_start") for row in items if row.get("forecast_start")]
    ends = [row.get("forecast_end") for row in items if row.get("forecast_end")]
    assumptions["mixed_periods"] = len(set(starts)) > 1
    if starts:
        assumptions["forecast_start"] = min(starts).isoformat()
    if ends:
        assumptions["forecast_end"] = max(ends).isoformat()
    recommendation = ProcurementRecommendation(
        code=code,
        period_weeks=period_weeks,
        status="draft",
        assumptions_json=json.dumps(assumptions, ensure_ascii=False),
        notes=notes,
        created_by=user.id if user else None,
    )
    db.add(recommendation)
    db.flush()
    total = 0.0
    for row in items:
        item = ProcurementItem(
            recommendation_id=recommendation.id,
            medicine_id=row["medicine_id"],
            current_stock=row["current_stock"],
            predicted_demand=row["predicted_demand"],
            safety_stock=row["safety_stock"],
            min_stock=row["min_stock"],
            recommended_qty=row["recommended_qty"],
            final_qty=row["final_qty"],
            unit_price=row["unit_price"],
            urgency=row["urgency"],
            reason=row["reason"],
        )
        total += row["final_qty"] * row["unit_price"]
        db.add(item)
    recommendation.total_estimated_cost = round(total, 2)
    log_activity(db, user, "procurement", f"Rekomendasi pengadaan {code} dibuat.", "procurement", recommendation.id)
    notify(db, "procurement", "Rekomendasi baru", f"{code} berisi {len(items)} usulan pembelian.", "info")
    db.commit()
    db.refresh(recommendation)
    return recommendation


def receipt_totals(recommendation: ProcurementRecommendation) -> dict[str, int | str]:
    """Ringkasan kemajuan penerimaan barang sebuah rekomendasi."""
    total_units = 0
    total_received = 0
    total_remaining = 0
    completed_items = 0
    for item in recommendation.items:
        received = item.received_qty or 0
        remaining = max(0, item.final_qty - received)
        total_units += item.final_qty
        total_received += received
        total_remaining += remaining
        if item.final_qty > 0 and remaining == 0:
            completed_items += 1
    if total_units > 0 and total_remaining == 0:
        receipt_status = "complete"
    elif total_received > 0:
        receipt_status = "partial"
    else:
        receipt_status = "none"
    return {
        "total_units": total_units,
        "total_received": total_received,
        "total_remaining": total_remaining,
        "completed_items": completed_items,
        "receipt_status": receipt_status,
    }


def receive_goods(
    db: Session,
    recommendation: ProcurementRecommendation,
    user: User,
    lines: list[tuple[int, int]],
    note: str | None = None,
) -> ProcurementReceipt:
    """Catat penerimaan barang (penuh/sebagian per item) dan perbarui stok.

    Seluruh baris divalidasi lebih dulu; bila satu baris melebihi sisa atau
    rekomendasi sudah diterima lengkap, tidak ada perubahan yang disimpan.
    Setiap item yang diterima menambah stok fisik dan stok sistem, lalu
    dicatat sebagai InventoryMovement dan rincian ProcurementReceiptItem.
    """
    if recommendation.status == "received":
        raise ValueError("Rekomendasi ini sudah diterima lengkap; penerimaan ulang tidak diperbolehkan.")
    if recommendation.status == "cancelled":
        raise ValueError("Rekomendasi yang dibatalkan tidak dapat diterima barangnya.")
    if recommendation.status not in RECEIVABLE_STATUSES:
        raise ValueError("Penerimaan barang hanya dapat dicatat untuk rekomendasi yang sudah disetujui.")
    if not lines:
        raise ValueError("Pilih minimal satu item dengan jumlah diterima lebih dari 0.")
    clean_note = (note or "").strip() or None
    if clean_note and len(clean_note) > 300:
        raise ValueError("Catatan penerimaan maksimal 300 karakter.")

    items_by_id = {item.id: item for item in recommendation.items}
    planned: list[tuple[ProcurementItem, int]] = []
    for item_id, quantity in lines:
        item = items_by_id.get(item_id)
        if item is None:
            raise ValueError(f"Item rekomendasi #{item_id} tidak ditemukan pada rekomendasi ini.")
        if quantity <= 0:
            raise ValueError("Jumlah diterima harus lebih dari 0.")
        name = item.medicine.name if item.medicine else f"Item #{item.id}"
        unit = item.medicine.unit if item.medicine else "unit"
        received = item.received_qty or 0
        remaining = item.final_qty - received
        if item.final_qty <= 0:
            raise ValueError(f"{name} tidak memiliki jumlah pembelian yang perlu diterima (0 {unit}).")
        if remaining <= 0:
            raise ValueError(f"{name} sudah diterima lengkap ({received} dari {item.final_qty} {unit}).")
        if quantity > remaining:
            raise ValueError(
                f"Jumlah diterima untuk {name} melebihi sisa ({quantity} > {remaining} {unit})."
            )
        planned.append((item, quantity))

    total = sum(quantity for _item, quantity in planned)
    receipt_count = db.scalar(
        select(func.count()).select_from(ProcurementReceipt)
        .where(ProcurementReceipt.recommendation_id == recommendation.id)
    ) or 0
    code = f"{recommendation.code}-R{receipt_count + 1:02d}"
    receipt = ProcurementReceipt(
        code=code,
        recommendation_id=recommendation.id,
        received_by=user.id,
        note=clean_note,
        total_quantity=total,
    )
    db.add(receipt)
    db.flush()

    now = utcnow()
    movement_note = f"Penerimaan {code} untuk {recommendation.code}"
    if clean_note:
        movement_note += f": {clean_note}"
    movement_note = movement_note[:300]
    for item, quantity in planned:
        inventory = db.scalar(select(Inventory).where(Inventory.medicine_id == item.medicine_id))
        if inventory is None:
            inventory = Inventory(medicine_id=item.medicine_id, system_stock=0, physical_stock=0)
            db.add(inventory)
            db.flush()
        before = inventory.physical_stock or 0
        inventory.physical_stock = before + quantity
        inventory.system_stock = (inventory.system_stock or 0) + quantity
        item.received_qty = (item.received_qty or 0) + quantity
        db.add(ProcurementReceiptItem(
            receipt_id=receipt.id,
            item_id=item.id,
            medicine_id=item.medicine_id,
            quantity=quantity,
            stock_before=before,
            stock_after=inventory.physical_stock,
        ))
        db.add(InventoryMovement(
            medicine_id=item.medicine_id,
            stock_before=before,
            stock_after=inventory.physical_stock,
            change_type=RECEIPT_CHANGE_TYPE,
            quantity_change=quantity,
            user_id=user.id,
            note=movement_note,
        ))

    remaining_after = sum(
        max(0, item.final_qty - (item.received_qty or 0)) for item in recommendation.items
    )
    complete = remaining_after == 0
    recommendation.status = "received" if complete else "partially_received"
    recommendation.received_at = now
    recommendation.received_by = user.id
    log_activity(
        db, user, "procurement",
        f"Penerimaan {code} untuk {recommendation.code}: {total} unit dari {len(planned)} item dicatat"
        + (" (diterima lengkap)." if complete else f" (sisa {remaining_after} unit)."),
        "procurement", recommendation.id,
    )
    if complete:
        notify(
            db, "procurement", "Pengadaan diterima lengkap",
            f"{code}: {recommendation.code} telah diterima lengkap ({total} unit pada penerimaan ini).",
            "success",
        )
    else:
        notify(
            db, "procurement", "Pengadaan diterima sebagian",
            f"{code}: {total} unit diterima untuk {recommendation.code}; sisa {remaining_after} unit.",
            "info",
        )
    db.commit()
    db.refresh(recommendation)
    return receipt


def serialize(recommendation: ProcurementRecommendation, detail: bool = True) -> dict[str, Any]:
    assumptions = json.loads(recommendation.assumptions_json) if recommendation.assumptions_json else {}
    totals = receipt_totals(recommendation)
    items = []
    if detail:
        for item in recommendation.items:
            received = item.received_qty or 0
            remaining = max(0, item.final_qty - received)
            items.append({
                "id": item.id,
                "medicine_id": item.medicine_id,
                "name": item.medicine.name if item.medicine else "",
                "code": item.medicine.code if item.medicine else "",
                "unit": item.medicine.unit if item.medicine else "",
                "category": item.medicine.category if item.medicine else "",
                "current_stock": item.current_stock,
                "predicted_demand": item.predicted_demand,
                "safety_stock": item.safety_stock,
                "min_stock": item.min_stock,
                "recommended_qty": item.recommended_qty,
                "final_qty": item.final_qty,
                "received_qty": received,
                "remaining_qty": remaining,
                "receipt_complete": remaining == 0,
                "unit_price": item.unit_price,
                "subtotal": round(item.final_qty * item.unit_price, 2),
                "urgency": item.urgency,
                "reason": item.reason,
                "adjustment_reason": item.adjustment_reason,
            })
    receipts = []
    if detail:
        ordered = sorted(
            recommendation.receipts,
            key=lambda entry: (entry.received_at or datetime.min, entry.id),
            reverse=True,
        )
        for receipt in ordered:
            receipts.append({
                "id": receipt.id,
                "code": receipt.code,
                "received_at": receipt.received_at.isoformat() if receipt.received_at else None,
                "received_by": receipt.received_by,
                "received_by_name": receipt.receiver.full_name if receipt.receiver else "Sistem",
                "note": receipt.note,
                "total_quantity": receipt.total_quantity,
                "items": [{
                    "id": line.id,
                    "item_id": line.item_id,
                    "medicine_id": line.medicine_id,
                    "name": line.medicine.name if line.medicine else "",
                    "code": line.medicine.code if line.medicine else "",
                    "unit": line.medicine.unit if line.medicine else "",
                    "quantity": line.quantity,
                    "stock_before": line.stock_before,
                    "stock_after": line.stock_after,
                } for line in receipt.items],
            })
    receiver = recommendation.receiver
    return {
        "id": recommendation.id,
        "code": recommendation.code,
        "period_weeks": recommendation.period_weeks,
        "status": recommendation.status,
        "status_label": status_label(recommendation.status),
        "total_estimated_cost": recommendation.total_estimated_cost,
        "created_at": recommendation.created_at.isoformat(),
        "updated_at": recommendation.updated_at.isoformat(),
        "notes": recommendation.notes,
        "assumptions": assumptions,
        "forecast_start": assumptions.get("forecast_start"),
        "forecast_end": assumptions.get("forecast_end"),
        "received_at": recommendation.received_at.isoformat() if recommendation.received_at else None,
        "received_by": recommendation.received_by,
        "received_by_name": receiver.full_name if receiver else None,
        "total_received_qty": totals["total_received"],
        "total_remaining_qty": totals["total_remaining"],
        "completed_items": totals["completed_items"],
        "receipt_status": totals["receipt_status"],
        "can_receive": (
            recommendation.status in RECEIVABLE_STATUSES and int(totals["total_remaining"]) > 0
        ),
        "receipt_count": len(recommendation.receipts),
        "receipts": receipts,
        "items": items,
        "total_items": len(recommendation.items),
        "total_units": totals["total_units"],
    }


def latest(db: Session) -> ProcurementRecommendation | None:
    return db.scalar(
        select(ProcurementRecommendation)
        .order_by(desc(ProcurementRecommendation.created_at), desc(ProcurementRecommendation.id))
        .limit(1)
    )
