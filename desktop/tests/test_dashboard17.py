"""Ringkasan arsip hanya memakai satu sumber dan tetap dapat dibuka dari versi 1.6."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import zlib

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.core import archive


def test_summary_and_legacy_cache(tmp_path,monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR", str(tmp_path/"storage"))
    p=tmp_path/"jual.csv"
    p.write_text("tanggal,kode,jumlah,harga,jenis,id transaksi\n"
                 "2024-02-01,A,100,100,jual,a\n"
                 "2024-03-15,A,15,100,jual,b\n"
                 "2024-03-15,A,15,100,jual,b\n"
                 "2024-03-20,A,2,100,retur,c\n"
                 "2024-03-20,B,4,200,jual,d\n")
    data,key=archive.process("ai",[p])
    p.unlink()
    full=archive.dashboard("ai",key,4)
    assert full["period"]["end"]=="2024-03-20"
    assert full["kpis"]=={"revenue":2100,"demand":17}
    assert full["trend"]["actual"]==[0,0,15,2]
    assert full["trend"]["labels"][-1]=="*"
    assert full["top_medicines"][0]["sold"]==13
    assert archive.dashboard("ai",key,12)["kpis"]["demand"]==117
    del data["overview"]
    with closing(sqlite3.connect(archive.archive_path())) as db,db:
        raw=zlib.compress(json.dumps(data,default=archive.encode).encode())
        db.execute("UPDATE history SET result=? WHERE id=?",(raw,key))
    assert archive.dashboard("ai",key,4)==full
    monkeypatch.setattr(archive,"analyze",lambda *a,**kw: (_ for _ in ()).throw(AssertionError()))
    assert archive.dashboard("ai",key,4)==full


def test_no_price_no_invented_revenue(tmp_path,monkeypatch):
    monkeypatch.setenv("APOTEK_STORAGE_DIR",str(tmp_path/"storage"))
    p=tmp_path/"jual.csv"
    p.write_text("tanggal,kode,jumlah\n2024-03-18,XX,13\n")
    _,k=archive.process("ai",[p])
    assert archive.dashboard("ai",k,4)["kpis"]=={"revenue":None,"demand":13}
    p.write_text("kode,stok\nXX,20\nYY,0\n")
    _,s=archive.process("ai",[p])
    stock=archive.dashboard("ai",s,4)
    assert stock["stock"]["positive"]==stock["stock"]["empty"]==1
    assert not stock["trend"] and not stock["prediction_summary"]["weeks"]
    assert archive.dashboard("ai",k,4)["kpis"]["demand"]==13
