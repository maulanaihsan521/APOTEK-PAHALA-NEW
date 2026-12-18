"""Simulasi apa-jika pengadaan: dampak asumsi tanpa menyimpan pengaturan."""
from __future__ import annotations

import pytest


def _ensure_forecasts(client, auth, ids, weeks: int = 4) -> None:
    for medicine_id in (ids["medicine_1"], ids["medicine_2"]):
        response = client.post(
            "/api/predictions/run",
            headers=auth("admin"),
            json={"medicine_id": medicine_id, "horizon_weeks": weeks},
        )
        assert response.status_code == 200, response.text


def _settings(client, auth) -> dict:
    response = client.get("/api/settings", headers=auth("admin"))
    assert response.status_code == 200, response.text
    return response.json()["procurement"]


def _simulate(client, auth, payload: dict | None = None):
    return client.post(
        "/api/procurement/simulate",
        headers=auth("petugas"),
        json=payload or {},
    )


def test_simulation_defaults_use_active_settings_without_saving(client, auth, ids):
    _ensure_forecasts(client, auth, ids)
    before = _settings(client, auth)
    recommendations_before = client.get("/api/procurement", headers=auth("petugas")).json()
    notifications_before = client.get("/api/notifications", headers=auth("admin")).json()
    activities_before = client.get("/api/activities", headers=auth("admin")).json()

    response = _simulate(client, auth)
    assert response.status_code == 200, response.text
    data = response.json()

    assert data["period_weeks"] == before["default_horizon_weeks"]
    assert data["scenario"] == data["active"] == {
        "lead_time_days": before["lead_time_days"],
        "safety_stock_days": before["safety_stock_days"],
        "rounding_unit": before["rounding_unit"],
    }
    assert data["changed"] is False
    assert data["baseline"] == data["simulated"]
    assert data["delta"]["total_units"] == 0
    assert data["delta"]["total_estimated_cost"] == 0
    assert data["delta"]["changed_items"] == 0
    assert data["items"]
    for item in data["items"]:
        assert item["baseline"] == item["simulated"]
        assert item["changed"] is False
        assert item["delta_qty"] == 0
        assert item["delta_cost"] == 0

    # Simulasi tidak menulis pengaturan, draf, notifikasi, atau aktivitas.
    assert _settings(client, auth) == before
    assert client.get("/api/procurement", headers=auth("petugas")).json() == recommendations_before
    assert client.get("/api/notifications", headers=auth("admin")).json() == notifications_before
    activities_after = client.get("/api/activities", headers=auth("admin")).json()
    assert len(activities_after) == len(activities_before)


def test_simulation_baseline_matches_generated_draft(client, auth, ids):
    _ensure_forecasts(client, auth, ids)
    generated = client.post(
        "/api/procurement/generate",
        headers=auth("admin"),
        json={"period_weeks": 4, "notes": "Pembanding simulasi"},
    )
    assert generated.status_code == 201, generated.text
    draft = generated.json()
    simulated = _simulate(client, auth, {"period_weeks": 4})
    assert simulated.status_code == 200, simulated.text
    data = simulated.json()

    assert data["baseline"]["total_items"] == draft["total_items"]
    assert data["baseline"]["total_units"] == draft["total_units"]
    assert data["baseline"]["total_estimated_cost"] == pytest.approx(draft["total_estimated_cost"])
    draft_items = {item["medicine_id"]: item for item in draft["items"]}
    for item in data["items"]:
        match = draft_items[item["medicine_id"]]
        assert item["baseline"]["recommended_qty"] == match["recommended_qty"]
        assert item["baseline"]["safety_stock"] == match["safety_stock"]
        assert item["predicted_demand"] == pytest.approx(match["predicted_demand"])
        assert item["unit_price"] == match["unit_price"]


def test_simulation_applies_temporary_assumptions(client, auth, ids):
    _ensure_forecasts(client, auth, ids)
    before = _settings(client, auth)
    baseline = _simulate(client, auth, {"period_weeks": 4}).json()

    lean = _simulate(client, auth, {
        "period_weeks": 4,
        "lead_time_days": 0,
        "safety_stock_days": 0,
        "rounding_unit": 1,
    })
    assert lean.status_code == 200, lean.text
    data = lean.json()
    assert data["active"] == baseline["active"]
    assert data["scenario"] == {"lead_time_days": 0, "safety_stock_days": 0, "rounding_unit": 1}
    assert data["changed"] is True
    for item in data["items"]:
        assert item["simulated"]["safety_stock"] == 0
        assert item["simulated"]["lead_time_need"] == 0
        assert item["simulated"]["recommended_qty"] <= item["baseline"]["recommended_qty"]
        assert item["simulated"]["recommended_qty"] == item["baseline"]["recommended_qty"] + item["delta_qty"]
        assert item["delta_cost"] == pytest.approx(
            item["simulated"]["subtotal"] - item["baseline"]["subtotal"]
        )
    assert data["simulated"]["total_units"] <= data["baseline"]["total_units"]
    assert data["delta"]["increased_items"] == 0
    assert data["delta"]["changed_items"] == data["delta"]["decreased_items"]
    assert data["delta"]["changed_items"] == sum(1 for item in data["items"] if item["changed"])
    assert data["simulated"]["total_estimated_cost"] == pytest.approx(
        sum(item["simulated"]["subtotal"] for item in data["items"])
    )
    assert data["delta"]["total_estimated_cost"] == pytest.approx(
        data["simulated"]["total_estimated_cost"] - data["baseline"]["total_estimated_cost"]
    )
    assert data["delta"]["cost_percent"] == pytest.approx(
        data["delta"]["total_estimated_cost"] / data["baseline"]["total_estimated_cost"] * 100, abs=0.1
    )

    generous = _simulate(client, auth, {
        "period_weeks": 4,
        "lead_time_days": 30,
        "safety_stock_days": 45,
        "rounding_unit": 10,
    })
    assert generous.status_code == 200, generous.text
    expanded = generous.json()
    for item in expanded["items"]:
        assert item["simulated"]["recommended_qty"] % 10 == 0
        assert item["simulated"]["recommended_qty"] >= item["baseline"]["recommended_qty"]
        assert item["simulated"]["safety_stock"] >= item["baseline"]["safety_stock"]
        assert item["simulated"]["lead_time_need"] >= item["baseline"]["lead_time_need"]
    assert expanded["simulated"]["total_units"] > baseline["baseline"]["total_units"]
    assert expanded["delta"]["decreased_items"] == 0
    assert expanded["delta"]["total_estimated_cost"] > 0

    # Pengaturan aktif tetap sama setelah simulasi.
    assert _settings(client, auth) == before


def test_simulation_validates_input_and_requires_login(client, auth):
    for payload in (
        {"lead_time_days": -1},
        {"safety_stock_days": 366},
        {"rounding_unit": 0},
        {"rounding_unit": 1001},
        {"period_weeks": 13},
    ):
        response = _simulate(client, auth, payload)
        assert response.status_code == 422, payload

    anonymous = client.post("/api/procurement/simulate", json={})
    assert anonymous.status_code == 401
