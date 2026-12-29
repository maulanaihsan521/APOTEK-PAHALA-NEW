<p align="center">
  <img src="desktop/app/assets/logo.png" width="92" alt="Logo Apotek Pahala">
</p>

# Apotek Pahala Desktop

**Versi 2.1.4** · Proyek Capstone Sistem Informasi, Universitas Telkom

| Sistem operasi | Installer | Fitur prediksi |
| --- | --- | --- |
| Windows 10 dan 11 64-bit | [Unduh EXE x64](https://github.com/maulanaihsan521/APOTEK-PAHALA-NEW/releases/download/v2.1.4/ApotekPahala-Setup-2.1.4-x64.exe) | Mingguan dan perhitungan bulanan CatBoost lokal |
| Windows 7 SP1 32-bit | [Unduh EXE x86 publik](https://github.com/maulanaihsan521/APOTEK-PAHALA-NEW/releases/download/v2.1.4/ApotekPahala-Setup-2.1.4-x86.exe) | Mingguan lokal dan pembacaan hasil bulanan tersimpan |

[Catatan rilis](https://github.com/maulanaihsan521/APOTEK-PAHALA-NEW/releases/tag/v2.1.4) · [SHA-256 kedua installer](https://github.com/maulanaihsan521/APOTEK-PAHALA-NEW/releases/download/v2.1.4/SHA256.txt) · [Panduan Windows](packaging/PANDUAN_WINDOWS.md)

**Windows 7 masih dalam tahap uji.** Proses x86 diuji di Windows x64 yang lebih baru. Pemasangan pada Windows 7 SP1 fisik belum diverifikasi. Edisi publik memakai profil tersendiri dan tidak membawa data atau model terlatih milik apotek. Untuk menghitung ulang proyeksi bulanan gunakan x64 atau edisi internal yang dilengkapi model.

Apotek Pahala membantu pengelola apotek memeriksa penjualan bersih tiap obat dan memperkirakan permintaan untuk perencanaan stok. Pilih folder kasir sekali, lalu buka kembali hasilnya dari **Ringkasan**. Aplikasi menyimpan riwayat di komputer pengguna dan dapat mengolah penjualan tanpa koneksi internet.

[Panduan penggunaan](Panduan_Analisis_AI.md) · [Metode dan evaluasi](MODEL_BULANAN.md) · [Jalankan dari kode sumber](#jalankan-dari-kode-sumber)

## Pembaruan 2.1.4

- Unggah kembali **Data Penjualan Perhari** setelah mengoreksi data. Sinkronisasi memperbarui total KZ per obat dan tanggal yang ada dalam unggahan, termasuk retur bersih nol. Transaksi manual dan kombinasi obat serta tanggal yang tidak disertakan tetap tersimpan.
- Pilih **Sinkronkan data** untuk memproses ulang folder harian terbaru. **Detail DBF** memperbarui stok secara terpisah. Ringkasan menampilkan waktu sinkronisasi terakhir dan jumlah koreksi.
- **Pengaturan → Database** membuat paket ZIP jika ada arsip unggahan. Paket ini berisi database, riwayat, berkas sumber dan hasil proyeksi harian. Restore ZIP mengganti ketiganya. Restore berkas .db hanya mengganti database operasional. Batas pemulihan bawaan 1 GiB juga berlaku pada isi ZIP setelah diekstrak. Simpan cadangan di lokasi privat.
- Untuk menyimpan konfigurasi perangkat dan paket model lama, salin seluruh profil setelah aplikasi ditutup.

## Instal di Windows

1. Unduh satu installer yang sesuai dengan sistem operasi dari tabel di atas. Python sudah disertakan. Untuk Windows 7 SP1, pastikan komponen .NET Framework 3.5.1 aktif.
2. Jika memperbarui versi lama, tutup aplikasi dan [cadangkan profil](#penyimpanan-dan-cadangan).
3. Jalankan installer, klik **Pasang**, lalu buka **Apotek Pahala Desktop** atau **Apotek Pahala Win7 x86 Publik** dari menu Start. Pada profil baru, buat kata sandi admin.

Installer belum ditandatangani secara digital. Windows dapat menampilkan peringatan penerbit tidak dikenal. Untuk memeriksa berkas, jalankan perintah berikut di PowerShell dari folder unduhan. Cocokkan hasilnya dengan [SHA256.txt](https://github.com/maulanaihsan521/APOTEK-PAHALA-NEW/releases/download/v2.1.4/SHA256.txt) sebelum memasang aplikasi.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath '.\ApotekPahala-Setup-2.1.4-x64.exe'
```

Di Windows 7 buka Command Prompt pada folder unduhan dan jalankan perintah berikut.

```bat
certutil -hashfile ApotekPahala-Setup-2.1.4-x86.exe SHA256
```

## Apa yang bisa diperiksa?

| Pertanyaan | Fitur | Hasil |
| --- | --- | --- |
| Berapa banyak barang yang terjual? | Ringkasan | Penjualan setelah retur, tren mingguan, dan periode transaksi yang dipilih. |
| Barang mana yang memiliki cukup riwayat untuk diprediksi? | Analisis AI | Simulasi empat pekan dengan Extra Trees untuk kode yang memenuhi syarat. |
| Bagaimana permintaan tiap bulan dibandingkan dengan tahun sebelumnya? | Proyeksi bulanan | Perbandingan aktual 2025 dengan proyeksi 2026 per kode, kelompok perputaran, dan pola penjualan. |
| Angka mana yang perlu ditinjau lebih lanjut? | Pencarian dan ekspor CSV | Daftar barang sesuai filter kode, nama, kelompok, atau bulan untuk diperiksa bersama pengelola. |
| Bagaimana melihat unggahan di menu operasional? | Sinkronisasi unggahan (otomatis atau tombol **Sinkronkan data**) | Penjualan, stok, cuaca, dan draf pengadaan awal dari unggahan muncul di Penjualan, Stok, Cuaca, Pengadaan, dan Laporan. |
| Bagaimana mengulang input dari data kosong? | **Pengaturan → Database → Reset Semua Data** | Data operasional dan riwayat unggahan dikosongkan setelah konfirmasi dengan backup otomatis; akun admin tetap tersimpan. |

## Mulai dari folder kasir

1. Masuk sebagai admin. Dari **Ringkasan**, buka **Analisis AI → Pilih folder** dan pilih satu folder bernama `Data Penjualan Perhari`. Aplikasi membaca berkas KZ berstruktur DBF di dalam folder dan subfoldernya.
2. Setelah pengolahan selesai, periksa jumlah kode, catatan duplikat, dan tanggal transaksi terakhir. Aplikasi menyimpan salinan berkas yang dipakai beserta hasil analisis, lalu menyalin penjualan dan stok terkait ke menu operasional di latar belakang. Tunggu pemberitahuan sinkronisasi selesai sebelum memeriksa menu **Data Penjualan**, **Manajemen Stok**, atau **Laporan**.
3. Kembali ke **Ringkasan**. Pada **Sumber ringkasan**, pilih unggahan yang ingin diperiksa. Jika ada beberapa unggahan bernama sama, gunakan waktu unggah untuk membedakannya.
4. Pada Windows 7 x86 publik, lihat prediksi mingguan di **Analisis AI**. Langkah proyeksi bulanan berikut berlaku untuk x64. Klik **Buka proyeksi**. Saat pertama kali dibuka, aplikasi menghitung hasil yang belum tersedia. Pada kunjungan berikutnya, aplikasi memuat hasil yang sesuai dengan unggahan aktif.
5. Cari satu kode barang dan pilih bulan untuk membandingkan dua tahun. Gunakan **Ekspor CSV** untuk menyimpan tampilan sesuai filter.

**Jika isi folder berubah**, gunakan **Pilih folder** kembali. Tombol **Hitung ulang** memakai salinan yang sudah tersimpan. Aplikasi membatasi unggahan harian ke satu sumber sehingga **Tambah file** tidak dapat digunakan untuk mencampur arsip.

## Cara membaca prakiraan

Analisis penjualan harian hanya memakai transaksi dari folder yang dipilih. Fitur stok, pengadaan, impor operasional, informasi cuaca BMKG, dan dukungan paket model lama tersedia secara terpisah. Data dari fitur tersebut tidak masuk ke perhitungan proyeksi KZ.

- **Empat pekan.** Extra Trees memakai hingga 104 pekan lengkap. Kode perlu memiliki riwayat minimal 16 pekan, penjualan positif pada sedikitnya 6 dari 16 pekan terakhir, dan aktivitas dalam 4 pekan terakhir.
- **Dua belas bulan.** CatBoost mengoreksi prakiraan awal EWMA. Aplikasi menampilkan pola penjualan berdasarkan ADI dan CV² serta kelompok perputaran berdasarkan K-Means. Versi ini memproyeksikan Januari–Desember 2026 dari riwayat yang dimulai sebelum 2022 dan berakhir pada 31 Desember 2025. Tahun sasaran tetap.
- **Evaluasi.** [Audit penjualan harian](MODEL_BULANAN.md#audit-terpisah) membandingkan CatBoost, EWMA, rerata tiga bulan, dan metode musiman pada tahun uji 2024 dan 2025. Galat historis diukur dengan WMAPE, MAE, dan RMSE.

Jangan menjumlahkan simulasi mingguan dengan proyeksi bulanan karena periodenya dapat bertumpang tindih. Sebelum memesan barang, periksa satuan kemasan, stok fisik, pesanan yang masih berjalan, dan waktu tunggu pemasok.

## Jalankan dari kode sumber

Siapkan Windows x64, Git, dan Python 3.14. Tutup Apotek Pahala Desktop yang sedang berjalan karena versi terpasang dan versi kode sumber menggunakan profil Windows yang sama.

```powershell
git clone https://github.com/maulanaihsan521/APOTEK-PAHALA-NEW.git
Set-Location APOTEK-PAHALA-NEW
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe bootstrap.py
```

Pada profil baru, buat kata sandi admin melalui layar penyiapan awal. Data kasir dan model terlatih tidak disertakan dalam repositori. Gunakan berkas yang diizinkan untuk pengujian.

### Penyimpanan dan cadangan

Tutup aplikasi sebelum mencadangkan profil. Lokasinya di `%LOCALAPPDATA%\ApotekPahalaDesktop\Data` untuk x64 atau `%LOCALAPPDATA%\ApotekPahalaWin7Public\Data` untuk x86 publik. Simpan salinan profil dan hasil ekspor di lokasi privat.

| Lokasi dalam profil | Isi |
| --- | --- |
| `apotek.db` | Basis data operasional untuk transaksi, stok, dan pengadaan. |
| `unggahan.sqlite3` | Riwayat analisis dan salinan berkas yang berkontribusi pada unggahan. |
| `harian/` | Hasil proyeksi bulanan dalam format JSON yang dikenali berdasarkan sidik unggahan. |

## Pengembangan

[Antarmuka PySide6](desktop/) dan [layanan FastAPI](backend/) berjalan pada komputer pengguna. Folder [mobile-web/dist](mobile-web/dist/) memuat hasil kompilasi antarmuka web. Kode [pengolahan harian](desktop/app/core/daily.py), [pelatihan model](desktop/app/core/daily_fit.py), dan [penyimpanan arsip](desktop/app/core/archive.py) berada di aplikasi desktop.

### Pengujian

Jalankan kedua kelompok pengujian dalam proses terpisah dari direktori repositori. Masing-masing menggunakan paket Python bernama `app`.

```powershell
.\.venv\Scripts\python.exe -m pytest -q desktop/tests
.\.venv\Scripts\python.exe -m pytest -q backend/tests
```

### Pembuatan installer Windows

Siapkan Python embeddable di `work/embed`, WiX dengan Candle dan Light di `work/wix`, serta kompilator C# .NET Framework. Jalankan [skrip pengemasan](packaging/) secara berurutan untuk membuat MSI dan installer EXE berlogo Apotek Pahala.

```powershell
.\.venv\Scripts\python.exe packaging/runtime.py
.\.venv\Scripts\python.exe packaging/build.py
.\.venv\Scripts\python.exe packaging/build_setup.py rilis/ApotekPahala-2.1.4-x64.msi
```
