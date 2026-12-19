"""Analisis lokal tanpa menulis ke database operasional."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
from hashlib import blake2b
import math
from pathlib import Path
import re

from app.core.auto_files import sheets, sources
from app.core.dbf import FOCUS, fmt

WEEK = timedelta(days=7)
ALIASES = {
    "code":"kode kodeobat kodebarang sku kodeproduk idobat code medicinecode productcode itemcode barcode blkodebr stkodebr trcode",
    "name":"nama namaobat namabarang namaproduk obat produk barang name medicinename productname item description blnamabrg stnamabrg trdesc",
    "date":"tgl tanggal tgljual tanggaljual tanggalpenjualan tanggaltransaksi tgltransaksi date saledate transactiondate trdate bltglfak lastopnamedate tanggalopname",
    "week":"week minggu awalminggu weekstart",
    "sold":"terjual jumlahterjual qtyterjual penjualan jumlahpenjualan qtyjual sales sold demand permintaan unitssold",
    "qty":"qty jumlah kuantitas quantity jml volume jumlahobat trqtty jumlahbarang jumlahunit",
    "buy":"bljml jumlahbeli qtybeli dibeli pembelian purchasedqty",
    "stock":"stok stock sisa stokfisik stokakhir physicalstock stphisic",
    "sys":"stpc systemstock stoksistem",
    "unit":"satuan unit blsatuan trsatuan",
    "kind":"jenis jenistransaksi trstat tipetransaksi transactiontype type",
    "id":"transactionid idtransaksi notransaksi",
    "price":"harga hargajual price unitprice hargasatuan",
    "value":"totalprice totalharga totalpenjualan jumlahharga nilaitransaksi trjuml",
}
KEYS = {a:k for k,values in ALIASES.items() for a in values.split()}


def clean(v):
    if v is None:
        return ""
    if isinstance(v,float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def norm(v):
    return re.sub("[^a-z0-9]", "", clean(v).casefold())


@lru_cache(maxsize=8192)
def parse_day(s):
    s = s.split("T")[0].split(" ")[0].replace("/", "-").replace(".", "-")
    if len(s)==8 and s.isdigit():
        d = date(int(s[:4]), int(s[4:6]), int(s[6:]))
    else:
        y,m,d = s.split("-")
        if len(y) != 4:
            d,y = y,d
        d = date(int(y),int(m),int(d))
    if d.year < 1990 or d > date.today()+timedelta(days=1):
        raise ValueError()
    return d


def number(v):
    s = clean(v).replace(" ","")
    if "," in s and "." in s:
        s = s.replace("." if s.rfind(",") > s.rfind(".") else ",","")
    n = float(s.replace(",","."))
    if not math.isfinite(n) or abs(n) > 1e12:
        raise ValueError()
    return n


def layout(rows, label):
    for _ in range(25):
        row = next(rows, ())
        idx = {KEYS[norm(value)]:i for i,value in enumerate(row) if norm(value) in KEYS}
        if not ({"name","code"} & idx.keys()):
            continue
        if "buy" in idx:
            return "Pembelian", idx
        if "sold" not in idx:
            if {"stock","sys"} & idx.keys():
                return "Stok", idx
            if "qty" in idx:
                if re.search(r"pembelian|penerimaan|purchase|barang.masuk|belanja",label,re.I):
                    return "Pembelian",idx
                if re.search(r"opname|inventor|stok|stock|mutasi|transfer|retur|pesanan|pembayaran",label,re.I):
                    continue
        if {"qty","sold"} & idx.keys() and {"date","week"} & idx.keys():
            return ("Mingguan" if "week" in idx else "Penjualan"),idx
        if {"code","name","price"} <= idx.keys():
            return "Katalog",idx
    raise ValueError("Kolom belum dikenali")


class Analysis:
    def __init__(self):
        self.groups = defaultdict(lambda:defaultdict(Counter))
        self.money = defaultdict(lambda:defaultdict(dict))
        self.last = {}
        self.coverage = defaultdict(set)
        self.names = {}
        self.units = defaultdict(set)
        self.buy = defaultdict(Counter)
        self.stock = {}
        self.catalog = {}
        self.seen = set()
        self.files = []
        self.counts = Counter()

    def report(self,label,kind,valid=0,bad=0,duplicates=0):
        self.files.append((label,kind,valid,bad,duplicates))
        self.counts[kind] += 1

    def sale(self,kind,when,code,name,qty,unit,value=None):
        monday = when - timedelta(days=when.weekday())
        self.groups[kind][code][monday] += qty
        amounts = self.money[kind][code]
        old = amounts.get(monday,0)
        amounts[monday] = None if old is None or value is None else old+value
        self.last[kind] = max(self.last.get(kind,when),when)
        self.coverage[kind].add(monday)
        if name:
            self.names[code] = name
        if unit:
            self.units[kind,code].add(unit.lower())

    def cash(self,label,fields,records):
        valid = bad = duplicates = 0
        keyfields = [fields[k] for k in ("TR_STAT","TR_DATE","TR_TIME","TR_OPER","TR_ECRN","TR_URUT",
                      "TR_CODE","TR_QTTY","TR_JUML","TR_NFAKTUR") if k in fields]
        blank = slice(0,0)
        name = fields.get("TR_DESC",blank)
        unit = fields.get("TR_SATUAN",blank)
        total = fields.get("TR_JUML",blank)
        for row in records:
            stat = row[fields["TR_STAT"]].strip().upper()
            try:
                if stat not in (b"TR", b"RT"):
                    bad += 1
                    continue
                code = row[fields["TR_CODE"]].strip().decode("cp1252")
                when = parse_day(row[fields["TR_DATE"]].strip().decode("ascii"))
                qty = number(row[fields["TR_QTTY"]].decode("ascii"))
                if not code or qty <= 0:
                    raise ValueError()
            except (ValueError,OverflowError):
                bad += 1
                continue
            key = blake2b(b"\0".join(row[f].strip() for f in keyfields),digest_size=16).digest()
            if key in self.seen:
                duplicates += 1
                continue
            self.seen.add(key)
            try:
                value = abs(number(row[total].decode("ascii"))) * (1 if stat==b"TR" else -1)
            except (ValueError,OverflowError):
                value = None
            self.sale("Kasir",when,code,row[name].strip().decode("cp1252","replace"),
                      qty if stat==b"TR" else -qty,row[unit].strip().decode("cp1252","replace"),value)
            valid += 1
        self.report(label,"Kasir",valid,bad,duplicates)

    def table(self,label,rows,path):
        rows = iter(rows)
        kind,idx = layout(rows,Path(label).name)
        valid = bad = duplicates = 0
        stamp = re.fullmatch(r"ST(\d{6})",path.stem,re.I)
        stock_date = datetime.strptime(stamp[1],"%d%m%y").date() if stamp else date.min

        def field(*keys):
            for k in keys:
                if k in idx and idx[k] < len(row):
                    return clean(row[idx[k]])
            return ""

        for row in rows:
            try:
                name = field("name")
                code = field("code") or (name if "code" not in idx else "")
                if not code or len(code)>160 or len(name)>300:
                    raise ValueError()
                unit = field("unit").lower()
                if kind == "Katalog":
                    self.catalog[code] = number(field("price"))
                elif kind == "Stok":
                    d = parse_day(field("date")) if field("date") else stock_date
                    qty = number(field("stock","sys"))
                    if code not in self.stock or d >= self.stock[code][0]:
                        self.stock[code] = (d,qty,unit)
                elif kind == "Pembelian":
                    if "date" in idx:
                        d = parse_day(field("date"))
                        if re.fullmatch(r"BL(?:\d{4}|\d{6})",path.stem,re.I) and abs(d.year-2000-int(path.stem[-2:]))>1:
                            raise ValueError()
                    self.buy[code][unit] += number(field("buy","qty"))
                else:
                    status = norm(field("kind"))
                    when = parse_day(field("week","date"))
                    qty = number(field("sold","qty"))
                    if status in ("rt","return","retur","returpenjualan"):
                        qty = -abs(qty)
                    elif status not in ("","jual","penjualan","sale","sales","tr","keluar"):
                        raise ValueError()
                    if field("id"):
                        key = (when,field("id"),code,qty)
                        if key in self.seen:
                            duplicates += 1
                            continue
                        self.seen.add(key)
                    try:
                        value = (abs(number(field("value"))) * (-1 if qty<0 else 1)
                                 if field("value") else qty*number(field("price")))
                    except (ValueError,OverflowError):
                        value = None
                    self.sale(kind,when,code,name,qty,unit,value)
                if name:
                    self.names.setdefault(code,name)
                valid += 1
            except (ValueError,OverflowError):
                bad += 1
        self.report(label,kind,valid,bad,duplicates)

    def combine(self):
        """Utamakan sumber paling rinci per kode dan pekan, lanjutkan dengan pekan baru."""
        for high,low in (("Penjualan","Mingguan"),("Kasir","Penjualan"),("Kasir","Mingguan")):
            if high not in self.groups or low not in self.groups:
                continue
            for code in self.groups[high].keys() & self.groups[low].keys():
                extra = self.groups[low].pop(code)
                base = self.groups[high][code]
                additions = extra.keys()-base.keys()
                if not additions:
                    continue
                for day in additions:
                    base[day] = extra[day]
                    self.money[high][code][day] = self.money[low][code].get(day)
                self.units[high,code].update(self.units[low,code])
                self.coverage[high].update(additions)
                latest = min(self.last[low],max(additions)+timedelta(days=6))
                if low=="Mingguan":
                    latest = max(additions)+timedelta(days=6)
                self.last[high] = max(self.last[high],latest)

    def finish(self,update,summary_only=False):
        self.seen.clear()
        self.combine()
        from app.core.upload_dashboard import aggregate
        totals = aggregate(self)
        if summary_only:
            return totals
        update("Menyusun riwayat mingguan dan menguji model prediksi…")
        selected = {}
        results = {}
        for kind in ("Kasir","Penjualan","Mingguan"):
            group = self.groups.get(kind,{})
            if not group:
                continue
            end = self.last[kind]
            monday = end - timedelta(days=end.weekday())
            partial = kind != "Mingguan" and end.weekday()!=6
            if partial:
                monday -= WEEK
            series = {}
            span = 0
            while span < 104 and monday-WEEK*span in self.coverage[kind]:
                span += 1
            for code,values in group.items():
                if code in selected:
                    continue
                selected[code] = kind
                n = min(span,(monday-min(values)).days//7+1)
                if len(self.units[kind,code])>1:
                    results[code] = {"reason":"Satuan berbeda"}
                    continue
                history = [max(0.,values[monday-i*WEEK]) for i in reversed(range(max(0,n)))]
                if n < 16 or sum(v>0 for v in history[-16:]) < 6 or not any(history[-4:]):
                    results[code] = {"reason":"Riwayat kurang / tidak aktif"}
                    continue
                series[code] = history
            if series:
                update(f"Melatih model untuk {fmt(len(series))} barang · {kind}")
                results.update(forecast(series,monday+WEEK,partial))
        items = []
        for code in set(selected)|set(self.buy)|set(self.stock)|set(self.catalog):
            kind = selected.get(code)
            stamp,stock,stock_unit = self.stock.get(code,(date.min,None,""))
            units = self.units.get((kind,code),set())
            items.append(dict(code=code,name=self.names.get(code,""),kind=kind or "—",price=self.catalog.get(code),
                              unit="/".join(sorted(units)),stock=stock,stock_unit=stock_unit,
                              stamp=stamp.isoformat() if stamp!=date.min else "",
                              purchases=" + ".join(f"{fmt(q)} {u}".strip() for u,q in sorted(self.buy.get(code,{}).items())),
                              net=sum(self.groups[kind][code].values()) if kind and len(units)<=1 else None,
                              **results.get(code,{"reason":"Tanpa penjualan"})))
        items.sort(key=lambda r:("pred" not in r,r["code"] not in FOCUS,-sum(r.get("pred",[])),r["code"]))
        return dict(items=items,files=self.files,counts=self.counts,last=self.last,overview=totals)


def forecast(series,start,partial=False):
    """Modifikasi skala berdasarkan delapan minggu lampau saja. Empat minggu terakhir khusus uji."""
    import numpy as np
    from sklearn.ensemble import ExtraTreesRegressor

    codes = list(series)

    def fit_predict(skip):
        histories = [series[k][:-skip] if skip else series[k] for k in codes]
        # Batasi sampel pelatihan supaya katalog besar tetap ringan di laptop.
        limit = max(1, min(48,60000//len(codes)))
        samples = np.concatenate([np.lib.stride_tricks.sliding_window_view(np.asarray(h),9)[-limit:] for h in histories])
        scale = np.maximum(samples[:,:8].mean(axis=1),1.)
        model = ExtraTreesRegressor(n_estimators=24,max_depth=10,min_samples_leaf=3,n_jobs=1,random_state=42)
        model.fit(samples[:,:8]/scale[:,None],samples[:,8]/scale)
        window = np.asarray([h[-8:] for h in histories],dtype=float)
        predictions = []
        for _ in range(4+int(partial and not skip)):
            scale = np.maximum(window.mean(axis=1),1.)
            y = np.clip(model.predict(window/scale[:,None])*scale,0,window.max(axis=1)*2)
            predictions.append(y)
            window = np.column_stack((window[:,1:],y))
        return np.column_stack(predictions)

    test = fit_predict(4)
    actual = np.asarray([series[k][-4:] for k in codes])
    mae = np.abs(test-actual).mean(axis=1)
    pred = fit_predict(0)[:,-4:]
    if partial:
        start += WEEK
    return {code:dict(pred=pred[i].round(2).tolist(),start=start,mae=round(float(mae[i]),2),
                      history=len(series[code])) for i,code in enumerate(codes)}


def analyze(paths,update=lambda message:None,remember=None,archived=(),summary_only=False):
    state = Analysis()
    for label,raw in sources(paths,state.report,update,archived):
        before = len(state.files)
        try:
            path = Path(label)
            for title,rows in sheets(raw,path):
                if title=="KZ" and isinstance(rows,tuple):
                    state.cash(label,*rows)
                else:
                    part = label + (" · "+title if title else "")
                    try:
                        state.table(part,rows,path)
                    except ValueError as exc:
                        state.report(part,str(exc)[:70] or "Tabel tidak valid")
        except MemoryError:
            raise
        except Exception as exc:
            state.report(label,"Gagal dibaca · "+type(exc).__name__)
        if remember and any(row[2] for row in state.files[before:]):
            remember(label,raw)
    return state.finish(update,summary_only)
