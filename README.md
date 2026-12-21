# Apotek Pahala Desktop 2.1.0

Aplikasi Windows x64 untuk meninjau penjualan apotek, simulasi mingguan, dan proyeksi bulanan per kode barang. Antarmuka PySide6 dan layanan FastAPI berjalan di komputer pengguna.

## Menampilkan hasil dari Data Penjualan Perhari

1. Masuk sebagai admin dan buka **Ringkasan**. Jika unggahan **Data Penjualan Perhari** sudah tersedia, pilih unggahan itu pada **Sumber ringkasan**. Tidak perlu mengimpor ulang hanya untuk membaca hasil.
2. Jika belum ada, buka **Analisis AI → Pilih folder**. Pilih satu folder bernama **Data Penjualan Perhari** yang berisi berkas kasir KZ. Subfolder diperiksa otomatis.
3. Tunggu pemrosesan selesai. Periksa nama sumber, tanggal terakhir, dan jumlah kode. Kembali ke **Ringkasan → Buka proyeksi**. Aplikasi menjalankan pelatihan saat panel pertama kali dibuka jika hasilnya belum tersimpan.
4. Bandingkan **Aktual 2025** dan **Proyeksi 2026** untuk bulan yang sama. Pilih **Ekspor CSV** untuk menyimpan hasil sesuai filter.

Selama unggahan harian dipilih, model bulanan tidak memuat paket ZIP lama, basis transaksi operasional, data cuaca, pembelian, stok, atau katalog lain. Untuk memperbarui arsip gunakan **Pilih folder** kembali. Jangan gabungkan unggahan ini melalui **Tambah file**. Aplikasi mengingat sumber yang terakhir dipilih.

- [Langkah penggunaan dan pemecahan masalah](Panduan_Analisis_AI.md)
- [Batas waktu, metode, pengujian dan audit mandiri](MODEL_BULANAN.md)

Proyeksi ini ditujukan untuk tahun 2026 dengan arsip yang berakhir 31 Desember 2025. Pengukuran galat menggunakan data tahun uji, terpisah dari proyeksi 2026. Nilai dalam satuan kasir tidak langsung menyatakan jumlah yang harus dipesan.

## Menjalankan dari kode sumber

Gunakan PowerShell pada Windows x64 dengan Python 3.14 dan Git. Jalankan perintah berikut dari folder repositori.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe bootstrap.py
```

Tutup aplikasi Apotek Pahala Desktop yang sudah berjalan sebelum membuka versi dari kode sumber. Keduanya memakai profil Windows yang sama di `%LOCALAPPDATA%\ApotekPahalaDesktop\Data`. Pada profil baru, buat kata sandi admin melalui layar pengaturan awal. Pengolahan KZ dan proyeksi dapat berjalan tanpa koneksi internet.

## Berkas profil dan cadangan

Pada instalasi biasa, riwayat berada di `%LOCALAPPDATA%\ApotekPahalaDesktop\Data\unggahan.sqlite3`. Hasil bulanan terikat pada unggahan di subfolder `harian`. Tutup aplikasi sebelum mencadangkan profil. Simpan profil dan laporan ekspor di lokasi privat.

## Fungsi di luar pengolahan harian

Impor transaksi operasional, katalog, pengadaan, cuaca, dan dukungan arsip model lama tetap tersedia sebagai fungsi terpisah. Fitur tersebut tidak diperlukan untuk menjalankan proyeksi dari penjualan harian. Peralihan ke sumber lain mengubah konteks tampilan. Periksa nama sumber saat kembali ke analisis harian.

## Pengujian

Jalankan kedua kelompok tes secara terpisah karena masing-masing memakai paket Python bernama `app`.

```powershell
.\.venv\Scripts\python.exe -m pytest -q desktop/tests
.\.venv\Scripts\python.exe -m pytest -q backend/tests
```

## Isi proyek

- `desktop/` memuat antarmuka, pembaca file dan analisis lokal.
- `backend/` memuat API, pengelolaan data, cuaca, prediksi dan laporan.
- `mobile-web/dist/` memuat hasil kompilasi antarmuka web yang tersedia di proyek ini.
- `packaging/` memuat skrip pembuatan MSI untuk Windows x64. Skrip memerlukan Python embeddable di `work/embed`, WiX dengan Candle dan Light di `work/wix`, serta kompilator C# .NET Framework. Jalankan `packaging/runtime.py` sebelum `packaging/build.py`.

Setelah MSI terbentuk, jalankan `python packaging/build_setup.py rilis/ApotekPahala-2.1.0-x64.msi` untuk membuat pemasang EXE dengan logo aplikasi.

Data apotek, arsip kasir, profil pengguna, berkas rahasia, hasil prediksi dan paket instalasi disimpan terpisah. Gunakan data yang diizinkan untuk pengujian dan periksa perubahan dengan `git status` sebelum mengirim commit.
