# Proyeksi permintaan obat 2026

Aplikasi desktop 2.0.1 memakai model final dari `paket_pengolahan_model.zip` untuk memproyeksikan permintaan setiap produk pada Januari–Desember 2026. Estimasi modal hanya mencakup produk dengan harga beli positif. Aplikasi menampilkan jumlah produk tanpa harga agar pengguna dapat menilai kelengkapan estimasi.

## Membuka dan membaca hasil

1. Masuk sebagai admin. Buka **Ringkasan → Buka proyeksi** atau **Prediksi Permintaan → Bulanan · CatBoost 2026**.
2. Pada komputer baru, pilih **Buka ZIP model** dan pilih paket asli. Bisa juga seret satu ZIP model ke halaman Ringkasan. Tunggu sampai aplikasi menyatakan hasil cocok dan tersimpan.
3. Pilih bulan atau **Setahun penuh**. Cari kode atau nama produk, kemudian pilih klaster jika perlu. Total permintaan dan modal mengikuti seluruh hasil filter, termasuk halaman tabel lain.
4. Pilih satu baris untuk membandingkan penjualan aktual 2025 dengan proyeksi pada bulan yang sama di 2026. **Ekspor CSV** menyimpan satu baris per produk per bulan. Kolom modal kosong berarti harga belum tersedia.
5. Gunakan **Hitung ulang** untuk memproses ulang model yang tersimpan. Aplikasi dapat dibuka kembali tanpa ZIP sumber.

Proyeksi tetap memakai data hingga Desember 2025. Transaksi baru, cuaca BMKG, dan perubahan saldo tidak mengubah angka pada paket ini. Pengelola bisa memilih sumber transaksi aktif saat menghitung kebutuhan pengadaan.

## Dari proyeksi ke pengadaan

- **Simulasi per obat** tersedia setelah memilih satu bulan dan satu produk. Masukkan stok fisik dalam satuan penjualan. Aplikasi membagi kebutuhan satu bulan dengan jumlah hari kalender. Kebutuhan selama waktu tunggu dan hari cadangan masing-masing dibulatkan ke atas, ditambahkan ke kebutuhan sebulan, lalu dikurangi stok fisik. Batas bawah nol. Asumsi stok kembali kosong saat produk berganti. Harga untuk simulasi ini berasal dari paket.
- **CatBoost 2026 · prorata mulai besok** memakai jumlah unit bulat pada berkas acuan yang telah diverifikasi di komputer layanan. Untuk setiap bulan yang dilalui, kalikan proyeksi bulan tersebut dengan jumlah hari terpilih dan bagi dengan jumlah hari kalender bulan itu. Jumlahkan semua bagian. Sistem hanya menerima periode yang seluruhnya berada di 2026 dan kode yang sama persis. Saat tidak ada lagi tujuh hari tersisa, gunakan transaksi aktif atau tinjau simulasi per bulan.
- **CatBoost · latih dari transaksi aktif** melatih ulang satu model gabungan ketika admin meminta simulasi atau draf. Model mingguan ini terpisah dari model final. Penghitungan dimulai hari ini dengan riwayat paling banyak 104 blok tujuh hari yang berakhir kemarin. Sejak blok pertama dengan penjualan positif harus tersedia sedikitnya 24 blok, termasuk penjualan dalam empat blok terakhir. Hari tanpa penjualan dianggap nol. Verifikasi kelengkapan data karena jeda ekspor kasir juga dapat terbaca sebagai nol.
- Fitur mingguan mencakup penjualan 1, 2 dan 4 pekan sebelumnya, rata-rata 4, 8 dan 12 pekan, EWMA serta jumlah pekan dengan penjualan positif dalam 12 pekan terakhir. Model mempelajari residual terhadap EWMA, memakai 80 iterasi, kedalaman 5, laju belajar 0,08 dan fungsi kerugian MAE. Bila residual atau masukan konstan, gunakan EWMA ditambah median residual. Prediksi rekursif dibatasi pada nilai nonnegatif. Hasil uji model tahunan tidak mengukur kinerja model mingguan ini.
- Untuk kedua sumber CatBoost, hanya obat aktif di luar data demo yang memiliki saldo fisik positif atau tanggal opname yang disertakan. Periksa satuan dan pesanan berjalan secara manual. Unggahan arsip tetap di riwayat lokal. Gunakan **Impor data** untuk master, stok dan transaksi operasional.
- **Simulasi Asumsi** membandingkan usulan dengan pengaturan aktif. **Buat Rekomendasi** menyimpan draf dengan pengaturan aktif. Keduanya menambahkan kebutuhan waktu tunggu serta hari pengaman, memperhitungkan stok fisik dan batas minimum, lalu membulatkan ke atas sesuai kelipatan pembelian. Biaya dihitung dari harga beli aktif dan ditandai belum lengkap jika harga kosong. Stok berubah saat barang diterima dan dicatat.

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

Metrik di atas berasal dari paket. Segmentasi memakai data hingga akhir 2025, sehingga ada risiko informasi periode uji masuk ke dalam fitur. Metrik tersebut juga berbeda dari uji dua belas bulan dengan satu titik awal.

## Mengulang uji dari akhir 2024

Jalankan dari akar proyek menggunakan ZIP asli tepercaya. Salinan tersimpan aplikasi hanya berisi bagian paket yang diperlukan saat penggunaan.

```powershell
.\.venv\Scripts\python.exe audit_2025.py "$HOME\Downloads\paket_pengolahan_model.zip" "$HOME\Downloads\audit_lengkap.json"
```

Skrip membentuk ulang populasi produk, ADI, CV², harga beli, klaster dan klimatologi menggunakan data hingga Desember 2024. Profil produk serta klimatologi disusun sekali pada batas pelatihan. Stok masuk dan harga acuan selama prakiraan mengikuti bulan terakhir. Prediksi Januari hingga Desember 2025 dihitung rekursif sebelum dibandingkan dengan transaksi aktual. Kode baru pada 2025 dikeluarkan. Hasil mencakup MAE, RMSE, WMAPE agregat dan WMAPE tiap bulan untuk CatBoost, model tanpa lima fitur cuaca, EWMA serta acuan musiman. WMAPE tahunan adalah jumlah galat absolut dibagi total penjualan aktual dan dikalikan 100. Satu tahun uji belum cukup untuk menyimpulkan manfaat cuaca pada tahun lain.

## Penyimpanan dan pengujian

Pemasang tidak menyertakan data apotek. Aplikasi memeriksa SHA-256 tujuh berkas yang diperlukan, mengabaikan skrip dan model pickle dalam arsip, lalu menyimpan berkas terpilih dan hasil perhitungan ke `%LOCALAPPDATA%\ApotekPahalaDesktop\Data\models\bulanan-2026.zip`. Salinan sebelumnya baru diganti setelah seluruh pemeriksaan berhasil. Simpan arsip dan CSV secara privat. Paket model lain memerlukan verifikasi versi dan pembaruan daftar berkas di `desktop/app/core/monthly.py`.

Untuk menjalankan pengujian integrasi pada lingkungan pengembangan yang sudah memuat dependensi aplikasi dan pytest, jalankan dari akar repositori.

```powershell
$env:APOTEK_TEST_PACKAGE = "$HOME\Downloads\paket_pengolahan_model.zip"
.\.venv\Scripts\python.exe -m pytest desktop/tests/test_monthly19.py -q
```

Tes integrasi menggunakan direktori sementara dan dilewati jika variabel paket belum ditetapkan.
