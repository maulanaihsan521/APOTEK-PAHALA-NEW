# Analisis AI di Apotek Pahala 2.0.1

Untuk paket final 2026, ikuti [panduan proyeksi bulanan](MODEL_BULANAN.md). Langkah di bawah ini menjelaskan analisis mingguan untuk arsip kasir.

Masuk sebagai Admin dan pilih **Ringkasan → Analisis AI**. Kamu juga bisa menyeret beberapa file atau satu folder ke halaman Ringkasan. Pemrosesan berlangsung di komputer ini. Hasil analisis tidak mengubah file sumber atau transaksi di database.

## Mencoba data apotek

1. Pilih **Pilih folder** dan buka `DATA APOTEK PAHALA`. File BL berisi pembelian dan ST berisi stok opname.
2. Klik **Tambah file** dan pilih `Data Penjualan Perhari.zip`. Biarkan arsip terkompresi. Aplikasi membaca tabel kasir KZ di dalamnya, termasuk berkas dengan ekstensi angka.
3. Buka **Prediksi 4 pekan** untuk mencari obat dan melihat jumlah per pekan. **Ringkasan barang** menampilkan data pendukung dan alasan jika prediksi belum tersedia. **Pemeriksaan file** memperlihatkan jenis sumber, baris terpakai, baris dilewati dan duplikat.
4. Klik **Ekspor CSV** untuk menyimpan semua baris sesuai pencarian di tampilan aktif. Pilihan **Pilih file** atau **Pilih folder** memulai analisis baru. Gunakan **Tambah file** untuk menggabungkan sumber.

## Membuka data yang sudah diunggah

Setelah pengolahan selesai, tutup jendela analisis untuk melihat ringkasan otomatis. Di dasbor admin, pilih **Sumber ringkasan** untuk melihat unggahan lain atau kembali ke **Data operasional**. Periode 4, 12 atau 52 pekan mengikuti tanggal terakhir penjualan dalam unggahan. Pekan terakhir yang belum lengkap ditandai bintang. Bila unggahan hanya berisi stok atau pembelian, dasbor menampilkan ringkasan inventaris. Pilih **Lihat detail** untuk menelusuri angka pada sumber yang sama.

Setelah berhasil membaca data, aplikasi menyimpan file yang terpakai dan hasilnya secara lokal. Buka kembali **Analisis AI** atau **Detail DBF** untuk melihat hasil terakhir. Pilih tanggal dan nama sumber di **Riwayat unggahan** untuk melihat hasil sebelumnya. **Tambah file** tetap bisa digunakan meski file terdahulu sudah dipindahkan. Jika file asli diedit, pilih kembali file tersebut untuk memperbarui analisis.

Untuk mengubah transaksi aktif, gunakan **Ringkasan → Impor data**. Simpan otomatis aktif secara bawaan untuk baris yang lolos validasi dan jenis data yang jelas. File dengan kolom yang ambigu memerlukan pemeriksaan. **Riwayat impor** menampilkan jumlah baris tersimpan dan dilewati.

Pintasan lokal `Buka_Analisis_AI.cmd` memakai riwayat mandiri. Saat belum ada riwayat, pintasan mencari ZIP penjualan di folder induk proyek atau Downloads. Gunakan aplikasi terpasang untuk melanjutkan riwayat milik profil Windows tersebut.

## Menyiapkan file baru

- Untuk CSV, TSV, TXT, JSON, JSONL atau Excel XLS, XLSX dan XLSM, gunakan kolom **tanggal**, **kode obat** atau **nama obat**, dan **jumlah terjual**. Gunakan tanggal seperti 2026-10-21 atau 21/10/2026. Gunakan kolom **minggu** dengan tanggal Senin untuk data mingguan. Simpan kode dengan nol di depan sebagai teks.
- Sertakan **satuan** dan **id transaksi** bila tersedia. Tabel yang hanya memuat tanggal, kode dan jumlah dapat dianggap penjualan. Beri label **pembelian** atau **stok** yang jelas untuk data lain. Periksa jenis hasil pembacaan sebelum memakai prediksi.
- NTX merupakan indeks. Simpan bersama DBF terkait. Jika tidak ada DBF bernama sama, pemilihan satu NTX akan mencari DBF lain di folder tersebut.
- Gunakan satu rangkaian transaksi per periode. File identik dilewati. Tabel kasir diperiksa dengan identitas transaksi dan retur dikurangkan. CSV tanpa ID yang saling tumpang tindih bisa terhitung ganda. Jika beberapa jenis sumber mencakup kode dan pekan yang sama, aplikasi memprioritaskan kasir, lalu penjualan harian, kemudian mingguan.
- Batas pembacaan 64 MB per file data, hingga 30.000 berkas atau 2 GB isi. File Access perlu diekspor ke CSV atau Excel terlebih dahulu.

## Membaca prediksi

Model Extra Trees belajar dari riwayat penjualan mingguan. Perlu minimal 16 pekan berturut-turut dengan data sumber, penjualan positif dalam minimal 6 dari 16 pekan terakhir dan aktivitas dalam 4 pekan terakhir. Dalam pekan yang memiliki transaksi apotek, kode tanpa transaksi dianggap memiliki permintaan nol. Barang dengan satuan berbeda perlu diseragamkan dulu.

Galat menunjukkan rata-rata selisih absolut dalam satuan barang per pekan pada uji 4 pekan terakhir. Semakin kecil galat relatif terhadap permintaan, semakin dekat hasil uji dengan transaksi tercatat. Pekan terakhir yang belum lengkap dilewati. Perhatikan kolom **Mulai**. Jika data lama, hasil adalah simulasi historis. Tambahkan penjualan terbaru untuk memperbarui periode.

## Memilih data untuk pengadaan

Riwayat Analisis AI menyimpan hasil pembacaan arsip di profil lokal. Untuk simulasi per barang tanpa mengisi basis data operasional, gunakan paket model final di **Prediksi Permintaan → Bulanan · CatBoost 2026**. Untuk **Rekomendasi Pengadaan**, masukkan master obat, harga beli per satuan dan stok melalui **Impor data** atau **Manajemen Stok**. Gunakan kode yang persis sama dengan kode pada tabel bulanan. Catat tanggal opname jika stok fisik nol.

Pilihan **CatBoost · latih dari transaksi aktif** memerlukan transaksi terkini dari modul Penjualan. Setiap perhitungan menggunakan riwayat sampai kemarin dan mengabaikan data demo. Lihat [panduan model dan pengadaan](MODEL_BULANAN.md).
