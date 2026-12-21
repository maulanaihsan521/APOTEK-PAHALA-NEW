# Apotek Pahala Desktop 2.0.1

Aplikasi Windows untuk mengelola stok apotek dan memprediksi permintaan obat. Antarmuka desktop memakai PySide6, layanan lokal memakai FastAPI dan SQLite, dan proyeksi bulanan memakai ADI–CV², K-Means serta Residual CatBoost. Analisis mingguan tetap tersedia secara terpisah.

## Proyeksi final 2026

Masuk sebagai admin, lalu buka **Ringkasan → Buka proyeksi → Buka ZIP model**. Pilih **paket_pengolahan_model.zip**. Hasil disimpan lokal dan tersedia saat membuka kembali menu Prediksi Permintaan. Lihat [rincian model dan validasi](MODEL_BULANAN.md).

## Menjalankan dari kode sumber

Gunakan PowerShell pada Windows x64 dengan Python 3.14 dan Git. Jalankan perintah berikut dari folder repositori.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe bootstrap.py
```

Tutup aplikasi Apotek Pahala Desktop yang sudah berjalan sebelum membuka versi dari kode sumber. Keduanya memakai profil Windows yang sama di `%LOCALAPPDATA%\ApotekPahalaDesktop\Data`. Pada profil baru, buat kata sandi admin melalui layar pengaturan awal. Koneksi internet diperlukan untuk pembaruan cuaca BMKG.

## Mencoba analisis otomatis

Dasbor admin mengikuti unggahan yang selesai diolah atau dibuka dari riwayat. Gunakan **Sumber ringkasan** untuk berpindah antara Analisis AI, Detail DBF dan Data operasional. Aplikasi mengingat pilihan setelah ditutup. Tampilan unggahan mengikuti tanggal penjualan terakhir dalam arsip. Tanda bintang menunjukkan pekan terakhir yang belum lengkap. Dasbor menampilkan nilai penjualan hanya jika data nominal tersedia untuk seluruh transaksi yang dihitung.

Masuk sebagai admin, buka **Ringkasan → Analisis AI**, lalu pilih file atau folder. Aplikasi membaca penjualan, pembelian, stok dan katalog. Sertakan tabel DBF saat memilih indeks NTX. Prediksi empat pekan tersedia jika riwayat penjualan memenuhi syarat. Lihat [panduan analisis](Panduan_Analisis_AI.md) untuk format kolom, batas pembacaan dan cara menafsirkan periode hasil.

Untuk menjalankan jendela analisis saja dengan file pilihan, gunakan contoh berikut dan sesuaikan lokasi sumber.

```powershell
.\.venv\Scripts\python.exe Buka_Analisis_AI.pyw "D:\Data\Penjualan.csv"
```

Skrip pintasan `.cmd` membutuhkan runtime portabel di `work\app\runtime`. Gunakan perintah Python di atas untuk salinan baru dari GitHub.

## Impor data dan arsip DBF

**Ringkasan → Impor data** menyimpan otomatis baris valid dari CSV, XLS atau XLSX ke database operasional. Batas unggah 15 MB dan 50.000 baris. Impor master obat sebelum mengimpor transaksi atau stok yang memerlukan kode obat tersebut. Gunakan ID transaksi yang stabil untuk mencegah duplikasi. Jika jenis data ambigu, periksa pemetaan dan pilih **Simpan data**. Untuk selalu meninjau satu unggahan, matikan centang simpan otomatis sebelum memilih file. **Riwayat impor** menampilkan hingga 30 impor terakhir.

**Analisis AI** dan **Detail DBF** menyimpan sumber terbaca beserta hasilnya ke riwayat lokal. Saat halaman dibuka kembali, aplikasi memuat hasil terbaru. Riwayat ini terpisah dari stok dan transaksi aktif. Gunakan **Tambah file** untuk melanjutkan analisis dari salinan internal.

Riwayat versi terpasang berada di `%LOCALAPPDATA%\ApotekPahalaDesktop\Data\unggahan.sqlite3`. Berkas tersebut memuat data apotek. Saat memindahkan profil, tutup aplikasi dan sertakan berkas ini dalam cadangan terpisah dari database operasional. Pintasan mandiri memakai riwayat sendiri di folder `work`.

## Simulasi asumsi pengadaan

Untuk mencoba tanpa menyentuh stok, buka **Prediksi Permintaan → Bulanan · CatBoost 2026**, pilih satu bulan, klik produk, lalu isi **Stok fisik** di bawah grafik. Periksa satuan, waktu tunggu, dan hari cadangan. Simulasi ini memakai harga beli paket dan kebutuhan satu bulan penuh.

Untuk membuat usulan dari data operasional, buka **Rekomendasi Pengadaan → Simulasi Asumsi**. Admin dapat memilih prediksi mingguan tersimpan, menggunakan prorata proyeksi bulanan 2026, atau melatih CatBoost dari transaksi aktif. Pilih periode, tinjau obat yang terlewat dan periksa biaya yang belum lengkap. **Kembalikan ke asumsi aktif** mengembalikan waktu tunggu, hari pengaman dan pembulatan. Simulasi tidak mengubah pengaturan atau membuat pesanan.

**Buat Rekomendasi** menghitung ulang draf dengan pengaturan aktif. Pilih ulang sumber dan durasi yang diinginkan. Pastikan kode dan satuan cocok, harga beli per satuan sudah diisi di **Manajemen Stok**, dan saldo sesuai hasil opname. Untuk stok nol, catat tanggal opname agar sumber CatBoost bisa membedakan obat habis dari master yang baru dibuat. Biaya hanya meliputi harga beli positif. Lihat [sumber, persyaratan dan audit](MODEL_BULANAN.md).

## Penerimaan barang pengadaan

Rekomendasi berstatus **Disetujui** dapat diterima barangnya oleh Admin melalui tombol **Terima Barang** pada halaman **Pengadaan**. Jendela penerimaan mengisi otomatis jumlah sisa setiap item; ubah jumlah bila barang datang sebagian, atau gunakan **Kosongkan** lalu isi hanya item yang benar-benar datang. Penerimaan dapat dicatat beberapa kali sampai seluruh item lengkap.

Setiap penyimpanan menambah stok fisik dan stok sistem obat sesuai jumlah yang diterima, mencatat mutasi stok bertipe **Penerimaan pengadaan** beserta kode penerimaan (`KODE-R01`, `KODE-R02`, …), dan menyimpan riwayat penerimaan pada rincian rekomendasi. Status rekomendasi berubah menjadi **Diterima sebagian** atau **Diterima lengkap**. Jumlah yang melebihi sisa item dan penerimaan ulang atas rekomendasi yang sudah lengkap ditolak tanpa mengubah stok. Rekomendasi yang sudah disetujui atau diterima tidak dapat dibatalkan maupun diubah jumlah finalnya. Petugas hanya dapat melihat kemajuan penerimaan.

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

Setelah MSI terbentuk, jalankan `python packaging/build_setup.py rilis/ApotekPahala-2.0.1-x64.msi` untuk membuat pemasang EXE dengan logo aplikasi.

Data apotek, arsip kasir, profil pengguna, berkas rahasia, hasil prediksi dan paket instalasi disimpan terpisah. Gunakan data yang diizinkan untuk pengujian dan periksa perubahan dengan `git status` sebelum mengirim commit.
