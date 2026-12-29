"""Bangun satu EXE memakai MSI x64 atau x86 dan logo aplikasi yang sudah ada."""
from pathlib import Path
from hashlib import sha256
import os
import re
import subprocess
import sys
import tempfile


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build(msi, signer=None):
    root = Path(__file__).resolve().parents[1]
    match = re.fullmatch(r"ApotekPahala-(\d+\.\d+\.\d+)-(x64|x86)\.msi",msi.name)
    if not match:
        raise ValueError("Pilih MSI ApotekPahala x64 atau x86 dengan nomor versi.")
    version, arch = match.groups()
    release = msi.parent
    dest = release / f"ApotekPahala-Setup-{version}-{arch}.exe"
    checksum = digest(msi)
    manifest = release/"SHA256.txt"
    lines = manifest.read_text(encoding="utf8").splitlines() if manifest.exists() else []
    for line in lines:
        if line.endswith("  "+msi.name) and line.split()[0].lower()!=checksum:
            raise ValueError("Checksum MSI berbeda dari SHA256.txt. Periksa berkas sumber.")
    compiler = Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if arch == 'x86':
        compiler = Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework/v3.5/csc.exe"
    with tempfile.TemporaryDirectory(dir=release) as temp:
        stage = Path(temp)
        output = stage/dest.name
        info = stage/"Package.cs"
        info.write_text(
            f'[assembly: System.Reflection.AssemblyVersion("{version}.0")]\n'
            f'[assembly: System.Reflection.AssemblyFileVersion("{version}.0")]\n'
            f'internal static class Package {{ public const string Version="{version}"; '
            f'public const string Sha256="{checksum}"; }}',encoding="utf8")
        setup = root / "packaging/Setup.cs"
        if arch == "x86":
            source = setup.read_text(encoding="utf8").replace("Windows 64-bit", "Windows 7 SP1 x86").replace("-x64.msi", "-x86.msi")
            source = source.replace("input.CopyTo(output);", """{
                    byte[] chunk = new byte[65536];
                    int length;
                    while ((length = input.Read(chunk, 0, chunk.Length)) != 0)
                        output.Write(chunk, 0, length);
                }""")
            setup = stage / "Setup.cs"
            setup.write_text(source, encoding="utf8")
        subprocess.run([str(compiler),"/nologo","/target:winexe",f"/platform:{arch}","/optimize+",
                        "/codepage:65001",f"/out:{output}",r"/win32icon:packaging\apotek-pahala.ico",
                        f"/resource:{msi},Package.msi",r"/resource:desktop\app\assets\logo.png,Logo.png",
                        str(info),str(setup)],cwd=root,check=True)
        if signer:
            signer(output)
        subprocess.run([str(output),"--verify"],check=True,timeout=120)
        output.replace(dest)
    lines=[line for line in lines if not line.endswith(("  "+msi.name,"  "+dest.name))]
    lines.extend([checksum+"  "+msi.name,digest(dest)+"  "+dest.name])
    manifest.write_text("\n".join(lines)+"\n",encoding="utf8")
    print(dest, dest.stat().st_size, "bytes")


if __name__=="__main__":
    build(Path(sys.argv[1]).resolve(strict=True))
