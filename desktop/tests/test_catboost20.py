"""Regresi antarmuka pengadaan dan simulasi dari model akhir."""
from datetime import date
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("APOTEK_DESKTOP_INI", str(Path(tempfile.mkdtemp()) / "prefs.ini"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QWidget
from app.components.dialogs import MedicineDialog
from app.components.monthly_panel import MonthlyPanel
from app.pages import procurement as pr

app = QApplication.instance() or QApplication([])


def test_calendar_limits_both_dialogs():
    assert pr.fixed_weeks(date(2026, 12, 24)) == 1
    assert pr.fixed_weeks(date(2026, 12, 25)) == 0
    assert pr.fixed_weeks(date(2027, 1, 1)) == 0
    parent = QWidget()
    parent.is_admin = True
    with patch.object(pr, "fixed_weeks", return_value=1):
        create = pr.GenerateDialog(None, parent)
        sim = pr.ProcurementSimulationDialog(None, 4, parent)
        for dlg, box in [(create, create.period), (sim, sim.duration)]:
            dlg.source.setCurrentIndex(dlg.source.findData("fixed"))
            assert box.currentData() == 1
            assert not box.model().item(box.findData(4)).isEnabled()
            dlg.source.setCurrentIndex(dlg.source.findData("live"))
            assert box.model().item(box.findData(4)).isEnabled()
        sim._debounce.stop()
    with patch.object(pr, "fixed_weeks", return_value=0):
        selector = pr.source_selector(parent)
        assert not selector.model().item(selector.findData("fixed")).isEnabled()
    parent.is_admin = False
    assert pr.source_selector(parent).count() == 1
    parent.deleteLater()


def test_budget_status_and_skipped_stock():
    assert pr.budget_total(0, 2, 2) == "—"
    assert pr.budget_total(1000, 1, 2) != "—"
    note = pr.coverage_warning({"unverified_inventory": 2, "missing_forecasts": 3, "missing_costs": 4})
    assert all(x in note for x in ["2 obat", "3 obat", "4 obat", "harga beli"])


def test_edit_cost_keeps_automatic_stock():
    class Api:
        def put(self, url, data):
            self.saved = data
    api = Api()
    d = MedicineDialog(api, {"id": 1, "name": "Sampel", "code": "1", "min_stock": 4,
                             "safety_stock": 3, "price": 907.22, "cost_price": 720.16})
    assert d.cost.value() == 720.16
    d.cost.setValue(722.31)
    d._submit_async = lambda task, callback: task()
    d._save_medicine()
    assert api.saved["cost_price"] == 722.31
    assert not {"price", "min_stock", "safety_stock", "physical_stock"}.intersection(api.saved)
    d.deleteLater()


def test_per_product_simulation_resets_on_switch():
    panel = MonthlyPanel(None)
    product = dict(code="A", name="Contoh", price=5, pattern="Smooth", supply="Smooth",
                   adi=1., cv2=0., cluster=0, actual=[21]*12, units=[31]*12)
    panel.data = {"products": [product, dict(product, code="B", price=0)]}
    panel.period.setCurrentIndex(1)
    panel.stock.setValue(10)
    assert "42 unit" in panel.plan_note.text()
    panel.table.setCurrentCell(1, 0)
    assert panel.stock.value() == -1
    panel.stock.setValue(10)
    assert "harga belum tersedia" in panel.plan_note.text()
    panel.period.setCurrentIndex(0)
    assert panel.plan_box.isHidden()
    panel.deleteLater()
