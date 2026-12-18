from datetime import date, timedelta
import json
from pathlib import Path
import struct
import sys
from zipfile import ZipFile

from openpyxl import Workbook

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.core.auto_analysis import analyze


def transactions():
    fields = [("TR_CODE",5),("TR_DATE",8),("TR_STAT",2),("TR_QTTY",5),("TR_URUT",3)]
    rows = [("101","20240101","TR","10","1"),("101","20240101","RT","2","2"),
            ("101","20240101","TR","10","1"),("101","20240101","BL","55","3")]
    header = bytearray(32)
    header[0] = 3
    struct.pack_into("<IHH",header,4,len(rows),33+32*len(fields),1+sum(n for _,n in fields))
    for name,n in fields:
        field = bytearray(32)
        field[:len(name)] = name.encode()
        field[16] = n
        header.extend(field)
    header.append(13)
    for row in rows:
        header.extend(b" "+b"".join(v.encode().ljust(n) for v,(_,n) in zip(row,fields)))
    return header


def test_multiple_sources(tmp_path):
    p = tmp_path/"jual.csv"
    p.write_text("code;date;quantity\n"+"".join(
        f"A;{date(2024,1,7)+timedelta(weeks=i)};12,5\n" for i in range(21)))
    book = Workbook()
    book.active.append(["Nomor","Uraian"])
    sh = book.create_sheet("Penjualan")
    sh.append(["Laporan apotek"])
    sh.append(["Kode Obat","Nama Obat","Minggu","Jumlah Terjual"])
    for i in range(23):
        sh.append(["A","Obat A",date(2024,1,1)+timedelta(weeks=i),12.5])
    book.save(tmp_path/"mixed.xlsx")
    result = analyze([tmp_path,p])
    item, = result["items"]
    assert item["name"]=="Obat A" and item["net"]==23*12.5
    assert item["pred"]==[12.5]*4 and item["mae"]==0
    assert item["start"]==date(2024,1,1)+timedelta(weeks=23)
    assert result["counts"]["Kolom belum dikenali"]==1


def test_cash_and_index(tmp_path):
    p = tmp_path/"kasir.ntx"
    p.write_bytes(b"index")
    (tmp_path/"kasir.dbf").write_bytes(transactions())
    res = analyze([p])
    assert res["items"][0]["net"]==8 and "pred" not in res["items"][0]
    assert res["counts"]["Indeks NTX"]==1
    with ZipFile(tmp_path/"input.zip","w") as z:
        z.writestr("../../data.101",transactions())
        z.writestr("data.001",transactions())
    result = analyze([tmp_path/"input.zip"])
    assert result["counts"]["Salinan identik"]==1
    assert result["files"][0][2:]==(2,1,1)
    assert result["items"][0]["net"]==8


def test_no_inventory_sales(tmp_path):
    (tmp_path/"pembelian.tsv").write_text("tanggal\tkode\tjumlah\n2024-01-03\tP\t10")
    (tmp_path/"harga.json").write_text(json.dumps([{"kode":"P","stok":6,"nama":"Obat"}]))
    (tmp_path/"rusak.dbf").write_bytes(b"\x03\0"*150)
    item, = analyze([tmp_path])["items"]
    assert item["stock"]==6 and item["purchases"]=="10"
    assert item["net"] is None and "pred" not in item


def test_partial_and_mixed_units(tmp_path):
    p = tmp_path/"data.txt"
    p.write_text("tanggal|kode|jumlah|satuan\n"+"".join(
        f"{date(2024,1,1)+timedelta(weeks=i)}|A|8|tablet\n" for i in range(19)))
    item, = analyze([p])["items"]
    assert item["start"]==date(2024,1,1)+timedelta(weeks=19)
    with p.open("a") as f:
        f.write("2024-01-01|A|5|box\n")
    item, = analyze([p])["items"]
    assert "pred" not in item and item["reason"]=="Satuan berbeda"
