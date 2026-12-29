"""Import wizard: unggah, preview, pemetaan kolom, validasi, commit."""
from __future__ import annotations

import json
import re
import uuid
import math
import time
import zipfile
from functools import lru_cache
from datetime import date, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import ALLOWED_EXTENSIONS, DATASET_DIR, MAX_UPLOAD_MB, UPLOAD_DIR
from app.core.deps import require_admin
from app.core.profile_lock import exclusive_profile
from app.core.ratelimit import check_sensitive_action
from app.database.database import get_db
from app.models.models import (
    ImportBatch, Inventory, InventoryMovement, Medicine, Sale, User, WeatherData,
)
from app.services.activity_service import log_activity, notify
from app.services.demand_stats import recompute_demand_stats
from app.services.export_service import csv_response

router = APIRouter(prefix="/imports", tags=["Import Data"])

REQUIRED = {
    "sales": ["sale_date", "medicine_code", "quantity"],
    "weather": ["weather_date", "temperature", "rainfall", "humidity"],
    "medicines": ["code", "name", "price"],
    "inventory": ["medicine_code", "system_stock", "physical_stock"],
}

ALIASES = {
    "sale_date": ["sale_date", "tanggal transaksi", "week", "pekan", "tanggal", "tgl", "date", "tanggal penjualan"],
    "medicine_code": ["medicine_code", "kode obat", "kode", "code", "kode barang", "kode_obat"],
    "medicine_name": ["medicine_name", "nama obat", "nama", "name", "nama_obat"],
    "quantity": ["quantity", "jumlah", "qty", "terjual", "kuantitas", "jumlah terjual", "qty terjual"],
    "unit_price": ["unit_price", "harga satuan", "harga", "price", "harga_satuan"],
    "transaction_code": ["transaction_code", "id transaksi", "no transaksi", "kode transaksi", "transaction"],
    "weather_date": ["weather_date", "tanggal", "tgl", "date"],
    "temperature": ["temperature", "suhu", "suhu rata-rata", "temp"],
    "rainfall": ["rainfall", "curah hujan", "hujan", "rain"],
    "humidity": ["humidity", "kelembapan", "kelembaban", "humidity (%)"],
    "is_priority": ["is_priority","prioritas"],
    "cost_price": ["cost_price","harga beli"],
    "code": ["code", "kode", "kode obat", "kode_obat"],
    "name": ["name", "nama", "nama obat", "nama_obat"],
    "category": ["category", "kategori"],
    "unit": ["unit", "satuan"],
    "price": ["price", "harga", "harga satuan"],
    "min_stock": ["min_stock", "minimum stok", "stok minimum", "min stok"],
    "safety_stock": ["safety_stock", "stok pengaman", "safety stok"],
    "system_stock": ["system_stock", "stok sistem", "stok_sistem"],
    "physical_stock": ["physical_stock", "stok fisik", "stok_fisik"],
    "last_opname_date": ["last_opname_date", "tanggal opname", "tgl opname"],
}


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()


def _read_file(path: Path) -> pd.DataFrame:
    import pandas as pd
    extension = path.suffix.lower()
    if extension == ".xlsx":
        try:
            with zipfile.ZipFile(path) as archive:
                if sum(x.file_size for x in archive.infolist()) > 128 * 1024 * 1024:
                    raise HTTPException(422,"Isi Excel terlalu besar. Pisahkan menjadi beberapa berkas.")
        except zipfile.BadZipFile as exc:
            raise HTTPException(422,"Excel rusak atau format tidak sesuai.") from exc
    try:
        if extension == ".csv":
            try:
                frame = pd.read_csv(path, nrows=50001, dtype=str, keep_default_na=False, sep=None, engine="python", encoding="utf-8-sig")
            except UnicodeDecodeError:
                frame = pd.read_csv(path, nrows=50001, dtype=str, keep_default_na=False, sep=None, engine="python", encoding="latin-1")
        else:
            frame = pd.read_excel(path, dtype=str, nrows=50001, keep_default_na=False)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Berkas tidak dapat dibaca: {exc}") from exc
    if len(frame.columns) > 150 or len(frame) * len(frame.columns) > 2000000:
        raise HTTPException(422,"Terlalu banyak kolom atau sel. Kurangi ukuran tabel.")
    frame = frame.fillna("")
    frame.columns = [str(column).strip() for column in frame.columns]
    if not frame.columns.is_unique:
        raise HTTPException(422, "Nama kolom tidak boleh sama.")
    return frame


def _suggest_mapping(columns: list[str]) -> dict[str, str]:
    normalized = {_slug(column): column for column in columns}
    mapping: dict[str, str] = {}
    for target, aliases in ALIASES.items():
        for alias in aliases:
            if _slug(alias) in normalized:
                mapping[target] = normalized[_slug(alias)]
                break
    return mapping


def _to_float(value) -> float:
    if value is None:
        return 0.0
    text = str(value).strip().replace("Rp", "").replace(" ", "")
    if not text:
        return 0.0
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(".", "").replace(",", ".")
    result = float(text)
    if not math.isfinite(result) or abs(result) > 1e15:
        raise ValueError
    return result


def _whole(value):
    number = _to_float(value)
    if not number.is_integer() or number < 0 or number > 2147483647:
        raise ValueError
    return int(number)


@lru_cache(maxsize=8192)
def _to_date(value) -> date | None:
    import pandas as pd
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        pass
    parsed = pd.to_datetime(text, dayfirst=True, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def _validate_row(import_type: str, row: dict, medicine_lookup: dict[str, Medicine]) -> tuple[str | None, dict]:
    clean: dict = {}
    for key in REQUIRED[import_type]:
        if not str(row.get(key, "")).strip():
            return f"Nilai {key} wajib diisi.", clean
    if import_type == "sales":
        sale_date = _to_date(row.get("sale_date"))
        if not sale_date:
            return "Tanggal tidak valid.", clean
        code = str(row.get("medicine_code", "")).strip()
        medicine = medicine_lookup.get(code.lower())
        if not medicine:
            return f"Kode obat '{code}' tidak terdaftar.", clean
        try:
            quantity = _whole(row["quantity"])
        except ValueError:
            return "Jumlah harus berupa bilangan bulat positif.", clean
        if quantity <= 0:
            return "Jumlah harus lebih dari nol.", clean
        try:
            price = _to_float(row.get("unit_price") or medicine.price)
        except ValueError:
            return "Harga satuan tidak valid.", clean
        if price < 0:
            return "Harga tidak boleh negatif.", clean
        clean = {
            "sale_date": sale_date,
            "medicine": medicine,
            "quantity": quantity,
            "unit_price": price,
            "transaction_code": str(row.get("transaction_code", "")).strip(),
        }
    elif import_type == "weather":
        weather_date = _to_date(row.get("weather_date"))
        if not weather_date:
            return "Tanggal cuaca tidak valid.", clean
        try:
            temperature = _to_float(row.get("temperature"))
            rainfall = _to_float(row.get("rainfall"))
            humidity = _to_float(row.get("humidity"))
        except ValueError:
            return "Nilai cuaca harus berupa angka.", clean
        if not (-10 <= temperature <= 60):
            return "Suhu di luar rentang wajar (-10 sampai 60 °C).", clean
        if not (0 <= humidity <= 100):
            return "Kelembapan harus 0-100%.", clean
        if rainfall < 0:
            return "Curah hujan tidak boleh negatif.", clean
        clean = {"weather_date": weather_date, "temperature": temperature,
                 "rainfall": rainfall, "humidity": humidity}
    elif import_type == "medicines":
        code = str(row.get("code", "")).strip()
        name = str(row.get("name", "")).strip()
        if not code:
            return "Kode obat wajib diisi.", clean
        if not name:
            return "Nama obat wajib diisi.", clean
        try:
            price = _to_float(row.get("price"))
            min_stock = _whole(row.get("min_stock") or 0)
            safety_stock = _whole(row.get("safety_stock") or 0)
            cost = _to_float(row.get("cost_price") or 0)
            if price < 0 or cost < 0:
                raise ValueError
        except ValueError:
            return "Harga/stok minimum tidak valid.", clean
        clean = {
            "code": code, "name": name,
            "category": str(row.get("category") or "Umum").strip(),
            "unit": str(row.get("unit") or "Strip").strip(),
            "price": price, "min_stock": min_stock,
            "safety_stock": safety_stock, "cost_price": cost,
            "is_priority": str(row.get("is_priority","")).lower().strip() in ("1","ya","true","yes"),
        }
    elif import_type == "inventory":
        code = str(row.get("medicine_code", "")).strip()
        medicine = medicine_lookup.get(code.lower())
        if not medicine:
            return f"Kode obat '{code}' tidak terdaftar.", clean
        try:
            system_stock = _whole(row["system_stock"])
            physical_stock = _whole(row["physical_stock"])
        except ValueError:
            return "Stok harus berupa angka bulat.", clean
        if row.get("last_opname_date") and not _to_date(row["last_opname_date"]):
            return "Tanggal opname tidak valid.", clean
        if system_stock < 0 or physical_stock < 0:
            return "Stok tidak boleh negatif.", clean
        clean = {
            "medicine": medicine, "system_stock": system_stock,
            "physical_stock": physical_stock,
            "last_opname_date": _to_date(row.get("last_opname_date")),
        }
    return None, clean


def _load_medicine_lookup(db: Session) -> dict[str, Medicine]:
    medicines = db.scalars(select(Medicine)).all()
    lookup = {}
    for medicine in medicines:
        lookup[medicine.code.lower()] = medicine

    return lookup


@router.get("/template/{import_type}", summary="Unduh template import")
def download_template(import_type: str):
    import pandas as pd
    mapping = {
        "sales": "template_penjualan.csv",
        "weather": "template_cuaca.csv",
        "medicines": "template_obat.csv",
        "inventory": "template_stok.csv",
    }
    if import_type not in mapping:
        raise HTTPException(status_code=404, detail="Jenis template tidak dikenal.")
    examples = {
        "medicines": ["code,name,category,unit,price,min_stock,safety_stock","OBT-001,Contoh Obat,Umum,Tablet,2500,20,10"],
        "sales": ["sale_date,medicine_code,quantity,unit_price,transaction_code","2026-01-05,OBT-001,12,2500,T-001"],
        "inventory": ["medicine_code,system_stock,physical_stock,last_opname_date","OBT-001,120,118,2026-01-05"],
        "weather": ["weather_date,temperature,rainfall,humidity","2026-01-05,27.1,12.5,84"]
    }
    cols, record = examples[import_type]
    return csv_response(pd.DataFrame([record.split(",")],columns=cols.split(",")),f"Template_{import_type}")


FIELDS = {
    "sales": REQUIRED["sales"] + ["unit_price","transaction_code"],
    "weather": REQUIRED["weather"],
    "medicines": REQUIRED["medicines"] + ["category","unit","min_stock","safety_stock","cost_price","is_priority"],
    "inventory": REQUIRED["inventory"] + ["last_opname_date"],
}


def _rows(frame, mapping):
    positions = {k:frame.columns.get_loc(col) for k,col in mapping.items()}
    for i, values in enumerate(frame.itertuples(index=False,name=None)):
        yield i, {k:values[j] for k,j in positions.items()}


def _mapped(raw, frame, kind):
    try:
        data = json.loads(raw)
        if not isinstance(data,dict) or not all(k in FIELDS[kind] and isinstance(v,str) and v in frame.columns for k,v in data.items()):
            raise ValueError
        if len(set(data.values())) != len(data):
            raise ValueError
        return data
    except (ValueError,TypeError,KeyError) as exc:
        raise HTTPException(422, "Pilih kolom berbeda untuk setiap isian.") from exc


def _code(clean,index):
    return clean["transaction_code"] or (
        f"IMP-{clean['sale_date']:%Y%m%d}-{clean['medicine'].code}-{index:05d}-{clean['quantity']}-{int(clean['unit_price'])}"
    )


def _sale_keys(db,frame,mapping,lookup):
    result=set()
    codes=set()
    for index,row in _rows(frame,mapping):
        error,clean=_validate_row("sales",row,lookup)
        if not error:
            codes.add(_code(clean,index))
    codes=list(codes)
    for start in range(0,len(codes),800):
        result.update(tuple(r) for r in db.execute(select(Sale.transaction_code,Sale.medicine_id)
                     .where(Sale.transaction_code.in_(codes[start:start+800]))))
    return result


def _inspect(frame,kind,mapping,db):
    lookup=_load_medicine_lookup(db)
    seen=set()
    if kind=="sales":
        seen=_sale_keys(db,frame,mapping,lookup)
    elif kind=="weather":
        seen=set(db.scalars(select(WeatherData.weather_date)))
    elif kind=="medicines":
        seen=set(lookup)
    stock={r.medicine_id:(r.system_stock,r.physical_stock,r.last_opname_date) for r in db.scalars(select(Inventory))} if kind=="inventory" else {}
    errors=[]
    valid=invalid=duplicates=units=amount=0
    dates=[]
    for i,row in _rows(frame,mapping):
        error,c=_validate_row(kind,row,lookup)
        if error:
            invalid+=1
            if len(errors)<20:
                errors.append(dict(row=i+2,message=error))
            continue
        if kind=="inventory":
            med=c["medicine"].id
            old=stock.get(med,(0,0,None))
            new=(c["system_stock"],c["physical_stock"],c["last_opname_date"] or old[2])
            if old==new:
                duplicates+=1
                continue
            stock[med]=new
            units+=new[1]
            amount+=new[1]-new[0]
        else:
            if kind=="sales": key=(_code(c,i),c["medicine"].id)
            elif kind=="weather":key=c["weather_date"]
            else:key=c["code"].lower()
            if key in seen:
                duplicates+=1
                continue
            seen.add(key)
            if kind=="sales":
                units+=c["quantity"]
                amount+=round(c["unit_price"]*c["quantity"],2)
                dates.append(c["sale_date"])
            elif kind=="weather":
                dates.append(c["weather_date"])
                amount+=c["rainfall"]
            else:
                units+=int(c["is_priority"])
        valid+=1
    fmt=lambda n:f"{n:,.2f}".rstrip("0").rstrip(".").translate(str.maketrans(".,",",."))
    summary={"sales":f"{fmt(units)} unit  ·  Nilai penjualan Rp {fmt(amount)}",
             "inventory":f"Stok fisik {fmt(units)} unit  ·  Selisih {fmt(amount)} unit",
             "medicines":f"{valid} obat baru  ·  {units} obat prioritas",
             "weather":f"{valid} hari  ·  Total hujan {fmt(amount)} mm"}[kind]
    if dates:
        summary+=f"  ·  {min(dates):%d/%m/%Y} – {max(dates):%d/%m/%Y}"
    return dict(valid_preview=valid, invalid=invalid,duplicates=duplicates,error_preview=errors,
                summary=summary if valid else "Belum ada baris baru yang siap disimpan.")


def _staged(token,admin_id,kind):
    if not re.fullmatch(r"[a-f0-9]{32}",token):
        raise HTTPException(400,"Kode unggahan tidak valid.")
    files=list(UPLOAD_DIR.glob(f"{token}-{admin_id}-{kind}.*"))
    if not files or time.time()-files[0].stat().st_mtime>3600:
        raise HTTPException(404,"Pratinjau berakhir. Pilih berkas kembali.")
    return files[0]


@router.post("/preview", summary="Unggah dan pratinjau berkas")
def preview_import(
    mapping_json: str = Form(""),
    file: UploadFile = File(...),
    import_type: str = Form(...),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    check_sensitive_action(admin.id, "import_preview")
    if import_type not in (*REQUIRED, "auto"):
        raise HTTPException(400, "Jenis data tidak dikenal.")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(400,"Pilih berkas CSV, XLS, atau XLSX.")
    content=file.file.read(MAX_UPLOAD_MB*1024*1024+1)
    if len(content)>MAX_UPLOAD_MB*1024*1024:
        raise HTTPException(400, f"Maksimal {MAX_UPLOAD_MB} MB.")
    for old in UPLOAD_DIR.glob("*-*-*.*"):
        if re.fullmatch(r"[0-9a-f]{32}-[0-9]+-(sales|weather|medicines|inventory)\.(csv|xlsx?)",old.name):
            try:
                if time.time()-old.stat().st_mtime>3600:old.unlink(missing_ok=True)
            except OSError: pass
    token=uuid.uuid4().hex
    path=UPLOAD_DIR/f"{token}{ext}"
    path.write_bytes(content)
    try:
        frame=_read_file(path)
        if frame.empty or len(frame)>50000:
            raise HTTPException(422,"Berkas harus memuat 1 sampai 50.000 baris data.")
        columns=list(frame.columns)
        suggested=_suggest_mapping(columns)
        options=["medicines","sales","weather","inventory"]
        matches=[k for k in options if all(f in suggested for f in REQUIRED[k])]
        ambiguous=import_type=="auto" and len(matches)>1
        if import_type=="auto":
            import_type=next(iter(matches),None)
            if not import_type:
                import_type=max(options,key=lambda k:sum(f in suggested for f in REQUIRED[k])/len(REQUIRED[k]))
        mapping=(_mapped(mapping_json,frame,import_type) if mapping_json else
                 {k:suggested[k] for k in FIELDS[import_type] if k in suggested})
        missing=[k for k in REQUIRED[import_type] if k not in mapping]
        result=_inspect(frame,import_type,mapping,db) if not missing else dict(valid_preview=0,error_preview=[],invalid=0,duplicates=0,summary="Lengkapi kolom wajib untuk mengolah data.")
        # A quantity column alone cannot distinguish purchases or returns from sales.
        uncertain_sales=import_type=="sales" and not mapping_json and (
            re.search(r"pembelian|purchase|retur|opname|mutasi|stok|stock",file.filename or "",re.I)
            or any(_slug(c) in {"jenis","jenis transaksi","tipe transaksi","status","tr stat","pembelian","retur"}
                   for c in columns))
        result.update(autosave_safe=not (ambiguous or uncertain_sales),
            file_token=token,file_name=file.filename,import_type=import_type,columns=columns,
            mapping=mapping,required=REQUIRED[import_type],fields=FIELDS[import_type],missing=missing,
            total_rows=len(frame),sample_rows=frame.head(8).to_dict("records"))
        path.rename(UPLOAD_DIR/f"{token}-{admin.id}-{import_type}{ext}")
        return result
    finally:
        path.unlink(missing_ok=True)


@router.delete("/preview/{kind}/{token}")
def discard_preview(kind:str,token:str,admin:User=Depends(require_admin)):
    if kind not in REQUIRED:
        raise HTTPException(400,"Jenis data tidak dikenal.")
    _staged(token,admin.id,kind).unlink(missing_ok=True)
    return {"ok":True}


@router.post("/commit", summary="Proses import")
def commit_import(
    file_token: str = Form(...),
    import_type: str = Form(...),
    mapping_json: str = Form(...),
    skip_duplicates: bool = Form(True),
    automatic: bool = Form(False),
    original_name: str = Form(""),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if import_type not in REQUIRED:
        raise HTTPException(status_code=400, detail="Jenis import tidak dikenal.")
    path = _staged(file_token,user.id,import_type)
    frame = _read_file(path)
    mapping = _mapped(mapping_json,frame,import_type)
    if not all(mapping.get(key) for key in REQUIRED[import_type]):
        raise HTTPException(422,"Kolom wajib belum lengkap.")
    lookup = _load_medicine_lookup(db)
    check_sensitive_action(user.id, "import_commit")
    inserted = skipped = 0
    affected_medicine_ids: set[int] = set()
    errors: list[dict] = []
    batch_code = f"IMP-{datetime.now():%Y%m%d%H%M%S}-{file_token[:8]}"
    seen_codes = _sale_keys(db,frame,mapping,lookup) if import_type=="sales" else set()
    seen_dates: set[date] = set()

    for index, row in _rows(frame,mapping):
        error, clean = _validate_row(import_type, row, lookup)
        if error:
            if len(errors) < 100:
                errors.append({"row": int(index) + 2, "message": error})
            skipped += 1
            continue
        if import_type == "sales":
            medicine: Medicine = clean["medicine"]
            code = _code(clean,index)
            key = (code,medicine.id)
            if key in seen_codes:
                skipped += 1
                continue
            seen_codes.add(key)
            affected_medicine_ids.add(medicine.id)
            db.add(Sale(
                transaction_code=code,
                sale_date=clean["sale_date"],
                medicine_id=medicine.id,
                quantity=clean["quantity"],
                unit_price=clean["unit_price"],
                total_price=round(clean["quantity"] * clean["unit_price"], 2),
                source="import",
                created_by=user.id,
            ))
            inserted += 1
        elif import_type == "weather":
            if clean["weather_date"] in seen_dates or db.scalar(
                select(WeatherData).where(WeatherData.weather_date == clean["weather_date"])
            ):
                skipped += 1
                continue
            seen_dates.add(clean["weather_date"])
            db.add(WeatherData(
                weather_date=clean["weather_date"], temperature=clean["temperature"],
                rainfall=clean["rainfall"], humidity=clean["humidity"],
                source="Import berkas",
            ))
            inserted += 1
        elif import_type == "medicines":
            if clean["code"].lower() in lookup:
                skipped += 1
                continue
            medicine = Medicine(
                code=clean["code"], name=clean["name"], category=clean["category"],
                unit=clean["unit"], price=clean["price"], min_stock=clean["min_stock"],
                safety_stock=clean["safety_stock"], cost_price=clean["cost_price"], is_priority=clean["is_priority"], is_demo=False,
                stock_thresholds_auto=not (clean["min_stock"] or clean["safety_stock"]),
            )
            db.add(medicine)
            db.flush()
            db.add(Inventory(medicine_id=medicine.id, system_stock=0, physical_stock=0))
            lookup[medicine.code.lower()] = medicine
            inserted += 1
        elif import_type == "inventory":
            medicine = clean["medicine"]
            inventory = db.scalar(select(Inventory).where(Inventory.medicine_id == medicine.id))
            if not inventory:
                inventory = Inventory(medicine_id=medicine.id, system_stock=0, physical_stock=0)
                db.add(inventory)
                db.flush()
            if automatic and inventory.last_opname_date and (
                not clean["last_opname_date"] or clean["last_opname_date"] < inventory.last_opname_date
            ):
                skipped += 1
                continue
            if skip_duplicates and inventory.system_stock == clean["system_stock"] and inventory.physical_stock == clean["physical_stock"] and (not clean["last_opname_date"] or inventory.last_opname_date == clean["last_opname_date"]):
                skipped += 1
                continue
            before = inventory.physical_stock
            inventory.system_stock = clean["system_stock"]
            inventory.physical_stock = clean["physical_stock"]
            if clean["last_opname_date"]:
                inventory.last_opname_date = clean["last_opname_date"]
            db.add(InventoryMovement(
                medicine_id=medicine.id,
                stock_before=before,
                stock_after=clean["physical_stock"],
                change_type="import",
                quantity_change=clean["physical_stock"] - before,
                user_id=user.id,
                note=f"Import stok {batch_code}",
            ))
            inserted += 1
        if inserted and inserted % 500 == 0:
            db.flush()

    if affected_medicine_ids:
        db.flush()
        recompute_demand_stats(db, sorted(affected_medicine_ids))
    batch = ImportBatch(
        batch_code=batch_code,
        import_type=import_type,
        file_name=Path(original_name.replace("\\","/")).name[:200] or path.name,
        total_rows=int(len(frame)),
        inserted_rows=inserted,
        skipped_rows=skipped,
        errors_json=json.dumps(errors, ensure_ascii=False),
        user_id=user.id,
    )
    db.add(batch)
    log_activity(db, user, "import",
                 f"Import {import_type} selesai: {inserted} baris masuk, {skipped} dilewati.",
                 "import", None)
    notify(db, "import", "Import data selesai",
           f"{inserted} baris {import_type} berhasil diimpor, {skipped} dilewati.",
           "success" if inserted else "warning")
    db.commit()
    path.unlink(missing_ok=True)
    return {
        "batch_code": batch_code,
        "import_type": import_type,
        "total_rows": int(len(frame)),
        "inserted": inserted,
        "skipped": skipped,
        "errors": errors,
    }


@router.get("/last-sync", summary="Waktu sinkronisasi unggahan terakhir")
def last_sync(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    from app.services.settings_service import get_json
    return get_json(db, "last_upload_sync", {})


class SyncOperationalRequest(BaseModel):
    ai_id: int | None = None
    dbf_id: int | None = None
    weather: bool = True
    recommendation: bool = True
    include_latest_dbf_stock: bool = False


@router.post("/sync-operational", dependencies=[Depends(exclusive_profile)], summary="Sinkronkan arsip unggahan ke data operasional")
def sync_operational(
    payload: SyncOperationalRequest,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Pindahkan isi unggahan lokal ke Penjualan, Stok, Cuaca, Pengadaan, dan Laporan."""
    from app.services.operational_sync_service import sync_uploads_to_operational

    check_sensitive_action(user.id, "sync_operational")
    try:
        return sync_uploads_to_operational(
            db,
            user,
            ai_id=payload.ai_id,
            dbf_id=payload.dbf_id,
            include_weather=payload.weather,
            include_recommendation=payload.recommendation,
            include_latest_dbf_stock=payload.include_latest_dbf_stock,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/history", summary="Riwayat import")
def import_history(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(ImportBatch).order_by(ImportBatch.created_at.desc()).limit(30)).all()
    return [{
        "id": row.id,
        "batch_code": row.batch_code,
        "import_type": row.import_type,
        "file_name": row.file_name,
        "total_rows": row.total_rows,
        "inserted_rows": row.inserted_rows,
        "skipped_rows": row.skipped_rows,
        "created_at": row.created_at.isoformat(),
    } for row in rows]
