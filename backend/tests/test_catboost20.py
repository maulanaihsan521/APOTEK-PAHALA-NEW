from datetime import date, timedelta
import os
from pathlib import Path
import pytest

from app.database.database import SessionLocal
from app.ml import purchasing
from app.models.models import Sale
from app.services.procurement_service import build_items


def test_sources_require_admin(client, auth):
    for endpoint in ("simulate", "generate"):
        for source in ("fixed", "live"):
            response = client.post("/api/procurement/" + endpoint, headers=auth("petugas"),
                                   json={"forecast_source": source})
            assert response.status_code == 403


def test_fixed_period_and_code(client, auth, monkeypatch):
    with pytest.raises(ValueError):
        purchasing.fixed(date(2026, 12, 31), 1)
    monkeypatch.setattr(purchasing, "fixed", lambda *_: {"TEST-AML": 143.5, "UNKNOWN": 111})
    payload = {"forecast_source": "fixed", "period_weeks": 2}
    result = client.post("/api/procurement/simulate", headers=auth(), json=payload)
    assert result.status_code == 200, result.text
    assert [r["predicted_demand"] for r in result.json()["items"]] == [143.5]
    from app.services.procurement_service import create_recommendation, serialize
    with SessionLocal() as db:
        from app.models.models import User
        from sqlalchemy import select
        admin = db.scalar(select(User).where(User.username == "admin"))
        monkeypatch.setattr(db, "commit", db.flush)
        row = create_recommendation(db, 2, admin, forecast_source="fixed")
        saved = serialize(row)
        assert saved["assumptions"]["forecast_source"] == "fixed"
        assert saved["items"][0]["predicted_demand"] == 143.5
        db.rollback()


def test_live_uses_new_sales(ids):
    with SessionLocal() as db:
        def total():
            return next(row["predicted_demand"] for row in build_items(db, 2, {"forecast_source": "live"})
                        if row["medicine_id"] == ids["medicine_1"])
        for i in range(30):
            db.add(Sale(transaction_code=f"NEW-{i}", medicine_id=ids["medicine_1"],
                        sale_date=date.today()-timedelta(weeks=i, days=1),
                        quantity=i%7+1, unit_price=1, total_price=i%7+1))
        db.flush()
        original = total()
        db.add(Sale(transaction_code="NEW-X", medicine_id=ids["medicine_1"],
                    sale_date=date.today()-timedelta(days=1), quantity=900, unit_price=1, total_price=900))
        db.flush()
        assert total() > original
        db.rollback()


def test_constant_and_short():
    assert purchasing.fit({1: [2.]*24}, 4) == ({1: 8.}, False)
    with pytest.raises(ValueError):
        purchasing.fit({}, 4)


@pytest.mark.skipif(not os.getenv("APOTEK_TEST_PACKAGE"), reason="ZIP final lokal")
def test_prorate_real(monkeypatch):
    source = Path(os.environ["APOTEK_TEST_PACKAGE"])
    monkeypatch.setattr(purchasing, "MODEL_DIR", source.parent)
    monkeypatch.setattr(purchasing, "ZipFile", lambda _: __import__("zipfile").ZipFile(source))
    jan = purchasing.fixed(date(2026, 1, 1), 1)
    feb = purchasing.fixed(date(2026, 2, 1), 1)
    cross = purchasing.fixed(date(2026, 1, 30), 1)
    assert len(cross) == len(jan) > 0
    assert all(cross[k] == pytest.approx((2*jan[k]+5*feb[k])/7) for k in jan)

def test_placeholder_zero_is_not_a_stock_count(ids, monkeypatch):
    from app.models.models import Medicine
    from app.services.procurement_service import simulate
    with SessionLocal() as db:
        first = db.get(Medicine, ids["medicine_1"])
        second = db.get(Medicine, ids["medicine_2"])
        monkeypatch.setattr(purchasing, "fixed", lambda *_: {first.code: 30, second.code: 80})
        first.inventory.physical_stock = 0
        first.inventory.last_opname_date = None
        db.flush()
        data = simulate(db, 1, {"forecast_source": "fixed"})
        assert data["unverified_inventory"] >= 1
        assert first.id not in {r["medicine_id"] for r in data["items"]}
        first.inventory.last_opname_date = date.today()
        db.flush()
        data = simulate(db, 1, {"forecast_source": "fixed"})
        assert {first.id, second.id} <= {r["medicine_id"] for r in data["items"]}
        db.rollback()


def test_unknown_cost_never_uses_selling_price(ids, monkeypatch):
    from app.models.models import Medicine
    from app.services.procurement_service import simulate
    with SessionLocal() as db:
        first = db.get(Medicine, ids["medicine_1"])
        monkeypatch.setattr(purchasing, "fixed", lambda *_: {first.code: 600})
        first.cost_price = 0
        first.price = 8000
        db.flush()
        data = simulate(db, 1, {"forecast_source": "fixed"})
        assert data["missing_costs"] == 1
        assert data["simulated"]["total_units"] > 0
        assert data["simulated"]["total_estimated_cost"] == 0
        first.cost_price = 175.75
        db.flush()
        data = simulate(db, 1, {"forecast_source": "fixed"})
        assert data["missing_costs"] == 0
        assert data["simulated"]["total_estimated_cost"] == data["simulated"]["total_units"] * 175.75
        db.rollback()


def test_zero_forecast_does_not_inflate_urgency():
    from app.services.procurement_service import line_plan
    for current in (0, 5):
        plan = line_plan(0, current, 0, 1, 0, 0, 1)
        assert plan["recommended_qty"] == 0 and plan["urgency"] == "rendah"
    assert line_plan(0, 0, 5, 1, 0, 0, 1)["recommended_qty"] == 5


def test_cost_edit_role_and_validation(client, auth, ids):
    path = f"/api/medicines/{ids['medicine_1']}"
    admin, staff = auth(), auth("petugas")
    original = client.get(path, headers=admin).json()
    assert "cost_price" not in client.get(path, headers=staff).json()
    assert client.put(path, headers=staff, json={"cost_price": 12}).status_code == 403
    assert client.put(path, headers=admin, json={"cost_price": -2}).status_code == 422
    try:
        saved = client.put(path, headers=admin, json={"cost_price": 991.05}).json()
        assert saved["cost_price"] == 991.05 and saved["price"] == original["price"]
        assert saved["stock_thresholds_auto"] == original["stock_thresholds_auto"]
    finally:
        client.put(path, headers=admin, json={"cost_price": original["cost_price"]})


def test_live_does_not_use_today_tomorrow_or_demo_sales(ids, monkeypatch):
    from app.models.models import Medicine
    with SessionLocal() as db:
        item = db.get(Medicine, ids["medicine_1"])
        visits = []
        monkeypatch.setattr(purchasing, "fit", lambda x, _: (visits.append(x) or {item.id: 5}, True))
        for i in (1, 168):
            db.add(Sale(transaction_code=f"VALID-{i}", medicine_id=item.id,
                        sale_date=date.today()-timedelta(days=i), quantity=2, unit_price=1, total_price=2))
        db.flush()
        purchasing.plan(db, [item], 1, "live")
        for i in (-1, 0, 1):
            db.add(Sale(transaction_code=f"EXCLUDED-{i}", medicine_id=item.id,
                        sale_date=date.today()+timedelta(days=i), quantity=999, unit_price=1,
                        total_price=999, is_demo=i < 0))
        db.flush()
        purchasing.plan(db, [item], 1, "live")
        assert visits[0] == visits[1] and item.id in visits[0]
        db.rollback()
