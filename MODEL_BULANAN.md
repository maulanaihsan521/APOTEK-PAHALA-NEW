# Proyeksi permintaan obat 2026

Aplikasi desktop 1.9.0 memakai model final dari `paket_pengolahan_model.zip` untuk memproyeksikan permintaan setiap produk pada Januari–Desember 2026. Estimasi modal hanya mencakup produk dengan harga beli positif. Aplikasi menampilkan jumlah produk tanpa harga agar pengguna dapat menilai kelengkapan estimasi.

## Membuka dan membaca hasil

1. Masuk sebagai admin. Buka **Ringkasan → Buka proyeksi** atau **Prediksi Permintaan → Bulanan · CatBoost 2026**.
2. Pada komputer baru, pilih **Buka ZIP model** dan pilih paket asli. Bisa juga seret satu ZIP model ke halaman Ringkasan. Tunggu sampai aplikasi menyatakan hasil cocok dan tersimpan.
3. Pilih bulan atau **Setahun penuh**. Cari kode atau nama produk, kemudian pilih klaster jika perlu. Total permintaan dan modal mengikuti seluruh hasil filter, termasuk halaman tabel lain.
4. Pilih satu baris untuk membandingkan penjualan aktual 2025 dengan proyeksi pada bulan yang sama di 2026. **Ekspor CSV** menyimpan satu baris per produk per bulan. Kolom modal kosong berarti harga belum tersedia.
5. Gunakan **Hitung ulang** untuk memproses ulang model yang tersimpan. Aplikasi dapat dibuka kembali tanpa ZIP sumber.

Proyeksi memakai data hingga Desember 2025. Penambahan transaksi terbaru, pengambilan cuaca BMKG dan perubahan saldo stok tidak mengubah angka proyeksi tetap ini. Gunakan **Mingguan · transaksi aktif** untuk data operasional. Periksa stok tersedia dan pesanan berjalan sebelum merencanakan pembelian. Proyeksi bulanan tidak membuat pesanan atau mengubah saldo.

## Cara perhitungan

- Model final menggunakan riwayat Agustus 2017–Desember 2025. Aplikasi mengambil 24 bulan terakhir untuk memulai perhitungan rekursif. Setiap produk mempunyai deret tersendiri.
- Aplikasi membaca segmentasi yang sudah dihitung oleh penyusun paket. ADI mengukur rata-rata selang permintaan, sedangkan CV² mengukur keragaman kuantitas relatif terhadap rata-rata. K-Means mengelompokkan produk berdasarkan perputaran cepat, sedang atau musiman, dan lambat.
- CatBoost menggunakan 28 fitur dalam urutan metadata paket. Fitur mencakup riwayat penjualan 1, 2, 3 dan 12 bulan lalu, rata-rata bergerak 3, 6 dan 12 bulan, tren, pola stok, kalender, dan klimatologi bulanan Banjarnegara. Nilai masukan untuk stok masuk dan harga beli mengikuti posisi Desember 2025.
- Setiap bulan, aplikasi menghitung rata-rata bergerak eksponensial (EWMA) dengan bobot 0,5, menambahkan koreksi residual dari CatBoost, lalu menerapkan faktor 1,025 sesuai paket. Prediksi minimum nol. Perhitungan bulan berikutnya memakai angka sebelum pembulatan. Tabel menampilkan unit bulat.
- Estimasi modal mengalikan prediksi unit bulat dengan harga beli terakhir per kode dari segmentasi. Kode produk menjadi kunci pencocokan. Nama dari master membantu melengkapi label generik.

## Pemeriksaan dan batas evaluasi

Hasil perhitungan dari `residual_catboost_final.cbm` cocok dengan seluruh 44.220 pasangan produk dan bulan dalam `proyeksi_2026_final.parquet`. Aplikasi juga memeriksa modal per pasangan dengan toleransi Rp0,005. Kecocokan ini menguji kesesuaian implementasi. Pengukuran akurasi 2026 memerlukan data penjualan aktual 2026.

| Indikator | Nilai dari metadata paket |
| --- | ---: |
| MAE 2025 | 7,18 unit |
| RMSE 2025 | 31,92 unit |
| WMAPE 2025 | 27,46% |
| RAE 2025 | 16,35% |
| R² 2025 | 0,9593 |
| Silhouette K-Means | 0,3646 |

Aplikasi menampilkan metrik dari paket tanpa melatih ulang model. Segmentasi menggunakan data hingga akhir 2025 sehingga berpotensi membawa informasi periode pengujian ke dalam fitur. Untuk evaluasi independen tahun 2025, bentuk ulang segmentasi dan semua fitur berbasis riwayat dengan data yang tersedia pada setiap tanggal prediksi. Pisahkan hasil evaluasi itu dari metrik model mingguan.

## Penyimpanan dan pengujian

Pemasang tidak menyertakan data apotek. Aplikasi memeriksa SHA-256 tujuh berkas yang diperlukan, mengabaikan skrip dan model pickle dalam arsip, lalu menyimpan berkas terpilih dan hasil perhitungan ke `%LOCALAPPDATA%\ApotekPahalaDesktop\Data\models\bulanan-2026.zip`. Salinan sebelumnya baru diganti setelah seluruh pemeriksaan berhasil. Simpan arsip dan CSV secara privat. Paket model lain memerlukan verifikasi versi dan pembaruan daftar berkas di `desktop/app/core/monthly.py`.

Untuk menjalankan pengujian integrasi pada lingkungan pengembangan yang sudah memuat dependensi aplikasi dan pytest, jalankan dari akar repositori.

```powershell
$env:APOTEK_TEST_PACKAGE = "$HOME\Downloads\paket_pengolahan_model.zip"
.\.venv\Scripts\python.exe -m pytest desktop/tests/test_monthly19.py -q
```

Tes integrasi menggunakan direktori sementara dan dilewati jika variabel paket belum ditetapkan.
