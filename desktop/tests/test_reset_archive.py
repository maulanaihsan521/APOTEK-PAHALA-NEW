"""Tes pembersihan arsip unggahan lokal dari fitur Reset di Pengaturan."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import archive  # noqa: E402


def test_archive_clear_all_removes_history_and_harian_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR", str(tmp_path))
    csv_file = tmp_path / "jual.csv"
    csv_file.write_text("tanggal,kode,jumlah,harga\n2025-12-20,A,5,1000\n", encoding="utf-8")
    data, key = archive.process("ai", [csv_file])
    assert key is not None
    assert archive.history("ai")
    assert archive.history("ai")[0][0] == key

    # Buat cache harian palsu untuk diverifikasi ikut terhapus.
    harian_dir = archive.archive_path().parent / "harian"
    harian_dir.mkdir(parents=True, exist_ok=True)
    (harian_dir / "cache_lama.json").write_text("{}", encoding="utf-8")

    archive.clear_all()

    assert archive.history("ai") == []
    assert archive.history("dbf") == []
    assert not list(harian_dir.glob("*.json"))
    # Mengunggah ulang setelah clear tetap berjalan normal.
    _, key2 = archive.process("ai", [csv_file])
    assert key2 is not None
