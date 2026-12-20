"""Bundle the installed dependencies with an isolated Windows CPython runtime."""
from pathlib import Path
from importlib.metadata import distribution, PackageNotFoundError
import shutil
import sys

root = Path(__file__).resolve().parents[1]
dst = root/'work'/'app'/'runtime'
shutil.copytree(root/'work'/'embed', dst, dirs_exist_ok=True)
packages = '''fastapi starlette uvicorn h11 anyio sniffio idna click colorama sqlalchemy greenlet
pydantic pydantic-core annotated-types typing-extensions typing-inspection annotated-doc python-multipart
python-dotenv pyjwt httpx httpcore certifi requests charset-normalizer urllib3
pandas numpy scikit-learn scipy joblib threadpoolctl python-dateutil six pytz tzdata
openpyxl et-xmlfile reportlab pillow packaging shiboken6 cloudpickle xlrd narwhals catboost graphviz pyarrow'''.split()

def copy(src, relative):
    target = dst / relative
    target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(src,target)
for name in packages:
    try:
        package=distribution(name)
    except PackageNotFoundError:
        print('unavailable',name)
        continue
    for f in package.files:
        if f.suffix in {'.pyc','.pyi','.lib','.h','.pxd'} or set(f.parts).intersection({'..','__pycache__','tests','test','benchmarks','include'}):
            continue
        if f.locate().is_file():
            copy(f.locate(),f)
import PySide6
qt=Path(PySide6.__file__).parent
for f in qt.rglob('*'):
    if not f.is_file(): continue
    path=f.relative_to(qt)
    if (len(path.parts)==1 and (f.name=='__init__.py' or f.name in ['Qt'+m+'.pyd' for m in ['Core','Gui','Svg','Widgets']] or f.name in ['Qt6'+m+'.dll' for m in ['Core','Gui','Svg','Widgets']] or f.name.startswith(('pyside6.abi','vcruntime','msvcp','concrt')))) or path.as_posix() in ['plugins/platforms/qwindows.dll','plugins/platforms/qoffscreen.dll','plugins/iconengines/qsvgicon.dll','plugins/imageformats/qico.dll','plugins/imageformats/qjpeg.dll','plugins/imageformats/qsvg.dll','plugins/styles/qmodernwindowsstyle.dll'] or path.parts[0]=='lib':
        copy(f,Path('PySide6')/path)
for n in ('PySide6','PySide6_Essentials'):
    for f in distribution(n).files:
        if '.dist-info/' in str(f) and f.name!='RECORD': copy(f.locate(),f)
print('MB',sum(p.stat().st_size for p in dst.rglob('*') if p.is_file())//1000000)

