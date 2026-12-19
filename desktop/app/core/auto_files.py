"""Pembaca lokal. ZIP dibuka per anggota, tanpa mengekstrak berkas ke disk."""
import csv
import hashlib
import io
import json
import re
import struct
from pathlib import Path
from zipfile import BadZipFile, ZipFile, is_zipfile

MAX_FILE = 64 * 1024**2
MAX_TOTAL = 2048 * 1024**2
EXT = {".dbf", ".ntx", ".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".txt",
       ".json", ".jsonl", ".zip", ".accdb", ".mdb", ".dat", ".dbase"}


def candidate(p):
    return not p.name.startswith("~$") and (p.suffix.lower() in EXT or re.fullmatch(r"\.\d{3}", p.suffix))


def sources(paths, report, update, archived=()):
    """Baca setiap sumber satu kali, termasuk jika dipilih bersama foldernya."""
    files = {}
    for path in map(Path, paths):
        if path.is_dir():
            for p in path.rglob("*"):
                if candidate(p) and p.is_file() and not p.is_symlink():
                    files[p.resolve()] = None
        else:
            files[path.resolve()] = None
            if path.suffix.lower() == ".ntx":
                peers = list(path.parent.glob("*.dbf"))
                paired = [p for p in peers if p.stem.casefold() == path.stem.casefold()]
                for p in paired or peers:
                    files[p.resolve()] = None
    seen = set()
    total = 0
    count = 0

    def read(label, size, stream):
        nonlocal total, count
        count += 1
        if count % 75 == 1:
            update(f"Memeriksa berkas ke-{count:,}  ·  {Path(label).name[:60]}")
        if count > 30000 or total + size > MAX_TOTAL:
            raise OverflowError("Batas pemrosesan tercapai. Pilih maksimal 30.000 berkas atau 2 GB data.")
        if label.lower().endswith(".ntx"):
            report(label, "Indeks NTX")
            return
        if size > MAX_FILE:
            report(label, "Melebihi 64 MB")
            return
        total += size
        try:
            with stream() as f:
                raw = f.read(size+1)
            if len(raw) != size:
                raise ValueError()
        except Exception:
            report(label, "Gagal dibaca")
            return
        key = hashlib.blake2b(raw, digest_size=16).digest()
        if key in seen:
            report(label, "Salinan identik")
            return
        seen.add(key)
        yield label, raw

    for label, raw in archived:
        yield from read(label,len(raw),lambda:io.BytesIO(raw))
    for p in files:
        try:
            if is_zipfile(p):
                with ZipFile(p) as z:
                    if "xl/workbook.xml" not in z.namelist():
                        for member in z.infolist():
                            if not member.is_dir() and candidate(Path(member.filename)):
                                yield from read(f"{p.name}/{member.filename}", member.file_size, lambda:z.open(member))
                        continue
            yield from read(str(p), p.stat().st_size, lambda:p.open("rb"))
        except InterruptedError:
            raise
        except (OSError, ValueError, RuntimeError, BadZipFile):
            report(str(p), "Berkas atau arsip rusak")


def dbf_table(raw):
    count, start, width = struct.unpack_from("<IHH", raw, 4)
    if not (33 <= start <= len(raw) and width > 1 and start + count*width <= len(raw)):
        raise ValueError("Ukuran tabel DBF tidak valid")
    fields = {}
    pos = 1
    for i in range(32, start, 32):
        if raw[i] == 13:
            break
        if i+32 > start:
            raise ValueError("Kolom DBF rusak")
        name = raw[i:i+11].split(b"\0")[0].decode("ascii").strip().upper()
        size = raw[i+16]
        fields[name] = slice(pos, pos+size)
        pos += size
    if pos > width or not fields:
        raise ValueError("Struktur DBF tidak valid")

    def records():
        for offset in range(start, start+count*width, width):
            if raw[offset] != 42:
                yield raw[offset:offset+width]
    return fields, records()


def text_rows(raw, path):
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
    if "\0" in text:
        raise ValueError("Format biner belum didukung")
    if text.lstrip().startswith(("[", "{")):
        if path.suffix.lower() == ".jsonl":
            data = [json.loads(s) for s in text.splitlines() if s.strip()]
        else:
            data = json.loads(text)
        if isinstance(data,dict):
            data = data.get("data", [data])
        if not isinstance(data,list) or not data or not all(isinstance(r,dict) for r in data):
            raise ValueError("JSON harus berisi daftar transaksi")
        keys = list(data[0])
        yield keys
        for row in data:
            yield [row.get(k) for k in keys]
        return
    sample = text[:8192].splitlines()[:25]
    sep = max(";\t|,", key=lambda s: sum(s in line for line in sample))
    yield from csv.reader(io.StringIO(text), delimiter=sep)


def sheets(raw, path):
    if raw.startswith(b"PK"):
        from openpyxl import load_workbook
        with ZipFile(io.BytesIO(raw)) as z:
            if sum(i.file_size for i in z.infolist()) > 256*1024**2:
                raise ValueError("Isi Excel terlalu besar")
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        try:
            for sheet in book:
                yield sheet.title, sheet.iter_rows(values_only=True)
        finally:
            book.close()
    elif raw.startswith(b"\xd0\xcf\x11\xe0"):
        import xlrd
        book = xlrd.open_workbook(file_contents=raw, on_demand=True)
        try:
            def rows(sheet):
                for row in sheet.get_rows():
                    yield [xlrd.xldate_as_datetime(c.value,book.datemode) if c.ctype == xlrd.XL_CELL_DATE
                           else c.value for c in row]
            for sheet in book.sheets():
                yield sheet.name, rows(sheet)
        finally:
            book.release_resources()
    elif (len(raw) >= 33 and raw[0] in (2,3,4,5,48,49,50,67,99,131,139,203,245)
          and b"\0" in raw[:32]):
        fields, records = dbf_table(raw)
        if {"TR_DATE","TR_CODE","TR_QTTY","TR_STAT"} <= fields.keys():
            yield "KZ", (fields,records)
        else:
            def rows():
                yield list(fields)
                for record in records:
                    yield [record[s].strip().decode("cp1252",errors="replace") for s in fields.values()]
            yield "", rows()
    else:
        yield "", text_rows(raw,path)
