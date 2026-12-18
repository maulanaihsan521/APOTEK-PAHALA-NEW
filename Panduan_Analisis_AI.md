# Analisis AI di Apotek Pahala 1.4

Masuk sebagai Admin dan pilih **Ringkasan → Analisis AI**. Kamu juga bisa menyeret beberapa file atau satu folder ke halaman Ringkasan. Pemrosesan berlangsung di komputer ini. Hasil analisis tidak mengubah file sumber atau transaksi di database.

## Mencoba data apotek

1. Pilih **Pilih folder** dan buka `DATA APOTEK PAHALA`. File BL berisi pembelian dan ST berisi stok opname.
2. Klik **Tambah file** dan pilih `Data Penjualan Perhari.zip`. Biarkan arsip terkompresi. Aplikasi membaca tabel kasir KZ di dalamnya, termasuk berkas dengan ekstensi angka.
3. Buka **Prediksi 4 pekan** untuk mencari obat dan melihat jumlah per pekan. **Ringkasan barang** menampilkan data pendukung dan alasan jika prediksi belum tersedia. **Pemeriksaan file** memperlihatkan jenis sumber, baris terpakai, baris dilewati dan duplikat.
4. Klik **Ekspor CSV** untuk menyimpan semua baris sesuai pencarian di tampilan aktif. Pilihan **Pilih file** atau **Pilih folder** memulai analisis baru. Gunakan **Tambah file** untuk menggabungkan sumber.

Di folder proyek, klik dua kali `Buka_Analisis_AI.cmd` untuk mencoba kedua sumber tadi sekaligus. Pintasan ini memakai salinan aplikasi lokal di folder proyek dan mencari ZIP penjualan di Downloads.

## Menyiapkan file baru

- Untuk CSV, TSV, TXT, JSON, JSONL atau Excel XLS, XLSX dan XLSM, gunakan kolom **tanggal**, **kode obat** atau **nama obat**, dan **jumlah terjual**. Gunakan tanggal seperti 2026-10-21 atau 21/10/2026. Gunakan kolom **minggu** dengan tanggal Senin untuk data mingguan. Simpan kode dengan nol di depan sebagai teks.
- Sertakan **satuan** dan **id transaksi** bila tersedia. Tabel yang hanya memuat tanggal, kode dan jumlah dapat dianggap penjualan. Beri label **pembelian** atau **stok** yang jelas untuk data lain. Periksa jenis hasil pembacaan sebelum memakai prediksi.
- NTX merupakan indeks. Simpan bersama DBF terkait. Jika tidak ada DBF bernama sama, pemilihan satu NTX akan mencari DBF lain di folder tersebut.
- Gunakan satu rangkaian transaksi per periode. File identik dilewati. Tabel kasir diperiksa dengan identitas transaksi dan retur dikurangkan. CSV tanpa ID yang saling tumpang tindih bisa terhitung ganda. Jika beberapa jenis sumber mencakup kode dan pekan yang sama, aplikasi memprioritaskan kasir, lalu penjualan harian, kemudian mingguan.
- Batas pembacaan 64 MB per file data, hingga 30.000 berkas atau 2 GB isi. File Access perlu diekspor ke CSV atau Excel terlebih dahulu.

## Membaca prediksi

Model Extra Trees belajar dari riwayat penjualan mingguan. Perlu minimal 16 pekan berturut-turut dengan data sumber, penjualan positif dalam minimal 6 dari 16 pekan terakhir dan aktivitas dalam 4 pekan terakhir. Dalam pekan yang memiliki transaksi apotek, kode tanpa transaksi dianggap memiliki permintaan nol. Barang dengan satuan berbeda perlu diseragamkan dulu.

Galat menunjukkan rata-rata selisih absolut dalam satuan barang per pekan pada uji 4 pekan terakhir. Semakin kecil galat relatif terhadap permintaan, semakin dekat hasil uji dengan transaksi tercatat. Pekan terakhir yang belum lengkap dilewati. Perhatikan kolom **Mulai**. Jika data lama, hasil adalah simulasi historis. Tambahkan penjualan terbaru untuk memperbarui periode.
