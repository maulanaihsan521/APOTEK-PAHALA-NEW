"""Pengujian simulasi apa-jika pengadaan pada aplikasi desktop."""
from __future__ import annotations

import math
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("APOTEK_DESKTOP_INI", str(Path(tempfile.mkdtemp()) / "prefs.ini"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication

from app.core.api import ApiError
from app.pages.procurement import (
    ProcurementSimulationDialog,
    signed_number,
    signed_percent,
    signed_rupiah,
    simulation_message,
)

app = QApplication.instance() or QApplication([])

ACTIVE = {"lead_time_days": 10, "safety_stock_days": 20, "rounding_unit": 5}
MEDICINES = (
    {"medicine_id": 1, "name": "Obat A", "code": "A-1", "unit": "Strip",
     "current_stock": 120, "min_stock": 10, "predicted_demand": 100.0, "predicted": 100.0,
     "unit_price": 1000},
    {"medicine_id": 2, "name": "Obat B", "code": "B-2", "unit": "Box",
     "current_stock": 100, "min_stock": 10, "predicted_demand": 200.0, "predicted": 200.0,
     "unit_price": 500},
    # Minimum stok mendominasi sehingga jumlah usulannya tidak berubah di semua skenario uji.
    {"medicine_id": 3, "name": "Obat C", "code": "C-3", "unit": "Botol",
     "current_stock": 100, "min_stock": 200, "predicted_demand": 100.0, "predicted": 100.0,
     "unit_price": 100},
)


def _qty(medicine: dict, lead: int, safety: int, rounding: int) -> int:
    need = max(0.0, medicine["predicted"] + lead * 2 + safety * 2 - medicine["current_stock"])
    min_gap = max(0, medicine["min_stock"] - medicine["current_stock"])
    return int(math.ceil(max(need, min_gap) / rounding) * rounding)


def make_response(payload: dict) -> dict:
    scenario = {
        key: int(payload[key]) if payload.get(key) is not None else ACTIVE[key]
        for key in ACTIVE
    }
    items = []
    baseline_units = simulated_units = 0
    baseline_cost = simulated_cost = 0.0
    increased = decreased = 0
    for medicine in MEDICINES:
        base = _qty(medicine, ACTIVE["lead_time_days"], ACTIVE["safety_stock_days"], ACTIVE["rounding_unit"])
        sim = _qty(medicine, scenario["lead_time_days"], scenario["safety_stock_days"], scenario["rounding_unit"])
        base_subtotal = round(base * medicine["unit_price"], 2)
        sim_subtotal = round(sim * medicine["unit_price"], 2)
        delta_qty = sim - base
        if delta_qty > 0:
            increased += 1
        elif delta_qty < 0:
            decreased += 1
        baseline_units += base
        simulated_units += sim
        baseline_cost += base_subtotal
        simulated_cost += sim_subtotal
        items.append({
            "medicine_id": medicine["medicine_id"],
            "name": medicine["name"],
            "code": medicine["code"],
            "unit": medicine["unit"],
            "current_stock": medicine["current_stock"],
            "min_stock": medicine["min_stock"],
            "predicted_demand": medicine["predicted_demand"],
            "unit_price": medicine["unit_price"],
            "baseline": {
                "safety_stock": ACTIVE["safety_stock_days"],
                "lead_time_need": ACTIVE["lead_time_days"],
                "recommended_qty": base,
                "urgency": "sedang" if base else "rendah",
                "subtotal": base_subtotal,
            },
            "simulated": {
                "safety_stock": scenario["safety_stock_days"],
                "lead_time_need": scenario["lead_time_days"],
                "recommended_qty": sim,
                "urgency": "sedang" if sim else "rendah",
                "subtotal": sim_subtotal,
            },
            "delta_qty": delta_qty,
            "delta_cost": round(sim_subtotal - base_subtotal, 2),
            "changed": delta_qty != 0,
            "safety_changed": scenario["safety_stock_days"] != ACTIVE["safety_stock_days"],
            "urgency_changed": False,
        })
    baseline_cost = round(baseline_cost, 2)
    simulated_cost = round(simulated_cost, 2)
    delta_cost = round(simulated_cost - baseline_cost, 2)
    changed = scenario != ACTIVE
    return {
        "period_weeks": int(payload.get("period_weeks") or 4),
        "active": dict(ACTIVE),
        "scenario": scenario,
        "changed": changed,
        "forecast_start": "2026-11-16",
        "forecast_end": "2026-12-13",
        "mixed_periods": False,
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
            "changed_items": increased + decreased,
            "increased_items": increased,
            "decreased_items": decreased,
        },
        "items": items,
    }


class FakeApi:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail: str | None = None

    def post(self, path: str, json: dict | None = None, timeout: float = 0) -> dict:
        self.calls.append((path, dict(json or {})))
        if self.fail:
            raise ApiError(self.fail, 422)
        return make_response(json or {})


def wait_until(predicate, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


class SimulationHelpersTest(unittest.TestCase):
    def test_signed_formats(self):
        self.assertEqual(signed_number(12), "+12")
        self.assertEqual(signed_number(-1500), "−1.500")
        self.assertEqual(signed_number(0), "0")
        self.assertEqual(signed_rupiah(125000), "+Rp 125.000")
        self.assertEqual(signed_rupiah(-2500), "−Rp 2.500")
        self.assertEqual(signed_rupiah(0), "Rp 0")
        self.assertEqual(signed_percent(4.5), "+4,5%")
        self.assertEqual(signed_percent(-3.2), "−3,2%")
        self.assertEqual(signed_percent(0), "0%")
        self.assertEqual(signed_percent(None), "—")

    def test_summary_message_variants(self):
        default = simulation_message(make_response({"period_weeks": 4}))
        self.assertIn("sama dengan pengaturan aktif", default)
        changed = simulation_message(make_response({
            "period_weeks": 4, "lead_time_days": 0, "safety_stock_days": 0, "rounding_unit": 1,
        }))
        self.assertIn("waktu tunggu 0 hari", changed)
        self.assertIn("−100 unit", changed)
        self.assertIn("−Rp 70.000", changed)
        self.assertIn("2 dari 3 item berubah", changed)
        unchanged = simulation_message(make_response({
            "period_weeks": 4, "lead_time_days": 10, "safety_stock_days": 18, "rounding_unit": 5,
        }))
        self.assertIn("jumlah usulan tidak berubah", unchanged)


class SimulationDialogTest(unittest.TestCase):
    def test_dialog_loads_active_assumptions_and_updates_without_saving(self):
        api = FakeApi()
        dialog = ProcurementSimulationDialog(api, 4)
        self.addCleanup(dialog.deleteLater)

        # Tampilkan pemicu awal tanpa show() agar tidak bergantung pada layar.
        dialog._started = True
        dialog._run()
        self.assertTrue(wait_until(lambda: dialog._data is not None and dialog._ready))
        self.assertEqual(api.calls[0], ("/procurement/simulate", {"period_weeks": 4}))
        self.assertEqual((dialog.lead.value(), dialog.safety.value(), dialog.rounding.value()), (10, 20, 5))
        self.assertFalse(dialog.reset_button.isEnabled())
        self.assertIn("sama dengan pengaturan aktif", dialog.summary_banner.text.text())
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertEqual(dialog.tile_units.value.text(), "300 unit")
        self.assertEqual(dialog.tile_cost.value.text(), "Rp 130.000")
        self.assertEqual(dialog.tile_changed.value.text(), "0 dari 3 item")
        self.assertFalse(dialog.filter_changed.isEnabled())

        dialog.lead.setValue(0)
        dialog.safety.setValue(0)
        dialog.rounding.setValue(1)
        self.assertTrue(dialog.reset_button.isEnabled())
        self.assertTrue(dialog._debounce.isActive())
        dialog._run()
        self.assertFalse(dialog._debounce.isActive())
        self.assertTrue(wait_until(
            lambda: dialog._data["scenario"] == {"lead_time_days": 0, "safety_stock_days": 0, "rounding_unit": 1}
            and "Menghitung" not in dialog.summary_banner.text.text()
        ))
        path, payload = api.calls[-1]
        self.assertEqual(path, "/procurement/simulate")
        self.assertEqual(payload, {
            "period_weeks": 4, "lead_time_days": 0, "safety_stock_days": 0, "rounding_unit": 1,
        })
        self.assertIn("−100 unit", dialog.summary_banner.text.text())
        self.assertIn("−Rp 70.000", dialog.summary_banner.text.text())
        self.assertEqual(dialog.tile_units.value.text(), "200 unit")
        self.assertEqual(dialog.tile_cost.value.text(), "Rp 60.000")
        self.assertEqual(dialog.tile_changed.value.text(), "2 dari 3 item")
        self.assertTrue(dialog.filter_changed.isEnabled())
        self.assertEqual({dialog.table.item(row, 4).text() for row in (0, 1)}, {"100", "0"})
        self.assertEqual({dialog.table.item(row, 5).text() for row in (0, 1)}, {"−60", "−40"})
        self.assertEqual(dialog.table.item(2, 4).text(), "100")
        self.assertEqual(dialog.table.item(2, 5).text(), "0")

        dialog.filter_changed.setChecked(True)
        self.assertEqual(dialog.table.rowCount(), 2)

        # Asumsi yang membuat jumlah usulan sama menampilkan pesan tanpa perubahan.
        dialog.safety.setValue(18)
        dialog.lead.setValue(10)
        dialog.rounding.setValue(5)
        dialog._run()
        self.assertTrue(wait_until(
            lambda: dialog._data["changed"] and dialog._data["delta"]["changed_items"] == 0
            and "tidak berubah" in dialog.summary_banner.text.text()
        ))
        self.assertEqual(dialog.tile_changed.value.text(), "0 dari 3 item")
        self.assertFalse(dialog.filter_changed.isEnabled())
        self.assertFalse(dialog.filter_changed.isChecked())
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertEqual({dialog.table.item(row, 5).text() for row in range(3)}, {"0"})
        dialog.filter_changed.setChecked(True)
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertIn("Tidak ada item yang berubah", dialog.table.item(0, 0).text())
        dialog.filter_changed.setChecked(False)

        # Kembalikan ke asumsi aktif memuat ulang nilai dan hasil dasbor.
        dialog._reset()
        self.assertEqual((dialog.lead.value(), dialog.safety.value(), dialog.rounding.value()), (10, 20, 5))
        self.assertTrue(wait_until(lambda: dialog._data["changed"] is False))
        self.assertFalse(dialog.reset_button.isEnabled())
        self.assertIn("sama dengan pengaturan aktif", dialog.summary_banner.text.text())
        self.assertTrue(all(call[0] == "/procurement/simulate" for call in api.calls))

    def test_dialog_surfaces_server_error_and_recovers(self):
        api = FakeApi()
        dialog = ProcurementSimulationDialog(api, 4)
        self.addCleanup(dialog.deleteLater)
        dialog._started = True
        dialog._run()
        self.assertTrue(wait_until(lambda: dialog._ready))

        api.fail = "Prakiraan belum tersedia untuk periode ini."
        dialog.rounding.setValue(10)
        dialog._run()
        self.assertTrue(wait_until(lambda: dialog.summary_banner.text.text() == api.fail))
        self.assertEqual(dialog.summary_banner._tone, "danger")
        self.assertIsNone(dialog._data)
        self.assertEqual(dialog.table.rowCount(), 0)

        api.fail = None
        dialog._run()
        self.assertTrue(wait_until(lambda: dialog._data and dialog._data["scenario"]["rounding_unit"] == 10
                                   and "Menghitung" not in dialog.summary_banner.text.text()))
        self.assertEqual(dialog.summary_banner._tone, "info")


class SimulationPageTest(unittest.TestCase):
    def test_button_and_period_are_forwarded_to_dialog(self):
        from app.pages.procurement import ProcurementPage

        page = ProcurementPage(None, None, {"role": "petugas"})
        self.addCleanup(page.deleteLater)
        self.assertEqual(page.simulate_button.text(), "Simulasi Asumsi")
        self.assertFalse(page.simulate_button.isHidden())
        page._current = {"period_weeks": 8}
        opened = []

        class StubDialog:
            def __init__(self, api, period, parent):
                opened.append((api, period, parent))

            def exec(self):
                return 0

        with patch("app.pages.procurement.ProcurementSimulationDialog", StubDialog):
            page._simulate()
        self.assertEqual(opened, [(None, 8, page)])

        opened.clear()
        page._current = None
        with patch("app.pages.procurement.ProcurementSimulationDialog", StubDialog):
            page._simulate()
        self.assertEqual(opened, [(None, None, page)])


if __name__ == "__main__":
    unittest.main()
