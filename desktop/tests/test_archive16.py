import sqlite3
from pathlib import Path
import sys
from datetime import date, timedelta
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.core.archive import process,restore,archive_path,history


def test_archive_and_replay(tmp_path,monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR",str(tmp_path/"profile"))
    p=tmp_path/"first.csv"
    p.write_text("tanggal,kode,jumlah\n"+"".join(
        f"{date(2024,1,7)+timedelta(weeks=n)},T,12\n" for n in range(18)))
    data,first=process("ai",[p])
    assert data["items"][0]["pred"] == [12]*4
    assert process("ai",[p])[1] == first
    assert len(history("ai"))==1
    p.unlink()
    restored=restore("ai",first)
    assert restored["items"] == data["items"]
    second=tmp_path/"extra.tsv"
    second.write_text("kode\ttanggal\tjumlah\nT\t2024-05-12\t6\n")
    other,key=process("ai",[second],previous=first)
    assert key!=first and other["items"][0]["net"]==222
    assert history("ai")[0][0]==key
    assert restore("ai",first)["items"][0]["net"]==216
    db=sqlite3.connect(archive_path())
    assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==2
    db.close()
    monkeypatch.setenv("APOTEK_STORAGE_DIR",str(tmp_path/"profile2"))
    assert history("ai")==[]


def test_cancel_or_invalid_keeps_previous(tmp_path,monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR",str(tmp_path))
    p=tmp_path/"stock.csv"
    p.write_text("kode,stok\nA,3\n")
    _,first=process("ai",[p])
    def cancel(message):
        if "Menyelesaikan" in message:
            raise InterruptedError()
    p.write_text("kode,stok\nA,12\n")
    with pytest.raises(InterruptedError):
        process("ai",[p],cancel)
    p.write_text("tanggal,catatan\n2026-01-01,n/a\n")
    assert process("ai",[p])[1] is None
    assert len(history("ai"))==1
    assert restore("ai",first)["items"][0]["stock"]==3
    with pytest.raises(ValueError):
        restore("dbf",first)
