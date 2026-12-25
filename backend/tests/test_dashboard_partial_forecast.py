"""Dashboard tidak menghilangkan seluruh prediksi saat model belum merata antarobat."""
from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace as Obj

from app.database.database import SessionLocal
from app.services import dashboard_service


def _run(start, weeks, backtest_days=()):
    results = []
    for i, value in enumerate(weeks, start=1):
        day = start + timedelta(weeks=i - 1)
        results.append(Obj(week_number=i, target_date=day, kind="forecast", predicted_value=float(value)))
    for i, day in enumerate(backtest_days):
        results.append(Obj(week_number=i + 1, target_date=day, kind="backtest", predicted_value=10.0 + i))
    return Obj(start_date=start, model_name="uji", results=results)


def test_partial_backtest_and_mixed_horizon_still_shown(monkeypatch):
    with SessionLocal() as db:
        end = db.scalar(dashboard_service.select(dashboard_service.func.max(dashboard_service.Sale.sale_date)))
        monday = end - timedelta(days=end.weekday())
        days = [monday - timedelta(weeks=i) for i in reversed(range(4))]
        runs = {
            1: _run(date(2026, 11, 23), [10, 12, 14, 16], days[:3]),
            2: _run(date(2026, 11, 30), [5, 6, 7, 8], days[1:3]),
        }

        monkeypatch.setattr(dashboard_service, "latest_runs_by_medicine", lambda _db: runs)
        data = dashboard_service.dashboard_overview(db, weeks=4)

        # Kartu prediksi tetap menampilkan total tiap obat walau start_date berbeda (horizon 0).
        assert any(
            item["medicine_id"] == 1 and item["predicted"] == 52
            for item in data["top_medicines"]
        )
        # Seri backtest grafik tidak seluruhnya None pada pekan non-parsial.
        non_partial = [v for label, v in zip(data["trend"]["labels"], data["trend"]["predicted"]) if not label.endswith("*")]
        assert non_partial and any(v is not None for v in non_partial)
