"""Regresi: data baru langsung tampil di Dashboard dan riwayat tidak membajak sumber."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.components import auto_dialog, dbf_dialog  # noqa: E402
from app.components.auto_dialog import AutoDialog  # noqa: E402
from app.components.dbf_dialog import FolderDialog  # noqa: E402
from app.core import archive  # noqa: E402
from app.core.api import ApiClient, ApiError  # noqa: E402
from app.core.config import PREFS  # noqa: E402
from app.core.events import EVENTS  # noqa: E402
from app.pages.dashboard import DashboardPage  # noqa: E402

APP = QApplication.instance() or QApplication([])


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.headers = {"Content-Type": "application/json"}
        self.text = str(payload)

    def json(self):
        if isinstance(self._payload, Exception):
            raise ValueError("not json")
        return self._payload


class SyncRunner:
    """Menjalankan tugas async secara sinkron untuk pengujian deterministik."""

    def submit(self, task, ok=None, bad=None, done=None):
        try:
            result = task()
        except Exception as exc:  # noqa: BLE001
            if bad:
                bad(str(exc), 0)
            return
        if ok:
            ok(result)
        if done:
            done()


@pytest.fixture(autouse=True)
def clean_prefs():
    previous = PREFS.dashboard_source
    yield
    PREFS.dashboard_source = previous


def test_api_emits_signal_only_for_successful_operational_writes(monkeypatch):
    api = ApiClient(base_url="http://127.0.0.1:9/api")
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url))
        return FakeResponse({"ok": True})

    monkeypatch.setattr(api.session, "request", fake_request)
    seen = []
    EVENTS.operational_changed.connect(lambda: seen.append(1), Qt.ConnectionType.DirectConnection)
    try:
        api.get("/dashboard/overview")
        api.post_form("/auth/login", data={})
        api.post("/procurement/simulate", json={})
        assert seen == []

        api.post("/sales", json={"quantity": 2})
        api.put("/sales/1", json={"quantity": 3})
        api.delete("/sales/1")
        api.post_form("/imports/commit", data={"import_type": "sales"})
        api.post("/inventory/1/adjust", json={"physical_stock": 5})
        api.post("/medicines", json={"code": "A"})
        api.post("/predictions/run", json={"medicine_id": 1})
        api.post("/predictions/train-all")
        api.post("/procurement/1/receive")
        assert len(seen) == 9

        monkeypatch.setattr(api.session, "request", lambda *a, **kw: FakeResponse({"detail": "gagal"}, 422))
        with pytest.raises(ApiError):
            api.post("/sales", json={})
        assert len(seen) == 9
    finally:
        EVENTS.operational_changed.disconnect()


def test_auto_dialog_restore_is_silent_new_upload_updates_dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR", str(tmp_path))
    payload = {"items": [], "files": [], "counts": {}, "last": {}}
    monkeypatch.setattr(auto_dialog, "restore", lambda kind, key: payload)
    monkeypatch.setattr(auto_dialog, "process", lambda kind, paths, update=None, previous=None: (payload, 42))

    dialog = AutoDialog()
    dialog.runner = SyncRunner()
    seen = []
    dialog.entry_ready.connect(seen.append)
    try:
        # Membuka riwayat lama otomatis / lewat dropdown riwayat tidak mengubah Dashboard.
        dialog.load([], restore_key=3)
        assert seen == []
        assert dialog.entry == 3

        # Unggahan baru tetap mengirim sinyal agar Dashboard langsung menampilkan hasilnya.
        dialog.load(["Data Penjualan Perhari"])
        assert seen == [42]
    finally:
        dialog.close()
        dialog.deleteLater()


def test_folder_dialog_restore_is_silent_new_folder_updates_dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR", str(tmp_path))
    payload = {"counts": {"BL": 1, "ST": 1}, "items": [], "bad": 0, "errors": [], "totals": {}}
    monkeypatch.setattr(dbf_dialog, "restore", lambda kind, key: payload)
    monkeypatch.setattr(dbf_dialog, "process", lambda kind, paths: (payload, 11))

    dialog = FolderDialog()
    dialog.runner = SyncRunner()
    seen = []
    dialog.entry_ready.connect(seen.append)
    try:
        dialog.load(None, restore_key=1)
        assert seen == []
        dialog.load(str(tmp_path / "DATA APOTEK PAHALA"))
        assert seen == [11]
    finally:
        dialog.close()
        dialog.deleteLater()


def _overview(demand=100):
    return {
        "period": {"start": "2026-11-23", "end": "2026-12-20", "last_sale": "2026-12-20"},
        "kpis": {"revenue": 500000, "demand": demand, "priority_count": 1, "accuracy": None, "wape": None},
        "trend": {"weeks": ["2026-11-23"], "labels": ["23 Nov"], "actual": [demand], "predicted": [None]},
        "prediction_summary": {"weeks": [], "total": None, "medicine_count": 0, "active_count": 1, "insight": "Belum ada prakiraan"},
        "top_medicines": [],
        "stock": {"aman": 1, "perlu_perhatian": 0, "kritis": 0, "total": 1, "percent_aman": 100.0, "percent_perhatian": 0, "percent_kritis": 0},
        "activities": [],
    }


def test_dashboard_page_fallback_and_archive_activities(tmp_path, monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR", str(tmp_path))
    csv_path = tmp_path / "jual.csv"
    csv_path.write_text("tanggal,kode,jumlah,harga\n2026-12-15,A,5,100\n", encoding="utf-8")
    _, key = archive.process("ai", [csv_path])
    assert key is not None

    acts = [{"type": "sale", "description": "Penjualan A ditambahkan", "user": "Admin", "created_at": "2026-12-23T10:00:00"}]

    class FakeApi:
        def get(self, path, params=None, timeout=None):
            if path == "/activities":
                return {"items": acts}
            return _overview(77)

    page = DashboardPage(FakeApi(), SyncRunner(), {"role": "admin"})
    try:
        # Sumber arsip yang sudah tidak ada kembali ke data operasional.
        PREFS.dashboard_source = "ai:99999"
        page.load()
        assert PREFS.dashboard_source == "active"
        assert page._data["kpis"]["demand"] == 77
        assert not page.activity_card.isHidden()

        # Saat melihat arsip, kartu aktivitas tetap terisi dari data terbaru.
        PREFS.dashboard_source = f"ai:{key}"
        page.load()
        assert page._data.get("upload", {}).get("id") == key
        assert page._data["activities"] == acts
        assert not page.activity_card.isHidden()
    finally:
        page.close()
        page.deleteLater()


def test_restore_streams_large_backups(tmp_path):
    from app.core.api import _BackupUpload

    path = tmp_path / "profil.zip"
    raw = b"x" * (2 * 1024 * 1024 + 25)
    path.write_bytes(raw)
    with path.open("rb") as stream:
        body = _BackupUpload(stream, ".zip")
        chunks = list(body)
        assert max(map(len, chunks)) <= 1024 * 1024
        assert len(body) == sum(map(len, chunks))
        assert b"".join(chunks[1:-1]) == raw
        assert chunks[0].endswith(b"\r\n\r\n")
