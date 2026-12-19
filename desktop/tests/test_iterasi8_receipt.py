"""Pengujian penerimaan barang pengadaan pada aplikasi desktop (Iterasi 8)."""
from __future__ import annotations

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

from PySide6.QtWidgets import QApplication, QDialog

from app.core.api import ApiError
from app.core.utils import change_type_label
from app.pages.common import status_badge
from app.pages.procurement import (
    ProcurementPage,
    ProcurementReceiveDialog,
    procurement_status_label,
    procurement_status_tone,
    receipt_summary,
    receipt_summary_tone,
)

app = QApplication.instance() or QApplication([])


def make_detail(status: str = "approved", received: int = 0, **overrides) -> dict:
    """Rekomendasi dua item: final 10 dan 7 unit."""
    first_final, second_final = 10, 7
    first_received = min(received, first_final)
    second_received = min(max(received - first_final, 0), second_final)
    items = [
        {
            "id": 101, "medicine_id": 1, "name": "Paracetamol 500 mg", "code": "OBT-001",
            "unit": "Strip", "category": "Analgesik", "current_stock": 20, "predicted_demand": 30.0,
            "safety_stock": 10, "min_stock": 12, "recommended_qty": 10, "final_qty": first_final,
            "received_qty": first_received, "remaining_qty": first_final - first_received,
            "receipt_complete": first_received >= first_final, "unit_price": 5000, "subtotal": 50000,
            "urgency": "tinggi", "reason": "Stok menipis", "adjustment_reason": None,
        },
        {
            "id": 102, "medicine_id": 2, "name": "Amoxicillin 500 mg", "code": "OBT-002",
            "unit": "Strip", "category": "Antibiotik", "current_stock": 15, "predicted_demand": 24.0,
            "safety_stock": 8, "min_stock": 10, "recommended_qty": 7, "final_qty": second_final,
            "received_qty": second_received, "remaining_qty": second_final - second_received,
            "receipt_complete": second_received >= second_final, "unit_price": 8000, "subtotal": 56000,
            "urgency": "sedang", "reason": "Stok menipis", "adjustment_reason": None,
        },
    ]
    total_units = first_final + second_final
    total_received = first_received + second_received
    remaining = total_units - total_received
    completed_items = sum(1 for item in items if item["final_qty"] > 0 and item["remaining_qty"] == 0)
    data = {
        "id": 7, "code": "PRC-20261220-001", "period_weeks": 4, "status": status,
        "status_label": procurement_status_label(status), "total_estimated_cost": 106000,
        "created_at": "2026-12-20T08:00:00", "updated_at": "2026-12-20T09:00:00",
        "notes": "Uji penerimaan", "assumptions": {
            "lead_time_days": 7, "safety_stock_days": 14, "rounding_unit": 1,
            "forecast_start": "2026-12-21", "forecast_end": "2027-01-17",
        },
        "forecast_start": "2026-12-21", "forecast_end": "2027-01-17",
        "received_at": "2026-12-20T09:00:00" if total_received else None,
        "received_by": 1 if total_received else None,
        "received_by_name": "Admin Pengujian" if total_received else None,
        "total_units": total_units, "total_received_qty": total_received,
        "total_remaining_qty": remaining, "completed_items": completed_items,
        "receipt_status": "complete" if remaining == 0 else ("partial" if total_received else "none"),
        "can_receive": status in {"approved", "partially_received"} and remaining > 0,
        "receipt_count": 1 if total_received else 0,
        "receipts": [{
            "id": 1, "code": "PRC-20261220-001-R01", "received_at": "2026-12-20T09:00:00",
            "received_by": 1, "received_by_name": "Admin Pengujian", "note": "Surat jalan SJ-001",
            "total_quantity": total_received, "items": [],
        }] if total_received else [],
        "items": items, "total_items": 2,
    }
    data.update(overrides)
    return data


def partial_after_first() -> dict:
    """2 dari 17 unit sudah diterima pada item pertama."""
    return make_detail("partially_received", received=2)


class FakeApi:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail: str | None = None
        self.fail_status = 400
        self.response: dict | None = None

    def post(self, path: str, json: dict | None = None, timeout: float = 0) -> dict:
        self.calls.append((path, dict(json or {})))
        if self.fail:
            raise ApiError(self.fail, self.fail_status)
        return self.response or partial_after_first()

    def get(self, path: str, params: dict | None = None, timeout: float = 0) -> dict:
        self.calls.append((path, dict(params or {})))
        return {"items": []}


def wait_until(predicate, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


class ReceiptHelpersTest(unittest.TestCase):
    def test_status_labels_and_tones(self):
        self.assertEqual(procurement_status_label("approved"), "Disetujui")
        self.assertEqual(procurement_status_label("partially_received"), "Diterima sebagian")
        self.assertEqual(procurement_status_label("received"), "Diterima lengkap")
        self.assertEqual(procurement_status_label("draft"), "Draf")
        self.assertEqual(procurement_status_label("cancelled"), "Dibatalkan")
        self.assertEqual(procurement_status_label(None), "Draf")
        self.assertEqual(procurement_status_tone("approved"), "info")
        self.assertEqual(procurement_status_tone("partially_received"), "primary")
        self.assertEqual(procurement_status_tone("received"), "success")
        self.assertEqual(procurement_status_tone("draft"), "warning")
        self.assertEqual(procurement_status_tone("cancelled"), "neutral")
        self.assertEqual(change_type_label("penerimaan_pengadaan"), "Penerimaan pengadaan")
        badge = status_badge("partially_received")
        self.assertEqual(badge.text(), "Diterima sebagian")
        self.assertEqual(badge._tone, "primary")
        badge = status_badge("received")
        self.assertEqual((badge.text(), badge._tone), ("Diterima lengkap", "success"))

    def test_receipt_summary_for_each_phase(self):
        self.assertEqual(receipt_summary(make_detail("draft")), "")
        self.assertEqual(receipt_summary(make_detail("cancelled")), "")
        approved = receipt_summary(make_detail("approved"))
        self.assertIn("Belum ada barang diterima", approved)
        self.assertIn("17 unit", approved)
        self.assertEqual(receipt_summary_tone(make_detail("approved")), "info")
        partial = receipt_summary(partial_after_first())
        self.assertIn("Penerimaan sebagian: 2 dari 17 unit", partial)
        self.assertIn("Sisa 15 unit", partial)
        self.assertEqual(receipt_summary_tone(partial_after_first()), "info")
        done = make_detail("received", received=17)
        complete = receipt_summary(done)
        self.assertIn("Diterima lengkap 17 dari 17 unit", complete)
        self.assertIn("2 dari 2 item pembelian selesai", complete)
        self.assertIn("Stok obat sudah diperbarui", complete)
        self.assertEqual(receipt_summary_tone(done), "success")
        # Item dengan jumlah final 0 tidak dihitung pada penyebut item pembelian selesai.
        with_zero = make_detail("received", received=17)
        with_zero["items"].append({
            "id": 103, "medicine_id": 3, "name": "Obat Tanpa Pembelian", "code": "OBT-003",
            "unit": "Strip", "final_qty": 0, "received_qty": 0, "remaining_qty": 0,
        })
        with_zero["total_items"] = 3
        self.assertIn("2 dari 2 item pembelian selesai", receipt_summary(with_zero))
        partial_zero = partial_after_first()
        partial_zero["items"].append({
            "id": 103, "medicine_id": 3, "name": "Obat Tanpa Pembelian", "code": "OBT-003",
            "unit": "Strip", "final_qty": 0, "received_qty": 0, "remaining_qty": 0,
        })
        partial_zero["total_items"] = 3
        self.assertIn("0 dari 2 item pembelian selesai", receipt_summary(partial_zero))


class ReceiptDialogTest(unittest.TestCase):
    def _dialog(self, data: dict, api: FakeApi | None = None):
        api = api or FakeApi()
        saved: list[dict] = []
        dialog = ProcurementReceiveDialog(api, data, on_saved=saved.append)
        self.addCleanup(dialog.deleteLater)
        return dialog, api, saved

    def test_prefill_partial_payload_and_save(self):
        data = partial_after_first()
        api = FakeApi()
        saved: list[dict] = []
        dialog = ProcurementReceiveDialog(api, data, on_saved=saved.append)
        self.addCleanup(dialog.deleteLater)

        self.assertEqual(dialog.table.columnCount(), 5)
        headers = [
            dialog.table.horizontalHeaderItem(column).text() for column in range(5)
        ]
        self.assertEqual(headers, ["Nama Obat", "Final", "Diterima", "Sisa", "Terima Sekarang"])
        self.assertEqual([dialog.table.item(row, 1).text() for row in range(2)], ["10", "7"])
        self.assertEqual([dialog.table.item(row, 2).text() for row in range(2)], ["2", "0"])
        self.assertEqual([dialog.table.item(row, 3).text() for row in range(2)], ["8", "7"])
        first_spin, second_spin = dialog._spins[101], dialog._spins[102]
        self.assertEqual((first_spin.value(), first_spin.maximum()), (8, 8))
        self.assertEqual((second_spin.value(), second_spin.maximum()), (7, 7))
        self.assertTrue(first_spin.isEnabled() and second_spin.isEnabled())
        # Semua sisa terisi -> banner lengkap, tombol simpan aktif.
        self.assertIn("Semua sisa penerimaan akan dicatat: 15 unit", dialog.summary_banner.text.text())
        self.assertEqual(dialog.summary_banner._tone, "success")
        self.assertIn("Diterima lengkap", dialog.summary_banner.text.text())
        self.assertTrue(dialog.save_button.isEnabled())

        # Kosongkan semua -> tombol simpan nonaktif, tidak ada panggilan API.
        dialog.clear_button.click()
        self.assertEqual((first_spin.value(), second_spin.value()), (0, 0))
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertIn("Belum ada jumlah yang diisi", dialog.summary_banner.text.text())
        self.assertEqual(dialog.summary_banner._tone, "warning")
        dialog._submit()
        self.assertFalse(dialog.error.isHidden())
        self.assertIn("Isi minimal 1 unit", dialog.error.text())
        self.assertEqual(api.calls, [])

        # Isi sebagian (item pertama 3 unit, item kedua 0) -> status diterima sebagian.
        first_spin.setValue(3)
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertIn("Diterima sekarang: 3 unit dari 1 item", dialog.summary_banner.text.text())
        self.assertIn("Sisa setelah disimpan: 12 unit", dialog.summary_banner.text.text())
        self.assertEqual(dialog.summary_banner._tone, "info")
        dialog.note_input.setText("  Surat jalan SJ-009  ")

        api.response = {**data, "total_received_qty": 5, "total_remaining_qty": 12, "status": "partially_received"}
        dialog._submit()
        self.assertTrue(wait_until(lambda: bool(saved)))
        self.assertEqual(api.calls, [(
            "/procurement/7/receive",
            {"items": [{"item_id": 101, "quantity": 3}], "note": "Surat jalan SJ-009"},
        )])
        self.assertEqual(saved, [api.response])
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertFalse(dialog._saving)

    def test_complete_items_disable_spin_and_fill_ignores_them(self):
        data = make_detail("partially_received", received=10)
        dialog, _api, _saved = self._dialog(data)
        first_spin, second_spin = dialog._spins[101], dialog._spins[102]
        self.assertEqual((first_spin.maximum(), first_spin.value()), (0, 0))
        self.assertFalse(first_spin.isEnabled())
        self.assertIn("sudah diterima lengkap", first_spin.toolTip())
        self.assertEqual((second_spin.maximum(), second_spin.value()), (7, 7))
        self.assertTrue(second_spin.isEnabled())
        # Item pertama yang sudah lengkap tidak boleh ikut terkirim.
        dialog.clear_button.click()
        dialog.fill_button.click()
        self.assertEqual((first_spin.value(), second_spin.value()), (0, 7))

    def test_all_items_complete_keeps_save_disabled(self):
        data = make_detail("received", received=17)
        dialog, api, saved = self._dialog(data)
        self.assertTrue(all(not spin.isEnabled() for spin in dialog._spins.values()))
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertFalse(dialog.fill_button.isEnabled())
        self.assertFalse(dialog.clear_button.isEnabled())
        dialog._submit()
        self.assertEqual(api.calls, [])
        self.assertEqual(saved, [])
        self.assertIn("Isi minimal 1 unit", dialog.error.text())

    def test_server_error_is_shown_and_dialog_can_retry(self):
        data = partial_after_first()
        api = FakeApi()
        saved: list[dict] = []
        dialog = ProcurementReceiveDialog(api, data, on_saved=saved.append)
        self.addCleanup(dialog.deleteLater)
        api.fail = "Jumlah diterima untuk Paracetamol melebihi sisa (9 > 8)."
        dialog._submit()
        self.assertTrue(wait_until(lambda: not dialog.error.isHidden()))
        self.assertIn("melebihi sisa", dialog.error.text())
        self.assertIn("muat ulang rekomendasi", dialog.error.text())
        self.assertFalse(dialog._saving)
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertTrue(dialog.cancel_button.isEnabled())
        self.assertEqual(saved, [])

        api.fail = None
        api.response = make_detail("received", received=17)
        dialog._submit()
        self.assertTrue(wait_until(lambda: bool(saved)))
        self.assertTrue(dialog.error.isHidden())
        self.assertEqual(len(api.calls), 2)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)


class ReceiptPageTest(unittest.TestCase):
    def test_button_visibility_by_role(self):
        admin = ProcurementPage(None, None, {"role": "admin"})
        self.addCleanup(admin.deleteLater)
        petugas = ProcurementPage(None, None, {"role": "petugas"})
        self.addCleanup(petugas.deleteLater)
        self.assertFalse(admin.receive_button.isHidden())
        self.assertFalse(admin.approve_button.isHidden())
        self.assertFalse(admin.cancel_button.isHidden())
        self.assertTrue(petugas.receive_button.isHidden())
        self.assertTrue(petugas.cancel_button.isHidden())
        self.assertEqual(admin.receive_button.text(), "Terima Barang")

    def _page(self, role: str = "admin") -> ProcurementPage:
        page = ProcurementPage(None, None, {"role": role})
        self.addCleanup(page.deleteLater)
        return page

    def test_show_detail_updates_button_banner_and_columns(self):
        page = self._page("admin")
        headers = [page.table.horizontalHeaderItem(col).text() for col in range(page.table.columnCount())]
        self.assertEqual(
            headers,
            ["Nama Obat", "Stok", "Prediksi", "Aman", "Usulan", "Final",
             "Diterima", "Sisa", "Subtotal", "Urgensi", "Aksi"],
        )

        page._show_detail(make_detail("draft"))
        self.assertEqual(page.status_badge.text(), "Draf")
        self.assertEqual(page.status_badge._tone, "warning")
        self.assertFalse(page.receive_button.isEnabled())
        self.assertTrue(page.approve_button.isEnabled())
        self.assertTrue(page.cancel_button.isEnabled())
        self.assertTrue(page.receipt_banner.isHidden())

        page._show_detail(make_detail("approved"))
        self.assertEqual(page.status_badge.text(), "Disetujui")
        self.assertEqual(page.status_badge._tone, "info")
        self.assertTrue(page.receive_button.isEnabled())
        self.assertFalse(page.approve_button.isEnabled())
        self.assertFalse(page.cancel_button.isEnabled())
        self.assertFalse(page.receipt_banner.isHidden())
        self.assertIn("Belum ada barang diterima", page.receipt_banner.text.text())
        self.assertEqual(page.receipt_banner._tone, "info")
        self.assertEqual(page.table.item(0, 6).text(), "0")
        self.assertEqual(page.table.item(0, 7).text(), "10")
        self.assertEqual(page.table.item(1, 7).text(), "7")

        page._show_detail(partial_after_first())
        self.assertEqual(page.status_badge.text(), "Diterima sebagian")
        self.assertEqual(page.status_badge._tone, "primary")
        self.assertTrue(page.receive_button.isEnabled())
        self.assertFalse(page.approve_button.isEnabled())
        self.assertFalse(page.cancel_button.isEnabled())
        self.assertIn("Penerimaan sebagian: 2 dari 17 unit", page.receipt_banner.text.text())
        self.assertIn("Penerimaan: 2 dari 17 unit dalam 1 transaksi.", page.detail_footer.text())
        self.assertEqual(page.table.item(0, 6).text(), "2")
        self.assertEqual(page.table.item(0, 7).text(), "8")
        self.assertEqual(page.table.item(1, 6).text(), "0")
        self.assertEqual(page.table.item(1, 7).text(), "7")

        page._show_detail(make_detail("received", received=17))
        self.assertEqual(page.status_badge.text(), "Diterima lengkap")
        self.assertEqual(page.status_badge._tone, "success")
        self.assertFalse(page.receive_button.isEnabled())
        self.assertFalse(page.cancel_button.isEnabled())
        self.assertEqual(page.receipt_banner._tone, "success")
        self.assertIn("Diterima lengkap 17 dari 17 unit", page.receipt_banner.text.text())
        self.assertEqual(page.table.item(0, 6).text(), "10")
        self.assertEqual(page.table.item(0, 7).text(), "0")
        self.assertEqual(page.table.item(1, 6).text(), "7")
        self.assertEqual(page.table.item(1, 7).text(), "0")

        page._show_detail(make_detail("cancelled"))
        self.assertEqual(page.status_badge.text(), "Dibatalkan")
        self.assertEqual(page.status_badge._tone, "neutral")
        self.assertFalse(page.receive_button.isEnabled())
        self.assertFalse(page.cancel_button.isEnabled())
        self.assertTrue(page.receipt_banner.isHidden())

    def test_petugas_never_enables_receive_even_when_can_receive(self):
        page = self._page("petugas")
        page._show_detail(make_detail("approved"))
        self.assertFalse(page.receive_button.isEnabled())
        self.assertTrue(page.receive_button.isHidden())

    def test_receive_opens_dialog_with_current_recommendation(self):
        page = self._page("admin")
        current = make_detail("approved")
        page._current = current
        toasts: list[tuple] = []
        page.toast = lambda message, tone="success": toasts.append((message, tone))
        opened: list[tuple] = []

        class StubDialog:
            def __init__(self, api, data, parent, on_saved=None):
                opened.append((api, data, parent, on_saved))

            def exec(self):
                return QDialog.DialogCode.Accepted

        with patch("app.pages.procurement.ProcurementReceiveDialog", StubDialog):
            page._receive()
        self.assertEqual(len(opened), 1)
        api, data, parent, callback = opened[0]
        self.assertIs(api, page.api)
        self.assertEqual(data["id"], 7)
        self.assertIs(parent, page)
        self.assertEqual(callback, page._received)
        self.assertEqual(toasts, [("Penerimaan barang dicatat.", "success")])

        # Rekomendasi yang sudah lengkap/draf tidak membuka dialog.
        opened.clear()
        page._current = make_detail("received", received=17)
        with patch("app.pages.procurement.ProcurementReceiveDialog", StubDialog):
            page._receive()
        page._current = make_detail("draft")
        with patch("app.pages.procurement.ProcurementReceiveDialog", StubDialog):
            page._receive()
        self.assertEqual(opened, [])
        # Petugas tidak dapat membuka dialog meski data mendukung.
        petugas = self._page("petugas")
        petugas._current = make_detail("approved")
        with patch("app.pages.procurement.ProcurementReceiveDialog", StubDialog):
            petugas._receive()
        self.assertEqual(opened, [])

    def test_received_result_refreshes_detail_and_history(self):
        page = self._page("admin")
        page._current = make_detail("approved")
        refreshed: list[bool] = []
        page._refresh_history = lambda: refreshed.append(True)
        result = partial_after_first()
        page._received(result)
        self.assertIs(page._current, result)
        self.assertEqual(page._selected_id, 7)
        self.assertTrue(refreshed)
        self.assertEqual(page.status_badge.text(), "Diterima sebagian")
        self.assertTrue(page.receive_button.isEnabled())
        self.assertIn("Penerimaan sebagian", page.receipt_banner.text.text())
        # Hasil kosong diabaikan.
        page._received({})
        self.assertIs(page._current, result)

    def test_history_uses_receipt_status_badges(self):
        page = self._page("petugas")
        page._history = [
            {**make_detail("draft"), "total_items": 2},
            {**make_detail("approved"), "total_items": 2},
            {**partial_after_first(), "total_items": 2},
            {**make_detail("received", received=17), "total_items": 2},
            {**make_detail("cancelled"), "total_items": 2},
        ]
        page._render_history()
        self.assertEqual(page.history_table.rowCount(), 5)
        labels = []
        for row in range(5):
            holder = page.history_table.cellWidget(row, 3)
            badge = holder.findChild(type(page.status_badge))
            labels.append((badge.text(), badge._tone))
        self.assertEqual(labels, [
            ("Draf", "warning"),
            ("Disetujui", "info"),
            ("Diterima sebagian", "primary"),
            ("Diterima lengkap", "success"),
            ("Dibatalkan", "neutral"),
        ])


if __name__ == "__main__":
    unittest.main()
