"""Authenticode lewat sertifikat Windows. Tidak membaca atau mengekspor kunci privat."""
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit


def sdk_tool():
    base = Path(os.environ["ProgramFiles(x86)"]) / "Windows Kits/10/bin"
    tools = [p for p in base.glob("*/x64/signtool.exe")
             if re.fullmatch(r"\d+(?:\.\d+){3}", p.parents[1].name)]
    if not tools:
        raise SystemExit("Pasang Windows SDK dengan SignTool x64.")
    return max(tools, key=lambda p: tuple(map(int, p.parents[1].name.split("."))))


def check_cert(thumbprint="", machine=False):
    # Pilih hanya sertifikat Code Signing dengan rantai tepercaya menurut komputer ini.
    script = r"""
$ErrorActionPreference = 'Stop'
$found = $false
foreach ($store in @('CurrentUser','LocalMachine')) {
    $certs = New-Object System.Security.Cryptography.X509Certificates.X509Store("My", $store)
    $certs.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadOnly)
    foreach ($c in $certs.Certificates) {
        $eku = $c.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.37' }
        if ($eku.EnhancedKeyUsages.Value -notcontains '1.3.6.1.5.5.7.3.3') { continue }
        if ($env:AP_CERT -and ($c.Thumbprint -ne $env:AP_CERT -or $store -ne $env:AP_STORE)) { continue }
        $usable = $c.HasPrivateKey -and $c.NotBefore -le (Get-Date) -and $c.NotAfter -gt (Get-Date) -and
                  $c.Issuer -ne $c.Subject -and $c.Verify()
        [pscustomobject]@{Store=$store; Subject=$c.Subject; Thumbprint=$c.Thumbprint; Expires=$c.NotAfter; Usable=$usable} | Format-List
        if ($usable) { $found = $true }
    }
    $certs.Close()
}
if (-not $found) { exit 2 }
"""
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, AP_CERT=thumbprint, AP_STORE="LocalMachine" if machine else "CurrentUser")
    proc = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", script], env=env)
    if proc.returncode == 2:
        raise SystemExit("Belum ada sertifikat Code Signing tepercaya yang siap digunakan.")
    proc.check_returncode()


class Signer:
    def __init__(self, thumbprint, timestamp, machine=False):
        if not re.fullmatch(r"[0-9a-fA-F]{40}", thumbprint):
            raise SystemExit("Thumbprint sertifikat harus 40 digit heksadesimal.")
        url = urlsplit(timestamp or "")
        if url.scheme not in ("http", "https") or not url.hostname or url.username:
            raise SystemExit("Isi --timestamp dengan URL RFC 3161 dari penerbit sertifikat.")
        self.tool = str(sdk_tool())
        self.options = ["/sm"] if machine else []
        self.options += ["/s", "My", "/sha1", thumbprint, "/fd", "SHA256",
                         "/tr", timestamp, "/td", "SHA256"]
        check_cert(thumbprint, machine)

    def __call__(self, path):
        subprocess.run([self.tool, "sign", *self.options, str(path)], check=True)
        subprocess.run([self.tool, "verify", "/pa", "/all", "/tw", "/v", str(path)], check=True)


if __name__ == "__main__":
    print("SignTool:", sdk_tool(), flush=True)
    check_cert()
