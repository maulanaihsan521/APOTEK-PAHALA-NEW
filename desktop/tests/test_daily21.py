"""Kontrak sumber tunggal dan pemisahan paket bulanan dari unggahan KZ."""

import csv
import json
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import archive, daily, monthly
from app.core.config import PREFS
from test_auto_analysis import transactions


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR", str(tmp_path / "data"))
    folder = tmp_path / daily.SOURCE
    (folder / daily.SOURCE).mkdir(parents=True)
    (folder / daily.SOURCE / "KZ010124.001").write_bytes(transactions())
    previous = PREFS.dashboard_source
    try:
        yield folder
    finally:
        PREFS.dashboard_source = previous


def save(root):
    report, key = archive.process("ai", [root])
    assert report["items"][0]["net"] == 8
    PREFS.dashboard_source = f"ai:{key}"
    e = daily.selected()
    assert e.key == key
    return e


def data(e):
    return {
        "source": daily.SOURCE,
        "year": 2026,
        "rows": 2,
        "fingerprint": e.fingerprint,
        "samples": 12,
        "metrics": {"wmape": 32, "mae": 1.2, "rmse": 3.4},
        "total": 24,
        "products": [
            {
                "code": "101",
                "name": "=contoh",
                "units": [2] * 12,
                "actual": [1.25] * 12,
                "cluster": 1,
                "pattern": "Smooth",
                "adi": 1.25,
                "cv2": 0.32,
            }
        ],
    }


@pytest.mark.parametrize("name", ["BL020124.001", "ST2025.dbf", "cuaca.csv", "cadangan.zip", "obat.xls"])
def test_reject_other_files(root, name):
    (root / name).write_bytes(b"not included")
    with pytest.raises(ValueError, match="bukan berkas KZ"):
        archive.process("ai", [root])
    assert not archive.history("ai")


def test_reject_mixed_selection_and_append(root):
    e = save(root)
    outside = root.parent / "external.csv"
    outside.write_text("kode,stok\nX,5\n")
    for combination, previous in [([root, outside], None), ([outside], e.key), ([root], e.key)]:
        with pytest.raises(ValueError):
            archive.process("ai", combination, previous=previous)
    assert archive.history("ai")[0][0] == e.key and len(archive.history("ai")) == 1


def test_reject_renamed_zip(root):
    with ZipFile(root / "KZ020124.001", "w") as f:
        f.writestr("KZ010124.001", transactions())
    with pytest.raises(ValueError, match="ZIP"):
        archive.process("ai", [root])


def test_cache_bound_to_source(root):
    e = save(root)
    rec = daily.store(data(e), e)
    assert daily.load(e) == rec
    assert daily.selected("active") is None and daily.selected("ai:9999") is None
    with pytest.raises(ValueError):
        daily.store(dict(rec, total=999), e)
    assert daily.load(e) == rec
    e.path.write_text(json.dumps(dict(rec, fingerprint="00")))
    with pytest.raises(ValueError):
        daily.load(e)


def test_export_excludes_other_data(root):
    e = save(root)
    output = root.parent / "test.csv"
    daily.export_csv(output, monthly.filtered(data(e)))
    with output.open(encoding="utf-8-sig") as f:
        rows = list(csv.reader(f, delimiter=";"))
    assert len(rows) == 13 and rows[1][1] == "'=contoh"
    assert rows[1][-1] == daily.SOURCE and all(k not in str(rows[0]) for k in ["Stok", "Harga", "Modal"])


@pytest.mark.parametrize("mode", ["valid", "missing", "broken"])
def test_no_external_fallback(root, mode, monkeypatch):
    from app.components.monthly_panel import MonthlyPanel
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    e = save(root)
    if mode != "missing":
        daily.store(data(e), e)
    if mode == "broken":
        e.path.write_text("invalid")
    monkeypatch.setattr(monthly, "load", lambda: pytest.fail("Pembacaan paket lama"))
    monkeypatch.setattr(monthly, "install", lambda p: pytest.fail("Impor paket lama"))
    panel = MonthlyPanel(None)
    panel.on_show()
    panel.import_file("model.zip")
    assert panel.choose.isHidden() and panel.recalc.isEnabled()
    if mode == "valid":
        assert panel.table.horizontalHeaderItem(5).text() == "Aktual 2025"
        assert panel.table.rowCount() == 1 and panel.data["source"] == daily.SOURCE
        panel.period.setCurrentIndex(1)
        assert panel.plan_box.isHidden() and panel.table.item(0, 4).text() == "2"
    else:
        assert panel.data is None and panel.results.isHidden()
    PREFS.dashboard_source = "active"
    panel.on_show()
    assert panel.entry is None and panel.data is None and panel.results.isHidden()
    panel.deleteLater()


def test_default_daily(root):
    entry = save(root)
    PREFS.dashboard_source = ""
    assert daily.selected() == entry


def test_default_launch_runs_once_and_uses_only_selected_archive(root, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from app.components.monthly_panel import MonthlyPanel

    _app = QApplication.instance() or QApplication([])
    e = save(root)
    jobs = []

    class Runner:
        def submit(self, work, done, error, finish):
            jobs.append(work())
            done(jobs[-1])
            finish()

    monkeypatch.setattr(daily, "recalculate", lambda entry: daily.store(data(entry), entry))
    monkeypatch.setattr(monthly, "load", lambda: pytest.fail("Pembacaan paket lama"))
    panel = MonthlyPanel(Runner())
    panel.on_show()
    panel.on_show()
    assert len(jobs) == 1 and jobs[0]["fingerprint"] == e.fingerprint and not panel.busy
    panel.deleteLater()
