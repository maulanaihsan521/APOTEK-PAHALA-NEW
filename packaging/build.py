"""Build per-user x64 Windows Installer with embedded Python, Qt, and API."""
from pathlib import Path
import xml.etree.ElementTree as xml
import hashlib
import re
import shutil
import uuid
import subprocess
import os

root=Path(__file__).resolve().parents[1]
os.chdir(root)
stage=root/'work'/'app'
release=root/'rilis'
release.mkdir(exist_ok=True)
assert (stage/'runtime/pythonw.exe').is_file()


def app_version(part):
    config = (root / part / 'app/core/config.py').read_text(encoding='utf-8-sig')
    match = re.search(r'''^APP_VERSION\s*=\s*["'](\d+\.\d+\.\d+)["']\s*$''', config, re.MULTILINE)
    if not match:
        raise ValueError(f'Nomor versi {part} tidak valid.')
    return match[1]


version = app_version('desktop')
if app_version('backend') != version:
    raise ValueError('Versi desktop dan layanan harus sama sebelum membuat pemasang.')
info = root / 'work/LauncherVersion.cs'
info.write_text(
    f'[assembly: System.Reflection.AssemblyVersion("{version}.0")]\n'
    f'[assembly: System.Reflection.AssemblyFileVersion("{version}.0")]\n',
    encoding='utf8')

for part in ['backend/app','desktop/app','mobile-web/dist']:
    shutil.copytree(part,stage/part,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
for file in ['backend/run.py','desktop/run.py','bootstrap.py']:
    shutil.copy2(file,stage/file)
subprocess.run([r'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe','/nologo','/target:winexe','/platform:x64',r'/win32icon:packaging\apotek-pahala.ico',r'/out:work\app\ApotekPahala.exe',r'packaging\Launcher.cs',str(info)],check=True)
os.chdir('work')
def uid(s):return 'x'+hashlib.sha1(s.encode()).hexdigest()[:24]
def add(parent,tag,**attrs):
    return xml.SubElement(parent,tag,attrs)
doc=xml.Element('Wix',xmlns='http://schemas.microsoft.com/wix/2006/wi')
name='Apotek Pahala Desktop'
family='3B331C70-756D-4433-AC58-3A82EFB83B2E'
prod=add(doc,'Product',Id='*',Name=name,Language='1033',Version=version,Manufacturer='Tim Capstone Apotek Pahala',UpgradeCode=family)
add(prod,'Package',InstallerVersion='500',Compressed='yes',InstallScope='perUser',InstallPrivileges='limited',Platform='x64')
add(prod,'MajorUpgrade',AllowSameVersionUpgrades='yes',DowngradeErrorMessage='Versi lebih baru sudah terpasang.')
add(prod,'MediaTemplate',EmbedCab='yes',CompressionLevel='low')
add(prod,'Icon',Id='apotek.ico',SourceFile='app/ApotekPahala.exe')
add(prod,'Property',Id='ARPPRODUCTICON',Value='apotek.ico')
add(prod,'Condition',Message='Gunakan Windows 10 atau 11 versi x64.').text='Installed OR (VersionNT64 AND VersionNT >= 603)'
target=add(prod,'Directory',Id='TARGETDIR',Name='SourceDir')
menu=add(target,'Directory',Id='ProgramMenuFolder')
desktop=add(target,'Directory',Id='DesktopFolder')
local=add(target,'Directory',Id='LocalAppDataFolder')
program=add(local,'Directory',Id='Apps',Name='Programs')
dest=add(program,'Directory',Id='INSTALLDIR',Name='ApotekPahalaDesktop')
feature=add(prod,'Feature',Id='Main',Title=name,Level='1')
def component(directory,rel):
    tag=uid('comp'+rel)
    cmp=add(directory,'Component',Id=tag,Guid=str(uuid.uuid5(uuid.UUID(family),rel)),Win64='yes')
    add(cmp,'RegistryValue',Root='HKCU',Key=r'Software\ApotekPahalaDesktop\Components',Name=tag,Type='integer',Value='1',KeyPath='yes')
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
subprocess.run([r'wix\candle.exe','-nologo','-arch','x64','install.wxs'],check=True)
subprocess.run([r'wix\light.exe','-nologo','-sval','-spdb','-out',str(release/f'ApotekPahala-{version}-x64.msi'),'install.wixobj'],check=True)

