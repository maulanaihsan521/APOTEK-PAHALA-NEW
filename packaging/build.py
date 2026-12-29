"""Build per-user x64 or x86 Windows Installer with embedded Python, Qt, and API."""
from pathlib import Path
import xml.etree.ElementTree as xml
import hashlib
import re
import shutil
import uuid
import subprocess
import os
import argparse
import tempfile

root=Path(__file__).resolve().parents[1]
os.chdir(root)
stage=root/'work'/'app'
release=root/'rilis'
release.mkdir(exist_ok=True)



def app_version(part):
    config = (root / part / 'app/core/config.py').read_text(encoding='utf-8-sig')
    match = re.search(r'''^APP_VERSION\s*=\s*["'](\d+\.\d+\.\d+)["']\s*$''', config, re.MULTILINE)
    if not match:
        raise ValueError(f'Nomor versi {part} tidak valid.')
    return match[1]


version = app_version('desktop')
if app_version('backend') != version:
    raise ValueError('Versi desktop dan layanan harus sama sebelum membuat pemasang.')
parser = argparse.ArgumentParser()
parser.add_argument("--sign", metavar="THUMBPRINT")
parser.add_argument("--timestamp", metavar="URL")
parser.add_argument("--machine", action="store_true")
edition = parser.add_mutually_exclusive_group()
edition.add_argument("--win7", action="store_true", help="Paket x86 privat, dengan model lokal")
edition.add_argument("--win7-public", action="store_true", help="Paket GitHub x86 tanpa model privat")
args = parser.parse_args()
args.win7 = args.win7 or args.win7_public
arch = 'x86' if args.win7 else 'x64'
if args.win7:
    stage = root / "work/win7/package"
    release = root / "work/win7" / ("public" if args.win7_public else "output")
    release.mkdir(exist_ok=True)

signer = None
if args.sign is not None:
    from sign_windows import Signer
    signer = Signer(args.sign, args.timestamp, args.machine)
    final_dir = release / "signed" / version
    if final_dir.exists():
        raise SystemExit(f"Folder rilis sudah ada: {final_dir}")
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    scratch = tempfile.TemporaryDirectory(dir=final_dir.parent)
    release = Path(scratch.name) / "output"
    release.mkdir()
elif args.timestamp is not None or args.machine:
    parser.error("Opsi ini memerlukan --sign.")

info = root / 'work/LauncherVersion.cs'
info.write_text(
    f'[assembly: System.Reflection.AssemblyVersion("{version}.0")]\n'
    f'[assembly: System.Reflection.AssemblyFileVersion("{version}.0")]\n',
    encoding='utf8')

if args.win7:
    from win7 import prepare
    stage = prepare(public=args.win7_public)
else:
    for part in ['backend/app','desktop/app','mobile-web/dist']:
        shutil.copytree(part,stage/part,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    for file in ['backend/run.py','desktop/run.py','bootstrap.py']:
        shutil.copy2(file,stage/file)
assert (stage/'runtime/pythonw.exe').is_file()
compiler = Path(os.environ['SystemRoot']) / 'Microsoft.NET' / ('Framework/v3.5/csc.exe' if args.win7 else 'Framework64/v4.0.30319/csc.exe')
subprocess.run([str(compiler),'/nologo','/target:winexe',f'/platform:{arch}',r'/win32icon:packaging\apotek-pahala.ico',f'/out:{stage / "ApotekPahala.exe"}',r'packaging\Launcher.cs',str(info)],check=True)
if signer:
    signer(stage / 'ApotekPahala.exe')
os.chdir('work')
def uid(s):return 'x'+hashlib.sha1(s.encode()).hexdigest()[:24]
def add(parent,tag,**attrs):
    return xml.SubElement(parent,tag,attrs)
doc=xml.Element('Wix',xmlns='http://schemas.microsoft.com/wix/2006/wi')
name='Apotek Pahala Win7 x86' if args.win7 else 'Apotek Pahala Desktop'
appdir = 'ApotekPahalaWin7' if args.win7 else 'ApotekPahalaDesktop'
family='7FB0C176-6B9B-42E9-9596-FF0C580C61B4' if args.win7 else '3B331C70-756D-4433-AC58-3A82EFB83B2E'
if args.win7_public:
    name = 'Apotek Pahala Win7 x86 Publik'
    appdir = 'ApotekPahalaWin7Public'
    family = '08664406-3678-446B-BC05-6C5B7645A119'
prod=add(doc,'Product',Id='*',Name=name,Language='1033',Version=version,Manufacturer='Tim Capstone Apotek Pahala',UpgradeCode=family)
add(prod,'Package',InstallerVersion='500',Compressed='yes',InstallScope='perUser',InstallPrivileges='limited',Platform=arch)
add(prod,'MajorUpgrade',AllowSameVersionUpgrades='yes',DowngradeErrorMessage='Versi lebih baru sudah terpasang.')
add(prod,'MediaTemplate',EmbedCab='yes',CompressionLevel='low')
add(prod,'Icon',Id='apotek.ico',SourceFile=str(stage/'ApotekPahala.exe'))
add(prod,'Property',Id='ARPPRODUCTICON',Value='apotek.ico')
if args.win7:
    add(prod,'Condition',Message='Memerlukan Windows 7 SP1 atau lebih baru.').text='Installed OR (VersionNT = 601 AND ServicePackLevel >= 1) OR VersionNT > 601'
else:
    add(prod,'Condition',Message='Gunakan Windows 10 atau 11 versi x64.').text='Installed OR (VersionNT64 AND VersionNT >= 603)'
target=add(prod,'Directory',Id='TARGETDIR',Name='SourceDir')
menu=add(target,'Directory',Id='ProgramMenuFolder')
desktop=add(target,'Directory',Id='DesktopFolder')
local=add(target,'Directory',Id='LocalAppDataFolder')
program=add(local,'Directory',Id='Apps',Name='Programs')
dest=add(program,'Directory',Id='INSTALLDIR',Name=appdir)
feature=add(prod,'Feature',Id='Main',Title=name,Level='1')
def component(directory,rel):
    tag=uid('comp'+rel)
    cmp=add(directory,'Component',Id=tag,Guid=str(uuid.uuid5(uuid.UUID(family),rel)),Win64='no' if args.win7 else 'yes')
    add(cmp,'RegistryValue',Root='HKCU',Key=rf'Software\{appdir}\Components',Name=tag,Type='integer',Value='1',KeyPath='yes')
    add(feature,'ComponentRef',Id=tag)
    return cmp
def tree(directory,base):
    rel=base.relative_to(stage).as_posix()
    cmp=component(directory,rel)
    add(cmp,'RemoveFolder',Id=uid('rm'+rel),On='uninstall')
    for f in sorted(base.iterdir()):
        key=uid(f.relative_to(stage).as_posix())
        if f.name in ('__pycache__','.pytest_cache') or f.suffix in ('.whl','.pyc'):continue
        if f.is_dir():
            tree(add(directory,'Directory',Id=key,Name=f.name),f)
        else:
            assert f.suffix.lower() not in {'.db','.ini','.env','.key','.log','.csv'} or 'runtime' in f.parts,f
            add(cmp,'File',Id=key,Source=str(f.relative_to(Path.cwd())),Name=f.name)
tree(dest,stage)
for loc in (menu,desktop):
    key=loc.attrib['Id']
    cmp=component(loc,key)
    add(cmp,'Shortcut',Id=key+'Link',Name=name,Target=r'[INSTALLDIR]ApotekPahala.exe',WorkingDirectory='INSTALLDIR',Icon='apotek.ico')
xml.ElementTree(doc).write('install.wxs',encoding='utf-8',xml_declaration=True)
subprocess.run([r'wix\candle.exe','-nologo','-arch',arch,'install.wxs'],check=True)
subprocess.run([r'wix\light.exe','-nologo','-sval','-spdb','-out',str(release/f'ApotekPahala-{version}-{arch}.msi'),'install.wixobj'],check=True)


if signer:
    from build_setup import build
    msi = release / f"ApotekPahala-{version}-{arch}.msi"
    signer(msi)
    build(msi, signer=signer)
    release.rename(final_dir)
    scratch.cleanup()
    print("Rilis bertanda tangan:", final_dir)
