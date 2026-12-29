@echo off
setlocal
set "APP=%LOCALAPPDATA%\Programs\ApotekPahalaWin7"
if not exist "%APP%\runtime\python.exe" (
 echo Pasang Apotek Pahala Win7 x86 dahulu dengan akun Windows ini.
 pause
 exit /b 1
)
"%APP%\runtime\python.exe" -B -u "%~dp0periksa_kasir.py"
if errorlevel 1 (
 echo Pemeriksaan belum lulus. Catat pesan di atas dan jangan mulai impor dahulu.
 pause
 exit /b 1
)
pause
