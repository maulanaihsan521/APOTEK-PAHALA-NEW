"""Jalankan uji integrasi dengan APOTEK_TEST_PACKAGE menunjuk ZIP asli."""
import csv
import os
from pathlib import Path
import sys
from zipfile import ZipFile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import monthly


@pytest.mark.parametrize("case", ["missing", "duplicate", "modified", "corrupt"])
def test_reject_invalid_zip_before_replacing_cache(tmp_path, monkeypatch, case):
    monkeypatch.setenv("APOTEK_MODEL_DIR", str(tmp_path))
    monthly.location().write_bytes(b"previous")
    path = tmp_path / "model.zip"
    first = next(iter(monthly.FILES))
    with ZipFile(path, "w") as z:
        if case in ("modified", "duplicate"):
            z.writestr(first, b"wrong")
        if case == "duplicate":
            with pytest.warns(UserWarning):
                z.writestr(first, b"second")
    if case == "corrupt":
        path.write_bytes(b"invalid")
    assert monthly.is_model(path) == (case in ("modified", "duplicate"))
    with pytest.raises(ValueError):
        monthly.install(path)
    assert monthly.location().read_bytes() == b"previous"


def test_filters_and_excel_export(tmp_path):
    a = dict(code="01", name="=SUM(9)", cluster=1, price=0, units=list(range(1, 13)),
             pattern="Smooth", supply="Lumpy", adi=1, cv2=2)
    b = dict(a, code="02", name="Produk", cluster=2, price=2.5, units=[2]*12)
    data = {"products": [b, a]}
    assert monthly.filtered(data, " PRODUK ", 2, 2) == [(b, 2)]
    assert monthly.filtered(data, "02", 1) == []
    assert monthly.filtered(data) == [(a, 78), (b, 24)]
    path = tmp_path / "hasil.csv"
    monthly.export_csv(path, monthly.filtered(data, month=12), 12)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        header, missing, priced = list(csv.reader(stream, delimiter=";"))
    assert missing[:6] == ["01", "'=SUM(9)", "2026-12", "12", "", ""]
    assert priced[4:6] == ["2.5", "5.0"]


@pytest.mark.skipif(not os.getenv("APOTEK_TEST_PACKAGE"), reason="Memerlukan ZIP final lokal")
def test_model_and_reload_without_original(tmp_path, monkeypatch):
    monkeypatch.setenv("APOTEK_MODEL_DIR", str(tmp_path))
    original = Path(os.environ["APOTEK_TEST_PACKAGE"])
    assert monthly.is_model(original)
    data = monthly.install(original)
    assert data == monthly.load()
    with ZipFile(monthly.location()) as z:
        assert set(z.namelist()) == set(monthly.FILES) | {monthly.CACHE}
    from io import BytesIO
    import pyarrow.parquet as pq

    reference = pq.read_table(BytesIO(monthly.checked_files(original)["proyeksi_2026_final"])).to_pandas()
    assert len(data["products"]) == reference["KODE_NORM"].nunique()
    groups = [monthly.filtered(data, cluster=i) for i in range(len(monthly.CLUSTERS))]
    assert all(groups) and sum(map(len, groups)) == len(data["products"])
    assert data["total"] == reference["PREDIKSI_UNIT"].sum()
    assert data["capital"] == pytest.approx(reference["ESTIMASI_MODAL_RP"].sum(), abs=0.005)
    totals = reference.groupby("BULAN_TGL")["PREDIKSI_UNIT"].sum().tolist()
    assert [sum(q for p, q in monthly.filtered(data, month=m)) for m in range(1, 13)] == totals
    assert monthly.install(monthly.location()) == data
    path = tmp_path / "semua.csv"
    monthly.export_csv(path, monthly.filtered(data))
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter=";"))
    assert len(rows) == len({(r["Kode"], r["Bulan"]) for r in rows}) == len(reference)
    assert sum(int(r["Prediksi unit"]) for r in rows) == data["total"]
