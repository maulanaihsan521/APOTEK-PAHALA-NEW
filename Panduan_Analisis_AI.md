# Analisis AI dari folder penjualan harian

## Membuka unggahan yang sudah ada

Masuk sebagai admin di Apotek Pahala versi 2.1.0. Pada **Ringkasan**, pilih **Data Penjualan Perhari** di pemilih sumber. Bila ada beberapa versi dengan nama sama, pilih waktu unggah yang diinginkan. Tanggal di dasbor mengikuti transaksi terakhir dalam unggahan. Periode bertanda bintang belum mencakup sepekan penuh.

Pilih **Buka proyeksi**. Hasil yang tersimpan dibuka kembali dari komputer ini. Saat pertama dibuka, perhitungan dapat berlangsung beberapa menit. Gunakan **Hitung ulang** bila aplikasi menyarankannya. Bila hasil tidak lengkap, periksa kembali sumber dan olah ulang folder yang sama.

## Mengolah folder untuk pertama kali

1. Siapkan satu folder bernama **Data Penjualan Perhari**. Berkas dapat berada dalam subfolder. Gunakan ekspor kasir KZ asli, bukan arsip terkompresi yang diubah namanya.
2. Dari **Ringkasan**, buka **Analisis AI → Pilih folder**. Jangan memilih folder induk yang juga berisi sumber lain.
3. Tunggu sampai tersimpan. Periksa jumlah berkas, duplikat, kode, dan periode. Aplikasi menyimpan hasil dan salinan berkas yang berkontribusi ke riwayat lokal.
4. Kembali ke **Ringkasan** dan pastikan nama sumbernya tepat. Buka proyeksi bulanan untuk membaca atau menghitung hasilnya.

Bila ekspor kasir telah berubah, pilih ulang folder yang benar melalui **Pilih folder**. **Hitung ulang** melatih model dari salinan dalam riwayat. Tombol itu tidak membaca perubahan berkas di luar aplikasi. Penambahan berkas terpisah ke unggahan harian diblokir agar sumber tetap tunggal.

## Membaca angka

- **Aktual 2025** berasal dari penjualan dikurangi retur untuk kode dan bulan bersangkutan.
- **Proyeksi 2026** dibulatkan per kode dan bulan setelah proses peramalan selesai. Untuk memeriksa jumlah tahunan, hapus pencarian, tampilkan semua kelompok dan semua bulan, lalu ekspor CSV. Gunakan titik koma sebagai pemisah kolom dan pertahankan kode sebagai teks.
- **WMAPE** menyatakan jumlah selisih absolut dibagi jumlah aktual yang dinilai, dalam persen. Angka evaluasi 2025 tidak mengukur kinerja pada 2026.
- **Simulasi empat pekan** hanya mencakup kode yang memenuhi syarat riwayat. Hasilnya mempunyai periode sendiri sehingga tidak ditambahkan ke jumlah bulanan.
- **Kelompok perputaran** menunjukkan kemiripan profil harian. **Pola jual** mengelompokkan frekuensi dan variasi kuantitas. Satu kode mempunyai kedua keterangan itu.

## Bila tampilan belum sesuai

| Gejala | Pemeriksaan |
|---|---|
| Dasbor tidak menunjukkan arsip yang diinginkan | Periksa **Sumber ringkasan**, lalu pilih waktu unggah Data Penjualan Perhari yang benar. |
| Muncul permintaan memilih ZIP | Kembali ke **Ringkasan** dan periksa sumber. Pada sumber harian, pemilihan ZIP untuk proyeksi tidak ditampilkan. |
| Hasil proyeksi belum tersedia | Periksa tanggal akhir 31 Desember 2025, riwayat sebelum 2022, dan kelengkapan bulan. Kemudian buka **Buka proyeksi** atau **Hitung ulang**. |
| Barang tidak muncul pada simulasi mingguan | Periksa sekurang-kurangnya 16 pekan riwayat, penjualan positif pada 6 dari 16 pekan terakhir, dan aktivitas dalam 4 pekan terakhir. |
| Jumlah hasil ekspor terlalu sedikit | Hapus pencarian kode, pilihan kelompok, dan filter bulan. |

Simpan cadangan profil lokal sebelum memperbarui instalasi atau memindahkan data ke komputer lain. Tutup aplikasi saat menyalin profil. Arsip, hasil, dan kredensial lokal harus dijaga kerahasiaannya.
