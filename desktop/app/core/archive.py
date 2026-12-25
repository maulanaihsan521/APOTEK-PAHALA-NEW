"""Riwayat unggahan per profil. Sumber dan hasil disimpan sebagai satu transaksi."""
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import zlib

from app.core.auto_analysis import analyze
from app.core.dbf import scan


def archive_path():
    if os.getenv("APOTEK_STORAGE_DIR"):
        base = Path(os.environ["APOTEK_STORAGE_DIR"])
    elif os.getenv("APOTEK_DESKTOP_INI"):
        base = Path(os.environ["APOTEK_DESKTOP_INI"]).with_suffix(".data")
    else:
        base = Path(os.getenv("LOCALAPPDATA", Path.home()))/"ApotekPahalaDesktop"/"Data"
    return base/"unggahan.sqlite3"


def encode(value):
    if isinstance(value, date):
        return {"$tanggal":value.isoformat()}
    if isinstance(value, Decimal):
        return {"$desimal":str(value)}
    raise TypeError(type(value).__name__)


def decode(obj):
    if len(obj)==1:
        if "$tanggal" in obj:
            return date.fromisoformat(obj["$tanggal"])
        if "$desimal" in obj:
            return Decimal(obj["$desimal"])
    return obj


def history(kind):
    path = archive_path()
    if not path.exists():
        return []
    with closing(sqlite3.connect(path,timeout=1)) as db:
        return db.execute(
            "SELECT id, saved, title, items FROM history WHERE kind=? ORDER BY saved DESC,id DESC",
            (kind,)).fetchall()


def restore(kind,key):
    with closing(sqlite3.connect(archive_path())) as db:
        row = db.execute("SELECT result FROM history WHERE id=? AND kind=?",(key,kind)).fetchone()
        if row:
            return json.loads(zlib.decompress(row[0]),object_hook=decode)
    raise ValueError("Riwayat tidak ditemukan. Pilih unggahan lain.")


def clear_all():
    """Hapus seluruh riwayat unggahan lokal dan cache proyeksi hariannya."""
    path = archive_path()
    if path.exists():
        with closing(sqlite3.connect(path,timeout=30)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("history","members","sources","dashboard_cache"):
                if table in tables:
                    db.execute(f"DELETE FROM {table}")
            db.commit()
        try:
            with closing(sqlite3.connect(path,timeout=30)) as db:
                db.execute("VACUUM")
        except sqlite3.Error:
            pass
    harian_dir = path.parent/"harian"
    if harian_dir.is_dir():
        for cached in harian_dir.glob("*.json"):
            try:
                cached.unlink()
            except OSError:
                pass


def _members(db,key):
    for name,raw in db.execute(
            "SELECT m.name,s.raw FROM members m JOIN sources s ON m.digest=s.digest "
            "WHERE m.entry=? ORDER BY m.rowid",(key,)):
        yield name,zlib.decompress(raw)


def dashboard(kind,key,weeks):
    from app.core.upload_dashboard import overview
    with closing(sqlite3.connect(archive_path(),timeout=8)) as db:
        row = db.execute("SELECT saved,title,result FROM history WHERE id=? AND kind=?",
                         (key,kind)).fetchone()
        if not row:
            raise ValueError("Unggahan tidak ditemukan. Pilih sumber lain.")
        saved,title,content = row
        data = json.loads(zlib.decompress(content),object_hook=decode)
        if kind=="ai" and "overview" not in data:
            # Versi 1.6 menyimpan jumlah sepanjang riwayat, tanpa tren per pekan.
            db.execute("CREATE TABLE IF NOT EXISTS dashboard_cache(entry INTEGER PRIMARY KEY,saved TEXT,result TEXT)")
            cached = db.execute("SELECT result FROM dashboard_cache WHERE entry=? AND saved=?",
                                (key,saved)).fetchone()
            if cached:
                data["overview"] = json.loads(cached[0])
            else:
                data["overview"] = analyze([],archived=_members(db,key),summary_only=True)
                with db:
                    db.execute("INSERT OR REPLACE INTO dashboard_cache VALUES(?,?,?)",
                               (key,saved,json.dumps(data["overview"],allow_nan=False)))
    return overview(data,kind,key,title,weeks)


def _open():
    path = archive_path()
    path.parent.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(path,timeout=8)
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sources(
            digest BLOB PRIMARY KEY, raw BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS history(
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, fingerprint BLOB UNIQUE,
            title TEXT NOT NULL, saved TEXT NOT NULL, items INTEGER NOT NULL, result BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS members(
            entry INTEGER REFERENCES history(id) ON DELETE CASCADE, name TEXT,
            digest BLOB REFERENCES sources(digest), PRIMARY KEY(entry,name,digest));
    """)
    return db


def process(kind,paths,update=lambda _:None,previous=None):
    """Gunakan kembali salinan internal ketika menambah file ke analisis tersimpan."""
    paths = list(map(Path,paths))
    title = ", ".join(p.name for p in paths)[:150]
    from app.core.daily import SOURCE, check_folder
    if kind == "ai" and len(paths)>1 and any(path.name.casefold()==SOURCE.casefold() and path.is_dir() for path in paths):
        raise ValueError("Pilih Data Penjualan Perhari saja, terpisah dari sumber lain.")
    is_daily = (kind == "ai" and len(paths) == 1 and title.casefold() == SOURCE.casefold()
                and paths[0].is_dir())
    if is_daily:
        if previous is not None:
            raise ValueError("Gunakan Pilih folder agar unggahan harian tetap terpisah.")
        check_folder(paths[0])
    members = []
    with closing(_open()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = set(row[0] for row in db.execute("SELECT digest FROM sources"))

        def remember(label,raw):
            digest = sha256(raw).digest()
            if digest not in existing:
                db.execute("INSERT INTO sources VALUES (?,?)",(digest,zlib.compress(raw,1)))
                existing.add(digest)
            members.append((label,digest))

        if previous is not None:
            old = db.execute("SELECT title FROM history WHERE id=? AND kind='ai'",(previous,)).fetchone()
            if not old or kind!="ai":
                raise ValueError("Unggahan sebelumnya tidak tersedia.")
            if old[0].casefold() == SOURCE.casefold():
                raise ValueError("Tambahkan berkas KZ ke folder sumber, lalu pilih kembali folder tersebut.")
            title = (old[0]+" + "+title)[:200]
        if kind=="ai":
            data = analyze(paths,update,remember,_members(db,previous) if previous else ())
        elif kind=="dbf":
            data = scan(paths[0],remember)
        else:
            raise ValueError("Jenis unggahan belum dikenal.")
        if is_daily and (any(k not in {"Kasir", "Salinan identik"} for k in data["counts"]) or
                         any(t["kind"] != "Kasir" for t in data["items"])):
            raise ValueError("Unggahan harian tidak disimpan. Periksa format setiap berkas KZ.")
        if is_daily:
            data["items"].sort(key=lambda row: ("pred" not in row, -sum(row.get("pred", [])), row["code"]))
        if not data["items"] or not members:
            db.rollback()
            return data,None

        update("Menyimpan data dan hasil ke riwayat lokal…")
        # Nama dasar penting untuk tanggal opname ST*.DBF. Pindah folder tidak membuat entri baru.
        signature = sha256(kind.encode())
        for name,key in sorted((Path(label).name.casefold(),key) for label,key in members):
            signature.update(name.encode()+b"\0"+key)
        content = zlib.compress(json.dumps(data,default=encode,ensure_ascii=False,
                                           separators=(",",":"),allow_nan=False).encode(),3)
        db.execute("""INSERT INTO history(kind,fingerprint,title,saved,items,result) VALUES(?,?,?,?,?,?)
            ON CONFLICT(fingerprint) DO UPDATE SET title=excluded.title,saved=excluded.saved,
            items=excluded.items,result=excluded.result""",
            (kind,signature.digest(),title,datetime.now().isoformat(),len(data["items"]),content))
        key = db.execute("SELECT id FROM history WHERE fingerprint=?",(signature.digest(),)).fetchone()[0]
        db.execute("DELETE FROM members WHERE entry=?",(key,))
        db.executemany("INSERT OR IGNORE INTO members VALUES(?,?,?)",((key,*row) for row in members))
        update("Menyelesaikan penyimpanan…")
        return data,key
