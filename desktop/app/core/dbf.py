"""Baca dBase III/IV lokal tanpa mengubah berkas sumber atau database."""
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import struct

FOCUS = set("40100 2640 695 4576 7059 2970 1722 1885 1264 7079 2110 8908 22 8001 73 3343 1705 2044 1985 2195".split())
COLUMNS = {"BL":("BL_KODEBR","BL_NAMABRG","BL_TGLFAK","BL_JML","BL_SATUAN"),
           "ST":("ST_KODEBR","ST_NAMABRG","ST_PC","ST_PHISIC","ST_PRICE","ST_COST")}


def amount(v):
    num = Decimal(v.replace(",", "."))
    if not num.is_finite() or abs(num)>10**12:
        raise ValueError
    return num


def records(path, kind, remember=None):
    if path.stat().st_size > 32*1024*1024:
        raise ValueError("Berkas di atas 32 MB")
    raw = path.read_bytes()
    if len(raw)<33:
        raise ValueError("Header tidak lengkap")
    count, header, length = struct.unpack_from("<IHH", raw, 4)
    if length < 2 or header<33 or header+count*length > len(raw):
        raise ValueError("Isi DBF terpotong")
    offsets={}
    pos=1
    for i in range(32, header-31,32):
        if raw[i]==13:
            break
        name=raw[i:i+11].partition(b"\0")[0].decode("latin1").strip().upper()
        size=raw[i+16]
        offsets[name]=(pos,pos+size)
        pos+=size
    if pos>length or not set(COLUMNS[kind]).issubset(offsets):
        raise ValueError("Kolom DBF tidak cocok")
    fields=[offsets[k] for k in COLUMNS[kind]]
    if remember and count:
        remember(str(path),raw)
    for start in range(header,header+count*length,length):
        if raw[start]!=42:
            yield tuple(raw[start+a:start+b].decode("cp1252","replace").strip() for a,b in fields)


def scan(folder,remember=None):
    base=Path(folder)
    files=sorted(p for p in base.iterdir() if p.is_file() and not p.is_symlink()
                 and re.fullmatch(r"(?:BL(?:\d{4}|\d{6})|ST\d{6})\.DBF",p.name,re.I))
    if not files:
        raise ValueError("Pilih folder berisi BL*.DBF atau ST*.DBF dengan tanggal pada nama file.")
    totals={"BL":0,"ST":0}
    counts=totals.copy()
    errors=[]
    issues=[]
    bad=0
    items={}
    for path in files:
        kind=path.name[:2].upper()
        try:
            if kind=="ST":
                stamp=path.stem[2:]
                when=date(2000+int(stamp[4:]),int(stamp[2:4]),int(stamp[:2]))
            for n,(code,name,*values) in enumerate(records(path,kind,remember),1):
                try:
                    if not code:
                        raise ValueError("Kode barang kosong")
                    if kind=="BL":
                        day,qty,unit=values
                        when=date.fromisoformat(day)
                        if abs(when.year - (2000+int(path.stem[-2:])))>1:
                            raise ValueError("Tahun faktur tidak sesuai nama file")
                        qty=amount(qty)
                    else:
                        system,physical,price,cost=map(amount,values)
                except (ValueError,InvalidOperation,OverflowError) as exc:
                    reason=str(exc) if isinstance(exc,ValueError) and str(exc).startswith(("Kode","Tahun")) else "Tanggal atau angka tidak valid"
                    issues.append((path.name,n,code,reason))
                    bad+=1
                    continue
                totals[kind]+=1
                if code not in items:
                    items[code]=dict(code=code,name=name,named=date.min,opname=None,
                        purchases=defaultdict(int),last=None,first=None,system=None,physical=None,
                        price=None,cost=None,diff=None)
                rec=items[code]
                if name and when>=rec["named"]:
                    rec.update(name=name,named=when)
                if kind=="BL":
                    rec["purchases"][unit.lower() or "?"]+=qty
                    rec["last"]=max(rec["last"] or when,when)
                    rec["first"]=min(rec["first"] or when,when)
                else:
                    if rec["opname"] is None or when>rec["opname"]:
                        rec.update(opname=when,system=0,physical=0)
                    if when==rec["opname"]:
                        rec["system"]+=system
                        rec["physical"]+=physical
                        rec["price"]=price
                        rec["cost"]=cost
                        rec["diff"]=rec["physical"]-rec["system"]
            counts[kind]+=1
        except (ValueError,OSError,struct.error) as exc:
            errors.append(f"{path.name} · {exc}")
    if not items:
        raise ValueError("Tidak ada baris yang dapat dibaca. Periksa format DBF dan isi tabel.")
    for rec in items.values():
        rec["purchase_text"]=" + ".join(f"{fmt(v)} {unit}" for unit,v in sorted(rec["purchases"].items())) or "—"
    return dict(items=sorted(items.values(),key=lambda r:(r["code"] not in FOCUS,r["name"].casefold())),
                counts=counts,totals=totals,errors=errors,bad=bad,issues=issues)


def fmt(value):
    if value is None:
        return "—"
    return format(value,",.2f").rstrip("0").rstrip(".").translate(str.maketrans(",.",".,"))
