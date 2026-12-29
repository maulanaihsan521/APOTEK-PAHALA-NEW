"""Siapkan salinan aplikasi x86 untuk CPython 3.8 dan Qt 5 tanpa mengubah kode x64."""
import ast
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / 'work/win7/app'


class Typing38(ast.NodeTransformer):
    def visit_BinOp(self, node):
        if isinstance(node.op, ast.BitOr):
            return ast.Subscript(ast.Attribute(ast.Name('_t'), 'Union'), ast.Tuple([self.visit(node.left),self.visit(node.right)]))
        return self.generic_visit(node)

    def visit_Subscript(self, node):
        names = {'list', 'dict', 'set', 'tuple', 'frozenset', 'type'}
        if isinstance(node.value, ast.Name) and node.value.id in names:
            node.value = ast.Attribute(ast.Name('_t'), node.value.id.capitalize())
        return self.generic_visit(node)


def translate(text):
    text = text.replace('PySide6','PySide2').replace('from PySide2.QtGui import QCloseEvent, QIcon, QShortcut, QKeySequence','from PySide2.QtWidgets import QShortcut\nfrom PySide2.QtGui import QCloseEvent, QIcon, QKeySequence')
    text = text.replace('.exec(','.exec_(').replace('event.position()', 'event.localPos()').replace('event.globalPosition().toPoint()', 'event.globalPos()')
    text = text.replace('if app is not None:\n            hint = app.styleHints().colorScheme()', 'if app is not None and hasattr(app.styleHints(), "colorScheme"):\n            hint = app.styleHints().colorScheme()')
    text = text.replace('asyncio.to_thread(sync)','asyncio.get_running_loop().run_in_executor(None, sync)')
    text = text.replace('DB_PATH.is_relative_to(ROOT_DIR)','ROOT_DIR in DB_PATH.parents').replace('not p.resolve().is_relative_to(root)','root not in p.resolve().parents')
    text = text.replace('max_threads: int = 6','max_threads: int = 2').replace('max_threads=6','max_threads=2')
    text = text.replace('    if selected():\n        os.environ["APOTEK_BMKG_AUTO"] = "0"', '')
    text = text.replace('time.monotonic() + 30', 'time.monotonic() + 100')
    text = text.replace('ApotekPahalaDesktop','ApotekPahalaWin7').replace('18464','18467')
    text = text.replace('APOTEK_HOST="127.0.0.1"', 'NUMEXPR_NUM_THREADS="1", MKL_NUM_THREADS="1", OPENBLAS_CORETYPE="Core2", APOTEK_HOST="127.0.0.1"')
    text = text.replace('n_jobs=-1','n_jobs=1')
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.AnnAssign, ast.arg)) and node.annotation:
            node.annotation = Typing38().visit(node.annotation)
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.returns:
            node.returns = Typing38().visit(node.returns)
    pos = 1 if ast.get_docstring(tree) is not None else 0
    while pos<len(tree.body) and isinstance(tree.body[pos],ast.ImportFrom) and tree.body[pos].module=='__future__':
        pos += 1
    tree.body.insert(pos,ast.parse('import typing as _t').body[0])
    return ast.unparse(tree)+'\n'



def adapt(rel, text):
    if rel.endswith('ml/features.py'):
        # pandas 1.5 mengekspor UInt32 sebagai object tanpa tipe eksplisit.
        text = text.replace('.week.to_numpy()', '.week.to_numpy(dtype=int)')
        # Python 3.8 mengembalikan tuple biasa untuk tanggal tunggal.
        text = text.replace('target.isocalendar().week', 'target.isocalendar()[1]')
    if rel.endswith('ml/trainer.py'):
        text = text.replace('n_jobs=int(config.get("n_jobs", -1))', 'n_jobs=1')
    if rel.endswith('backend/app/core/config.py'):
        text = text.replace('"n_jobs": 2', '"n_jobs": 1')
    if rel.endswith('pages/settings.py'):
        text = text.replace('self.model_jobs.addItem(label, value)', 'if value == 1: self.model_jobs.addItem(label, value)')
    if rel.endswith('bootstrap.py'):
        a = text.index('    data = QPushButton("Pilih folder data capstone')
        b = text.index('    start = QPushButton(', a)
        text = text[:a] + '''    message("Edisi 32-bit untuk komputer kasir. Setelah masuk, buka Analisis AI dan pilih folder Data Penjualan Perhari.")
    error = message("")
    error.setStyleSheet("color:#CE4444;")
''' + text[b:]
        a = text.index('            if selected:')
        b = text.index('            os.environ["APOTEK_ADMIN_PASSWORD"]', a)
        text = text[:a] + text[b:]
    if rel.endswith('daily_fit.py'):
        text = text.replace('from catboost import CatBoostRegressor, Pool', 'from app.core.fixed_model import FixedModel')
        a = text.index("    from sklearn.cluster")
        b = text.index("    za = np.load",a)
        text = text[:a] + text[b:]
        a = text.index("        X = StandardScaler()")
        b = text.index("        return live,",a)
        text = text[:a] + '''        mean, scale, centers = model.module.kmeans
        X = (np.log1p(np.stack([adi, cv, rate], axis=1)) - mean) / scale
        cluster = ((X[:, None, :] - centers)**2).sum(axis=-1).argmin(axis=1)
''' + text[b:]
        a = text.index("    frames = []")
        b = text.index("    h = Y[:, -24:]", a)
        text = text[:a] + '''    model = FixedModel(year)
    sample_count = model.module.training_count
    features_names = model.module.feature_names
''' + text[b:]
        text = text.replace('        assert np.array_equal(l, known)', '        assert list(df.columns) == features_names and np.array_equal(l, known)')
    if rel.endswith('pages/procurement.py'):
        a = text.index('    if getattr(parent, "is_admin"', text.index('def source_selector('))
        b = text.index('    return box', a)
        text = text[:a] + '    box.setToolTip("Edisi x86 memakai prediksi mingguan tersimpan untuk pengadaan.")\n' + text[b:]
    if rel.endswith('ml/purchasing.py'):
        text = text.replace('    start = date.today() + timedelta(days=1)', '    raise ValueError("Gunakan prediksi mingguan tersimpan pada edisi x86.")')
    if rel.endswith('monthly_panel.py'):
        text = text.replace('self.choose.setVisible(not entry)', 'self.choose.hide()').replace('line.addWidget(self.choose)', 'self.choose.hide()')
        text = text.replace('Melatih dan menguji CatBoost dari arsip harian.', 'Menghitung proyeksi dengan CatBoost terlatih dari data harian.')
        text = text.replace('Pilih paket_pengolahan_model.zip untuk menghitung proyeksi. Hasil tersimpan di profil lokal.', 'Pilih folder Data Penjualan Perhari di Ringkasan → Analisis AI untuk menghitung proyeksi.')
    if rel.endswith('dashboard.py'):
        text = text.replace('Buka paket model final untuk memulai.', 'Pilih folder Data Penjualan Perhari.')
        text = text.replace('        for text, icon_name, route, shortcut in [','        self.body.addLayout(quick)\n        quick = QHBoxLayout()\n        for text, icon_name, route, shortcut in [')
        text = text.replace('self.chart.setMinimumWidth(380)', 'self.chart.setMinimumWidth(300)').replace('min_width=207','min_width=180')
    if rel.endswith('components/layout.py'):
        text = text.replace('self.setFixedWidth(234)','self.setFixedWidth(202)').replace('Rekomendasi Pengadaan', 'Pengadaan').replace('self.subtitle.setObjectName("PageSubtitle")','self.subtitle.setObjectName("PageSubtitle")\n        self.subtitle.setWordWrap(True)')
    if rel.endswith('desktop/app/main.py'):
        text = text.replace('self.setMinimumSize(1024, 610)','self.setMinimumSize(940, 590)')
    return text.replace('melatih CatBoost','menghitung proyeksi CatBoost terlatih').replace('latih ulang CatBoost','hitung ulang proyeksi CatBoost')


def include_models(STAGE=STAGE):
    import json
    dest = STAGE / 'desktop/app/core'
    shutil.copy2(ROOT/'packaging/fixed_model.py', dest/'fixed_model.py')
    for year in (2025, 2026):
        folder = ROOT / 'work/win7/private'
        meta = json.loads((folder / f'model_{year}.json').read_text('utf-8'))
        src = (folder / f'model{year}.py').read_text('utf-8')
        src = src[:src.index('    # Extract and sum values from trees')]
        src = src.replace('def apply_catboost_model_multi(', 'def bins(')
        src += f"    return binary_features\ntraining_count = {meta['sample_count']}\nfeature_names = {meta['features']!r}\n"
        params = json.loads((folder / f'kmeans{year}.json').read_text('utf-8'))
        src += f"kmeans = {params!r}\n"
        (dest / f'model{year}.py').write_text(src,encoding='utf8')

def public_source(rel, text):
    """Profil terpisah. Edisi publik hanya membaca hasil bulanan dalam cadangan."""
    text = text.replace("ApotekPahalaDesktop", "ApotekPahalaWin7Public").replace("18464", "18468")
    notice = "Edisi publik x86 menggunakan prediksi mingguan. Proyeksi bulanan dapat dibaca dari cadangan yang berisi hasil CatBoost."
    if rel.endswith('monthly_panel.py'):
        text = text.replace("line.addWidget(self.recalc)", "self.recalc.hide()")
        for method, following in [('recalculate', 'set_source'), ('import_file', 'failed')]:
            start = text.index('    def ' + method + '(')
            end = text.index('    def ' + following + '(', start)
            text = text[:text.index('\n', start)] + f'\n        self.notice.show_message("{notice}", "info")\n\n' + text[end:]
        start = text.index("            stamp = monthly.location().stat()")
        end = text.index("    def select(", start)
        text = text[:start] + f"""            self.set_source(None)
            self.notice.show_message("{notice}", "info")
        except (OSError, ValueError, KeyError, TypeError):
            self.results.hide()
            self.notice.show_message("Proyeksi tidak dapat dibaca. Periksa cadangan.", "warning")

""" + text[end:]
        text = text.replace('"Data Penjualan Perhari · " + daily_source.REDO', repr(notice))
    if rel.endswith('pages/prediction.py'):
        text = text.replace('"monthly" if daily.selected() or location().exists() else "weekly"', '"weekly"')
        text = text.replace('if current and self.mode.value() != "monthly":', 'if current and current.path.is_file() and self.mode.value() != "monthly":')
        text = text.replace('Bulanan · CatBoost 2026', 'Bulanan · tersimpan')
    if rel.endswith('pages/dashboard.py'):
        text = text.replace("Buka proyeksi untuk menghitung proyeksi CatBoost terlatih hanya dari unggahan ini.", "Buka Analisis AI untuk prediksi mingguan.")
        text = text.replace("Proyeksi bulanan 2026 · Pilih folder Data Penjualan Perhari.", "Buka Analisis AI dan pilih folder Data Penjualan Perhari.")
        text = text.replace("Buka proyeksi  →", "Hasil bulanan  →")
    if rel.endswith('core/daily.py'):
        start = text.index('def recalculate(')
        end = text.index('\ndef ', start+1)
        text = text[:text.index('\n', start)] + f'\n    raise ValueError("{notice}")\n\n' + text[end:]
    return text


def stage(STAGE=STAGE, public=False):
    for rel in ('backend/app','desktop/app','mobile-web/dist'):
        shutil.copytree(ROOT/rel,STAGE/rel,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    for rel in ('backend/run.py','desktop/run.py','bootstrap.py'):
        shutil.copy2(ROOT/rel,STAGE/rel)
    for folder in ('desktop','backend','bootstrap.py'):
        base=STAGE/folder
        for p in [base] if base.is_file() else base.rglob('*.py'):
            text = adapt(p.as_posix(), p.read_text('utf-8-sig'))
            if public:
                text = public_source(p.as_posix(), text)
            p.write_text(translate(text), encoding='utf-8')


if __name__=='__main__':
    stage()
    include_models()


def prepare(public=False):
    """Bangun pohon MSI bersih tanpa profil pengujian, data, atau alat pengembangan."""
    import tempfile
    import os
    out = Path(tempfile.mkdtemp(prefix='stage-', dir=STAGE.parent))
    stage(out, public=public)
    if public:
        startup = (out / 'bootstrap.py').read_text('utf8')
        if 'ApotekPahalaWin7Public' not in startup or '127.0.0.1:18468' not in startup:
            raise RuntimeError("Profil x86 publik belum terpisah.")
    if not public:
        include_models(out)
    elif any(p.name in {'model2025.py', 'model2026.py', 'fixed_model.py'} or
             p.suffix.lower() in {'.cbm','.npz','.sqlite','.sqlite3','.db','.dbf','.csv','.key','.pem','.pfx','.env'}
             for p in out.rglob('*') if p.is_file()):
        raise ValueError("Komponen privat terdeteksi dalam paket publik.")
    for f in (STAGE / 'runtime').rglob('*'):
        if not f.is_file():
            continue
        p = f.relative_to(STAGE)
        if set(p.parts) & {'__pycache__','tests','test','benchmarks','include','Scripts'}:
            continue
        if f.suffix.lower() in {'.pyc','.lib','.pdb','.pxd','.h','.pyi','.db','.sqlite3','.key','.env','.log','.whl'}:
            continue
        if 'shiboken2' in p.parts and (f.name in {'vcamp140.dll','vccorlib140.dll','ucrtbase.dll'} or 'docs' in p.parts):
            continue
        if 'PySide2' in p.parts:
            qt = p.as_posix().split('/PySide2/')[1]
            if not re.fullmatch(r'__init__\.py|_git_pyside_version\.py|Qt(Core|Widgets|Gui|Svg)\.pyd|Qt5(Core|Widgets|Gui|Svg|Network|Qml)\.dll|(pyside2\.abi3|msvcp140\w*|vcruntime140\w*|concrt140)\.dll|plugins/(platforms/qwindows|iconengines/qsvgicon|imageformats/q(ico|jpeg|svg)|styles/qwindowsvistastyle)\.dll',qt):
                continue
        target=out/p
        target.parent.mkdir(parents=True,exist_ok=True)
        os.link(f,target)
    # Sediakan UCRT serta dependensi SciPy dan OpenMP juga untuk proses tanpa Qt.
    runtime = out / 'runtime'
    sdk = Path(os.environ['ProgramFiles(x86)']) / 'Windows Kits/10/Redist/ucrt/DLLs/x86'
    if not (sdk / 'ucrtbase.dll').exists() or not list(sdk.glob('api-ms-win-crt-*.dll')):
        raise FileNotFoundError("Pasang Windows SDK dengan UCRT x86.")
    for src in sdk.glob('*.dll'):
        shutil.copy2(src, runtime / src.name)
    for name in ('msvcp140.dll', 'msvcp140_1.dll', 'concrt140.dll', 'vcomp140.dll'):
        shutil.copy2(runtime / 'Lib/site-packages/shiboken2' / name, runtime / name)
    return out
