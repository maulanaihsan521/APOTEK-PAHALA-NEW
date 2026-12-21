# Proyeksi dari satu sumber kasir

## Cakupan

Versi 2.1.0 mengenali unggahan **Analisis AI** dari folder bernama **Data Penjualan Perhari**. Berkas KZ berstruktur DBF dibaca secara lokal. Nama dan kuantitas berasal dari transaksi dalam unggahan. Tidak ada penggabungan dengan data induk barang, cuaca, stok, pembelian, ZIP pemodelan, atau riwayat unggahan lain. Fungsi operasional apotek tetap terpisah.

Pemilihan sumber dilakukan di Ringkasan. Identitas isi berkas mengikat hasil model dengan unggahan. Apabila identitas berbeda atau kolom wajib tidak lengkap, perhitungan harus diperiksa kembali. Aplikasi tidak menggantinya dengan model lama. Lihat [panduan pengguna](Panduan_Analisis_AI.md).

## Aturan pembentukan data

- Abaikan salinan identik dan catatan transaksi ganda. Gunakan tanggal internal kasir, bukan nama berkas.
- Jumlahkan penjualan berkode TR dan kurangi retur berkode RT untuk setiap hari dan kode. Pertahankan jumlah bersih pada audit. Batasi nilai bulanan negatif menjadi nol saat pemodelan.
- Tanggal yang seluruhnya tidak memiliki transaksi sah bukan bukti bahwa toko tutup. Untuk menghitung profil, satu hari teramati memiliki sedikitnya satu transaksi sah di apotek.
- ADI membagi jumlah hari teramati dengan jumlah hari berpenjualan bersih positif per kode. CV² menggunakan kuadrat dari rasio simpangan baku sampel terhadap rata-rata kuantitas positif. Satu pengamatan positif diberi CV² nol. Kode tanpa hari positif ditandai terpisah.
- Batas ADI 1,32 dan CV² 0,49 merujuk pada [Syntetos, Boylan, dan Croston (2005), hlm. 499–500](https://doi.org/10.1057/palgrave.jors.2601841). Nilai tepat di batas masuk sisi tinggi. Penghitungan berdasarkan hari kasir teramati adalah pilihan implementasi.

| ADI | CV² < 0,49 | CV² ≥ 0,49 |
|---|---|---|
| < 1,32 | Smooth | Erratic |
| ≥ 1,32 | Intermittent | Lumpy |

## Model bulanan

K-Means mengelompokkan profil berdasarkan ADI, CV², dan kuantitas positif per hari teramati setelah transformasi logaritma satu ditambah nilai dan pembakuan. Tiga kelompok diurutkan menurut rata-rata volume harian. Untuk setiap bulan pelatihan, hanya kode dan profil yang telah tersedia sebelum bulan itu yang boleh digunakan.

Model memakai 18 fitur, meliputi tiga kategori (kode, pola, kelompok), tiga ukuran profil, tiga representasi bulan, empat kuantitas terdahulu (1, 2, 3 dan 12 bulan), tiga rata-rata bergerak (3, 6 dan 12 bulan), rasio 3 terhadap 12, dan EWMA. Jika rata-rata 12 bulan nol, rasio ditetapkan satu. EWMA menggunakan bobot 0,5 dan jendela awal paling banyak 24 bulan.

CatBoost mempelajari selisih aktual terhadap EWMA. Parameter yang digunakan ialah MAE, 350 iterasi, kedalaman 6, laju belajar 0,04, regularisasi L2 sebesar 12 dan benih acak 42. Prakiraan dihitung dengan rumus `maks(0, 1,025 × (EWMA + koreksi))`. Faktor 1,025 merupakan asumsi tetap rancangan. Efek tersendiri faktor tersebut belum diukur.

Setiap pengujian membekukan profil pada akhir tahun latih. Setelah Januari, model memperbarui riwayat dengan prediksinya sendiri tanpa pembulatan. Evaluasi membandingkan 12 bulan hasil dengan penjualan aktual untuk kode yang sudah dikenal pada tanggal batas. Rata-rata tiga bulan, EWMA, dan metode musiman diuji pada pasangan yang sama. Kode baru dilaporkan di luar metrik. Pengujian 2024 dan 2025 memakai batas 31 Desember 2023 dan 31 Desember 2024. Proyeksi 2026 memakai arsip sampai 31 Desember 2025. Versi ini tidak menggeser tahun sasaran secara otomatis.

## Audit terpisah

Gunakan Python dengan dependensi dalam `requirements.txt`. Pilih direktori hasil baru di luar sumber. Contoh berikut menggunakan lokasi yang harus disesuaikan dengan komputer masing-masing.

```powershell
.\.venv\Scripts\python.exe audit_harian.py "D:\Apotek\Data Penjualan Perhari" "D:\Hasil\AuditHarian"
```

Tambahkan `--periksa-saja` untuk memeriksa sumber dan ringkasan tanpa pelatihan model bulanan. Skrip menggunakan profil sementara, tidak membaca data operasional aplikasi, dan menolak berkas selain KZ. Untuk audit lengkap, keluaran mencakup daftar sidik berkas, ringkasan transaksi, metrik 2024 dan 2025, serta CSV proyeksi 2026. Tidak ada berkas pemasang, data apotek, atau model terlatih yang perlu disalin ke repositori.

## Komponen

- `desktop/app/core/archive.py` memeriksa unggahan, mengendalikan penambahan berkas, dan menyimpan hasil.
- `desktop/app/core/daily.py` membaca ulang sumber terpilih, memeriksa identitas, dan mengekspor hasil.
- `desktop/app/core/daily_fit.py` menyiapkan panel, membentuk fitur, melatih model, dan menghitung galat.
- `desktop/tests/test_daily21.py` menguji pembatasan sumber dan pemuatan ulang.

Skrip `audit_2025.py` versi terdahulu menggunakan paket model terpisah. Skrip itu tidak dipakai dalam audit harian ini.
