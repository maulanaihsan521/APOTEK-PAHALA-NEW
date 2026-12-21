"""Audit retrospektif dari satu titik asal. Jalankan dengan ZIP lokal tepercaya."""
from pathlib import Path
import io
import json
import argparse
import zipfile
import pandas as pd
import numpy as np
from catboost import CatBoostRegressor
from sklearn.preprocessing import StandardScaler
from sklearn.cluster import KMeans

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('package', type=Path, help='ZIP pemodelan final lokal')
parser.add_argument('output', type=Path, help='Tujuan JSON di luar repositori')
args = parser.parse_args()
if args.output.suffix.lower() != '.json':
    parser.error('Pilih berkas keluaran .json')
cut = pd.Timestamp('2025-01-01')
start = pd.Timestamp('2017-08-01')
months = pd.date_range(start, cut, freq='MS', inclusive='left')
days = (cut - start).days
with zipfile.ZipFile(args.package) as z:
    def read(name):
        return pd.read_parquet(io.BytesIO(z.read('data/clean/' + name + '.parquet')))
    meta = json.loads(z.read('models/metadata_model.json'))
    raw = read('penjualan/harian_sparse')
    supplies = read('stock/stock_bl_clean')
    weather = read('cuaca/cuaca_banjarnegara_bulanan')


def daily(df, cols):
    df = df.loc[:, cols].copy()
    df.columns = ['code', 'date', 'qty', 'price'][:len(cols)]
    df['code'] = df.code.astype(str).str.replace(r'\.0$', '', regex=True).str.strip().str.upper().str.lstrip('0')
    df['date'] = pd.to_datetime(df.date).dt.normalize()
    df = df[(df.date >= start) & ~df.code.isin(['', 'NAN'])]
    agg = {'qty': 'sum'}
    if 'price' in df:
        agg['price'] = 'max'
    return df.groupby(['code', 'date'], as_index=False).agg(agg)


sales = daily(raw, ['kode_obat', 'tgl', 'qty'])
stock = daily(supplies, ['BL_KODEBR', 'BL_TGLFAK', 'BL_JML', 'BL_HBL'])
del raw, supplies
train = sales[sales.date < cut]
stock = stock[stock.date < cut]
codes = pd.Index(sorted(train.code.unique()))
x = pd.DataFrame(index=codes)
x['KODE_NORM'] = codes
for df, tag in [(train, 'JUAL'), (stock, 'STOK')]:
    g = df[df.qty > 0].groupby('code').qty
    count = g.size().reindex(codes, fill_value=0)
    adi = days / count.clip(lower=1)
    cv = (g.std() / g.mean()).pow(2).reindex(codes).fillna(0)
    x['ADI_'+tag], x['CV2_'+tag] = adi, cv
    x['RATA_HARIAN_'+tag] = g.sum().reindex(codes, fill_value=0)/days
    x['POLA_'+tag] = np.select([count == 0, (adi < 1.32) & (cv < .49), adi < 1.32, cv < .49],
                               ['Tidak Ada Aktivitas', 'Smooth', 'Erratic', 'Intermittent'], default='Lumpy')
price = stock[stock.price > 0].groupby('code').price.last()
x['NILAI_MODAL_JUAL'] = x.RATA_HARIAN_JUAL * days * price.reindex(codes, fill_value=0)
a = StandardScaler().fit_transform(np.log1p(x[meta['fitur_kmeans']].clip(lower=0)))
labels = KMeans(n_clusters=3, n_init=20, random_state=42).fit_predict(a)
order = x.groupby(labels).RATA_HARIAN_JUAL.mean().sort_values(ascending=False).index
x['CLUSTER_KMEANS'] = [str(order.get_loc(i)) for i in labels]
clim = weather[(weather.BULAN_TGL >= start) & (weather.BULAN_TGL < cut)].drop(columns='BULAN_TGL').groupby('BULAN_ANGKA').mean()
assert len(clim) == 12 and clim.notna().all().all()


def matrix(df, field, dates):
    return df.groupby(['code', df.date.dt.to_period('M')])[field].sum().unstack().reindex(
        index=codes, columns=dates.to_period('M')).fillna(0).to_numpy(float)


y = matrix(train, 'qty', months)
st = matrix(stock, 'qty', months)
pr = stock.groupby(['code', stock.date.dt.to_period('M')]).price.max().unstack().reindex(
    index=codes, columns=months.to_period('M')).fillna(0).to_numpy(float)
smooth = y[:, 0].copy()


def features(date, history, j, level):
    m = date.month
    f = x.copy()
    f['BULAN_ANGKA'] = m
    f['SIN_BLN'] = np.sin(2*np.pi*m/12)
    f['COS_BLN'] = np.cos(2*np.pi*m/12)
    f['IS_RAMADAN_LEBARAN'] = int(m in (range(5, 7) if date.year <= 2019 else
                                      range(4, 6) if date.year <= 2022 else range(3, 5)))
    for k, v in clim.loc[m].items():
        f[k] = v
    for lag in [1, 2, 3, 12]:
        f[f'LAG_{lag}B'] = history[:, -lag]
    for t in [3, 6, 12]:
        f[f'ROLL_MEAN_{t}B'] = history[:, -t:].mean(axis=1)
    f['TREN_3_12'] = (f.ROLL_MEAN_3B / f.ROLL_MEAN_12B.where(f.ROLL_MEAN_12B > 0)).fillna(1)
    f['STOK_MASUK_LAG1'], f['HARGA_BELI_LAG1'] = st[:, j], pr[:, j]
    f['EWMA_3B'] = level
    return f[meta['fitur_model']]


frames, target = [], []
for j in range(1, len(months)):
    if j >= 12:
        frames.append(features(months[j], y[:, :j], j-1, smooth))
        target.append(y[:, j] - smooth)
    smooth = .5 * (smooth + y[:, j])
X = pd.concat(frames, ignore_index=True)
Y = np.concatenate(target)
del frames
test = pd.date_range(cut, periods=12, freq='MS')
base = y[:, -24]
for q in y[:, -23:].T:
    base = .5 * (base + q)


def predict(cols):
    model = CatBoostRegressor(loss_function='MAE', iterations=350, learning_rate=.04, depth=6,
                              l2_leaf_reg=12, cat_features=meta['cat_features'], thread_count=2,
                              random_seed=42, verbose=50, allow_writing_files=False)
    model.fit(X[cols], Y)
    h = y[:, -24:]
    level = base.copy()
    for dt in test:
        row = features(dt, h, -1, level)[cols]
        yp = np.maximum(0, (level + model.predict(row, thread_count=2))*1.025)
        level = .5 * (level + yp)
        h = np.column_stack([h, yp])
    return h[:, -12:]


# Seluruh prediksi dibuat sebelum membaca nilai target tahun uji.
full = predict(meta['fitur_model'])
without = predict([k for k in meta['fitur_model'] if k not in clim.columns])
real = sales[(sales.date >= cut) & (sales.date < '2026-01-01')]
truth = matrix(real, 'qty', test)
assert full.shape == truth.shape == without.shape and len(clim.columns) == 5
out = dict(products=len(codes), new_codes=int((~real.code.isin(codes)).groupby(real.code).any().sum()),
           n=truth.size, training=len(target)*len(codes), actual=float(truth.sum()))
for name, pred in [('CatBoost', full), ('TanpaCuaca', without), ('EWMA', base[:, None]), ('Seasonal', y[:, -12:])]:
    err = truth - pred
    out[name] = dict(MAE=float(abs(err).mean()), RMSE=float(np.sqrt((err**2).mean())),
                     WMAPE=float(100*abs(err).sum()/truth.sum()),
                     per_month=(100*abs(err).sum(0)/truth.sum(0)).tolist())
print(json.dumps(out, indent=2))
args.output.write_text(json.dumps(out, indent=2), encoding='utf8')
