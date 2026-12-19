"""Penerimaan barang pengadaan: stok bertambah, mutasi tercatat, tanpa duplikasi."""
from __future__ import annotations

from sqlalchemy import create_engine, text

from app.database.database import ensure_schema


def _ensure_forecasts(client, auth, ids, weeks: int = 4) -> None:
    for medicine_id in (ids["medicine_1"], ids["medicine_2"]):
        response = client.post(
            "/api/predictions/run",
            headers=auth("admin"),
            json={"medicine_id": medicine_id, "horizon_weeks": weeks},
        )
        assert response.status_code == 200, response.text


def _generate(client, auth, notes: str = "Uji penerimaan barang") -> dict:
    response = client.post(
        "/api/procurement/generate",
        headers=auth("admin"),
        json={"period_weeks": 4, "notes": notes},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _set_quantities(client, auth, recommendation: dict, values: list[int]) -> dict:
    assert len(values) <= len(recommendation["items"])
    latest = recommendation
    for item, quantity in zip(recommendation["items"], values):
        response = client.patch(
            f"/api/procurement/{recommendation['id']}/items/{item['id']}",
            headers=auth("admin"),
            json={"final_qty": quantity, "reason": "Penyesuaian jumlah untuk pengujian penerimaan"},
        )
        assert response.status_code == 200, response.text
        latest = response.json()
    return latest


def _prepare_approved(client, auth, ids, values: list[int] = (10, 7)) -> dict:
    _ensure_forecasts(client, auth, ids)
    draft = _generate(client, auth)
    _set_quantities(client, auth, draft, list(values))
    approved = client.post(
        f"/api/procurement/{draft['id']}/approve", headers=auth("admin")
    )
    assert approved.status_code == 200, approved.text
    return approved.json()


def _inventory(client, auth) -> dict[int, dict]:
    response = client.get("/api/inventory", headers=auth("admin"))
    assert response.status_code == 200, response.text
    return {row["medicine_id"]: row for row in response.json()}


def _movements(client, auth, medicine_id: int) -> list[dict]:
    response = client.get(
        "/api/inventory/movements",
        headers=auth("admin"),
        params={"medicine_id": medicine_id, "page_size": 200},
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _receive(client, auth, recommendation_id: int, items: list[dict], note: str | None = None, role: str = "admin"):
    payload: dict = {"items": items}
    if note is not None:
        payload["note"] = note
    return client.post(
        f"/api/procurement/{recommendation_id}/receive",
        headers=auth(role),
        json=payload,
    )


def _notification_titles(client, auth) -> list[str]:
    response = client.get("/api/notifications", headers=auth("admin"), params={"limit": 100})
    assert response.status_code == 200, response.text
    return [row["title"] for row in response.json()["items"]]


def test_receive_partial_then_complete_updates_stock_and_blocks_repeat(client, auth, ids):
    recommendation = _prepare_approved(client, auth, ids, [10, 7])
    rec_id = recommendation["id"]
    first, second = recommendation["items"][0], recommendation["items"][1]

    assert recommendation["status"] == "approved"
    assert recommendation["status_label"] == "Disetujui"
    assert recommendation["receipt_status"] == "none"
    assert recommendation["total_units"] == 17
    assert recommendation["total_received_qty"] == 0
    assert recommendation["total_remaining_qty"] == 17
    assert recommendation["completed_items"] == 0
    assert recommendation["can_receive"] is True
    assert recommendation["receipt_count"] == 0
    assert recommendation["receipts"] == []
    assert recommendation["received_at"] is None
    assert first["received_qty"] == 0 and first["remaining_qty"] == 10
    assert second["received_qty"] == 0 and second["remaining_qty"] == 7

    before_inventory = _inventory(client, auth)
    first_stock = before_inventory[first["medicine_id"]]
    second_stock = before_inventory[second["medicine_id"]]
    first_moves_before = _movements(client, auth, first["medicine_id"])
    second_moves_before = _movements(client, auth, second["medicine_id"])
    activities_before = client.get(
        "/api/activities", headers=auth("admin"), params={"page_size": 100, "activity_type": "procurement"}
    ).json()["total"]

    # Petugas tidak boleh mencatat penerimaan; stok tidak berubah.
    forbidden = _receive(client, auth, rec_id, [{"item_id": first["id"], "quantity": 4}], role="petugas")
    assert forbidden.status_code == 403
    assert _inventory(client, auth)[first["medicine_id"]]["physical_stock"] == first_stock["physical_stock"]

    # Penerimaan sebagian item pertama.
    partial = _receive(
        client, auth, rec_id, [{"item_id": first["id"], "quantity": 4}], note="Surat jalan SJ-001"
    )
    assert partial.status_code == 200, partial.text
    data = partial.json()
    assert data["status"] == "partially_received"
    assert data["status_label"] == "Diterima sebagian"
    assert data["receipt_status"] == "partial"
    assert data["can_receive"] is True
    assert data["total_received_qty"] == 4
    assert data["total_remaining_qty"] == 13
    assert data["completed_items"] == 0
    assert data["receipt_count"] == 1
    assert data["received_by_name"] == "Admin Pengujian"
    assert data["received_at"]
    items = {item["id"]: item for item in data["items"]}
    assert items[first["id"]]["received_qty"] == 4
    assert items[first["id"]]["remaining_qty"] == 6
    assert items[first["id"]]["receipt_complete"] is False
    assert items[second["id"]]["received_qty"] == 0
    assert items[second["id"]]["remaining_qty"] == 7
    receipt = data["receipts"][0]
    assert receipt["code"] == f"{recommendation['code']}-R01"
    assert receipt["note"] == "Surat jalan SJ-001"
    assert receipt["received_by_name"] == "Admin Pengujian"
    assert receipt["total_quantity"] == 4
    assert len(receipt["items"]) == 1
    line = receipt["items"][0]
    assert line["item_id"] == first["id"]
    assert line["medicine_id"] == first["medicine_id"]
    assert line["quantity"] == 4
    assert line["stock_before"] == first_stock["physical_stock"]
    assert line["stock_after"] == first_stock["physical_stock"] + 4

    after_inventory = _inventory(client, auth)
    assert after_inventory[first["medicine_id"]]["physical_stock"] == first_stock["physical_stock"] + 4
    assert after_inventory[first["medicine_id"]]["system_stock"] == first_stock["system_stock"] + 4
    assert after_inventory[first["medicine_id"]]["difference"] == first_stock["difference"]
    assert after_inventory[second["medicine_id"]]["physical_stock"] == second_stock["physical_stock"]
    assert after_inventory[second["medicine_id"]]["system_stock"] == second_stock["system_stock"]

    first_moves = _movements(client, auth, first["medicine_id"])
    assert len(first_moves) == len(first_moves_before) + 1
    movement = first_moves[0]
    assert movement["change_type"] == "penerimaan_pengadaan"
    assert movement["quantity_change"] == 4
    assert movement["stock_before"] == first_stock["physical_stock"]
    assert movement["stock_after"] == first_stock["physical_stock"] + 4
    assert movement["user"] == "Admin Pengujian"
    assert receipt["code"] in (movement["note"] or "")
    assert "Surat jalan SJ-001" in (movement["note"] or "")
    assert len(_movements(client, auth, second["medicine_id"])) == len(second_moves_before)

    assert "Pengadaan diterima sebagian" in _notification_titles(client, auth)
    activities = client.get(
        "/api/activities", headers=auth("admin"), params={"page_size": 100, "activity_type": "procurement"}
    ).json()
    assert activities["total"] == activities_before + 1
    assert any(
        receipt["code"] in row["description"] and "Penerimaan" in row["description"]
        for row in activities["items"]
    )

    # Daftar riwayat sudah memuat ringkasan penerimaan.
    history = client.get("/api/procurement", headers=auth("petugas")).json()
    listed = next(row for row in history if row["id"] == rec_id)
    assert listed["status"] == "partially_received"
    assert listed["status_label"] == "Diterima sebagian"
    assert listed["total_received_qty"] == 4
    assert listed["total_remaining_qty"] == 13
    assert listed["can_receive"] is True
    assert listed["receipts"] == [] and listed["items"] == []

    # Melebihi sisa ditolak tanpa mengubah apa pun.
    over = _receive(client, auth, rec_id, [{"item_id": first["id"], "quantity": 7}])
    assert over.status_code == 400
    assert "melebihi sisa" in over.json()["detail"]
    unchanged = client.get(f"/api/procurement/{rec_id}", headers=auth("admin")).json()
    assert unchanged["total_received_qty"] == 4
    assert unchanged["receipt_count"] == 1
    assert _inventory(client, auth)[first["medicine_id"]]["physical_stock"] == first_stock["physical_stock"] + 4

    # Selesaikan item pertama; rekomendasi masih diterima sebagian.
    finish_first = _receive(client, auth, rec_id, [{"item_id": first["id"], "quantity": 6}])
    assert finish_first.status_code == 200, finish_first.text
    data = finish_first.json()
    assert data["status"] == "partially_received"
    assert data["completed_items"] == 1
    assert data["total_received_qty"] == 10
    assert data["total_remaining_qty"] == 7
    assert data["receipt_count"] == 2
    assert data["receipts"][0]["code"] == f"{recommendation['code']}-R02"
    assert data["receipts"][1]["code"] == f"{recommendation['code']}-R01"
    items = {item["id"]: item for item in data["items"]}
    assert items[first["id"]]["received_qty"] == 10
    assert items[first["id"]]["remaining_qty"] == 0
    assert items[first["id"]]["receipt_complete"] is True

    # Item kedua sudah tidak punya sisa? Masih 7; item pertama yang lengkap ditolak.
    extra_first = _receive(client, auth, rec_id, [{"item_id": first["id"], "quantity": 1}])
    assert extra_first.status_code == 400
    assert "sudah diterima lengkap" in extra_first.json()["detail"]

    # Selesaikan item kedua -> diterima lengkap.
    finish_second = _receive(client, auth, rec_id, [{"item_id": second["id"], "quantity": 7}], note="SJ-002")
    assert finish_second.status_code == 200, finish_second.text
    data = finish_second.json()
    assert data["status"] == "received"
    assert data["status_label"] == "Diterima lengkap"
    assert data["receipt_status"] == "complete"
    assert data["can_receive"] is False
    assert data["total_received_qty"] == 17
    assert data["total_remaining_qty"] == 0
    assert data["completed_items"] == 2
    assert data["receipt_count"] == 3
    assert data["receipts"][0]["code"] == f"{recommendation['code']}-R03"
    assert data["receipts"][0]["note"] == "SJ-002"
    assert all(item["remaining_qty"] == 0 for item in data["items"])

    final_inventory = _inventory(client, auth)
    assert final_inventory[first["medicine_id"]]["physical_stock"] == first_stock["physical_stock"] + 10
    assert final_inventory[first["medicine_id"]]["system_stock"] == first_stock["system_stock"] + 10
    assert final_inventory[second["medicine_id"]]["physical_stock"] == second_stock["physical_stock"] + 7
    assert final_inventory[second["medicine_id"]]["system_stock"] == second_stock["system_stock"] + 7
    second_moves = _movements(client, auth, second["medicine_id"])
    assert len(second_moves) == len(second_moves_before) + 1
    assert second_moves[0]["change_type"] == "penerimaan_pengadaan"
    assert second_moves[0]["quantity_change"] == 7
    assert second_moves[0]["stock_after"] == second_stock["physical_stock"] + 7
    assert "Pengadaan diterima lengkap" in _notification_titles(client, auth)

    # Penerimaan ulang (duplikat) ditolak dan tidak menambah stok/mutasi.
    repeated = _receive(client, auth, rec_id, [{"item_id": second["id"], "quantity": 1}])
    assert repeated.status_code == 400
    assert "sudah diterima lengkap" in repeated.json()["detail"]
    assert _inventory(client, auth)[second["medicine_id"]]["physical_stock"] == second_stock["physical_stock"] + 7
    assert len(_movements(client, auth, second["medicine_id"])) == len(second_moves_before) + 1
    unchanged = client.get(f"/api/procurement/{rec_id}", headers=auth("admin")).json()
    assert unchanged["status"] == "received"
    assert unchanged["receipt_count"] == 3

    # Setelah diterima lengkap: tidak bisa dibatalkan, diubah, atau disetujui ulang.
    cancel = client.post(f"/api/procurement/{rec_id}/cancel", headers=auth("admin"))
    assert cancel.status_code == 400
    edit = client.patch(
        f"/api/procurement/{rec_id}/items/{second['id']}",
        headers=auth("admin"),
        json={"final_qty": 99, "reason": "Coba ubah setelah diterima"},
    )
    assert edit.status_code == 400
    approve_again = client.post(f"/api/procurement/{rec_id}/approve", headers=auth("admin"))
    assert approve_again.status_code == 400

    # Ekspor dan laporan tetap berjalan dengan status penerimaan.
    export = client.get(
        f"/api/procurement/{rec_id}/export", headers=auth("admin"), params={"fmt": "pdf"}
    )
    assert export.status_code == 200
    assert export.headers["content-type"].startswith("application/pdf")
    report = client.get(
        "/api/reports/summary", headers=auth("admin"), params={"type": "procurement"}
    )
    assert report.status_code == 200, report.text
    summary = dict(report.json()["summary"])
    assert summary["Status"] == "Diterima lengkap"
    assert summary["Barang diterima"] == "17 dari 17 unit"


def test_receive_guards_validation_and_rollback(client, auth, ids):
    _ensure_forecasts(client, auth, ids)
    draft = _generate(client, auth, "Uji validasi penerimaan")
    _set_quantities(client, auth, draft, [5, 3])
    draft_item = draft["items"][0]
    inventory_before = _inventory(client, auth)
    moves_before = len(_movements(client, auth, draft_item["medicine_id"]))

    # Draf belum boleh diterima.
    on_draft = _receive(client, auth, draft["id"], [{"item_id": draft_item["id"], "quantity": 1}])
    assert on_draft.status_code == 400
    assert "disetujui" in on_draft.json()["detail"]

    # Draf yang dibatalkan juga tidak bisa diterima.
    cancelled = client.post(f"/api/procurement/{draft['id']}/cancel", headers=auth("admin"))
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    on_cancelled = _receive(client, auth, draft["id"], [{"item_id": draft_item["id"], "quantity": 1}])
    assert on_cancelled.status_code == 400
    assert "dibatalkan" in on_cancelled.json()["detail"]

    # Rekomendasi baru: satu item berjumlah 0, satu item berjumlah 2.
    second = _generate(client, auth, "Uji validasi kedua")
    second = _set_quantities(client, auth, second, [0, 2])
    first, other = second["items"][0], second["items"][1]
    approved = client.post(f"/api/procurement/{second['id']}/approve", headers=auth("admin"))
    assert approved.status_code == 200, approved.text
    assert approved.json()["can_receive"] is True

    inventory_before = _inventory(client, auth)
    moves_before = len(_movements(client, auth, first["medicine_id"]))

    # Item tanpa jumlah pembelian ditolak.
    zero_target = _receive(client, auth, second["id"], [{"item_id": first["id"], "quantity": 1}])
    assert zero_target.status_code == 400
    assert "tidak memiliki jumlah pembelian" in zero_target.json()["detail"]

    # Validasi payload (422) dan item asing (400).
    invalid_payloads = [
        {"items": []},
        {"items": [{"item_id": other["id"], "quantity": 0}]},
        {"items": [{"item_id": other["id"], "quantity": -2}]},
        {"items": [{"item_id": other["id"], "quantity": 1}, {"item_id": other["id"], "quantity": 1}]},
        {"items": [{"item_id": other["id"], "quantity": 1}], "note": "x" * 301},
    ]
    for payload in invalid_payloads:
        response = client.post(
            f"/api/procurement/{second['id']}/receive", headers=auth("admin"), json=payload
        )
        assert response.status_code == 422, payload
    unknown = _receive(client, auth, second["id"], [{"item_id": 999_999, "quantity": 1}])
    assert unknown.status_code == 400
    assert "tidak ditemukan" in unknown.json()["detail"]
    anonymous = client.post(
        f"/api/procurement/{second['id']}/receive",
        json={"items": [{"item_id": other["id"], "quantity": 1}]},
    )
    assert anonymous.status_code == 401

    # Tidak ada perubahan setelah semua percobaan gagal.
    still = client.get(f"/api/procurement/{second['id']}", headers=auth("admin")).json()
    assert still["status"] == "approved"
    assert still["receipt_count"] == 0
    assert still["total_received_qty"] == 0
    assert _inventory(client, auth)[other["medicine_id"]]["physical_stock"] == inventory_before[other["medicine_id"]]["physical_stock"]
    assert len(_movements(client, auth, first["medicine_id"])) == moves_before

    # Penerimaan sebagian kecil dengan catatan kosong; catatan disimpan None.
    accepted = _receive(
        client, auth, second["id"], [{"item_id": other["id"], "quantity": 2}], note="   "
    )
    assert accepted.status_code == 200, accepted.text
    data = accepted.json()
    assert data["status"] == "received"
    assert data["receipt_status"] == "complete"
    assert data["receipts"][0]["code"] == f"{second['code']}-R01"
    assert data["receipts"][0]["note"] is None
    assert data["total_received_qty"] == 2
    assert data["total_units"] == 2
    assert data["completed_items"] == 1
    moves = _movements(client, auth, other["medicine_id"])
    assert moves[0]["note"] == f"Penerimaan {second['code']}-R01 untuk {second['code']}"

    # Melebihi sisa pada item yang masih tersisa (sisa 3) ditolak; item 0 tidak dihitung.
    over = _receive(client, auth, second["id"], [{"item_id": other["id"], "quantity": 1}])
    assert over.status_code == 400
    assert "sudah diterima lengkap" in over.json()["detail"]


def test_old_procurement_database_is_migrated(tmp_path):
    path = tmp_path / "old.db"
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(text(
                "CREATE TABLE procurement_recommendations ("
                "id INTEGER PRIMARY KEY, code VARCHAR(40) NOT NULL, period_weeks INTEGER, "
                "status VARCHAR(20), total_estimated_cost FLOAT, assumptions_json TEXT, "
                "notes VARCHAR(300), created_by INTEGER, created_at DATETIME, updated_at DATETIME)"
            ))
            connection.execute(text(
                "CREATE TABLE procurement_items ("
                "id INTEGER PRIMARY KEY, recommendation_id INTEGER NOT NULL, medicine_id INTEGER NOT NULL, "
                "current_stock INTEGER, predicted_demand FLOAT, safety_stock INTEGER, min_stock INTEGER, "
                "recommended_qty INTEGER, final_qty INTEGER, unit_price FLOAT, urgency VARCHAR(20), "
                "reason VARCHAR(400), adjustment_reason VARCHAR(400))"
            ))
            connection.execute(text(
                "INSERT INTO procurement_recommendations (id, code, period_weeks, status, total_estimated_cost) "
                "VALUES (1, 'PRC-LAMA-001', 4, 'approved', 1000)"
            ))
            connection.execute(text(
                "INSERT INTO procurement_items (id, recommendation_id, medicine_id, final_qty) "
                "VALUES (1, 1, 1, 5)"
            ))
        ensure_schema(bind=engine)
        ensure_schema(bind=engine)  # idempoten
        with engine.connect() as connection:
            rec_columns = {
                row[1]: row for row in connection.exec_driver_sql("PRAGMA table_info(procurement_recommendations)")
            }
            item_columns = {
                row[1]: row for row in connection.exec_driver_sql("PRAGMA table_info(procurement_items)")
            }
            tables = {
                row[0] for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            assert {"received_at", "received_by"} <= set(rec_columns)
            assert "received_qty" in item_columns
            assert {"procurement_receipts", "procurement_receipt_items", "revoked_tokens"} <= tables
            recommendation = connection.exec_driver_sql(
                "SELECT received_at, received_by, status FROM procurement_recommendations WHERE id = 1"
            ).one()
            assert recommendation == (None, None, "approved")
            item = connection.exec_driver_sql(
                "SELECT received_qty, final_qty FROM procurement_items WHERE id = 1"
            ).one()
            assert item == (0, 5)
    finally:
        engine.dispose()
