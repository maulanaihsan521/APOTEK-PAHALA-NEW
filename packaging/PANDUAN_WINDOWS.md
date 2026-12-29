# Apotek Pahala untuk Windows

## Installer publik GitHub

Pilih satu EXE sesuai arsitektur. Di Windows 10/11 64-bit, gunakan installer x64. Di Windows 7 SP1 32-bit, gunakan installer x86 publik. Cocokkan hash dengan SHA256.txt, cadangkan data, jalankan installer lalu klik **Pasang**. Keduanya belum bertanda tangan digital. Alat Periksa-Kasir.cmd khusus paket privat dengan model terlatih.

Setelah memasang x86 publik, buka **Apotek Pahala Win7 x86 Publik** dan pilih **Ringkasan → Analisis AI → Pilih folder → Data Penjualan Perhari**. Periksa prediksi mingguan dari riwayat penjualan. Edisi ini hanya dapat membaca proyeksi bulanan dari cadangan yang sesuai. Perhitungan baru CatBoost memerlukan x64 atau paket privat. Profil publik ada di `%LOCALAPPDATA%\ApotekPahalaWin7Public\Data` dengan layanan lokal pada port 18468. Uji dengan salinan data dahulu karena Windows 7 fisik belum diuji.

Untuk membangun paket publik dari sumber, siapkan runtime x86 sebagaimana dijelaskan di bawah. Lewati ekspor model privat. Gunakan `python packaging/build.py --win7-public` lalu `python packaging/build_setup.py work/win7/public/ApotekPahala-2.1.4-x86.msi`. Hanya direktori public yang menjadi sumber installer x86 untuk GitHub.

## Paket kasir x86 privat

Target uji adalah Windows 7 Ultimate SP1 build 7601, prosesor Core 2 dua inti dan RAM fisik 2 GB. Paket ini belum diuji di mesin Windows 7 asli. Simpan paket di lingkungan internal karena ia memuat parameter model dan kategori kode barang yang dipelajari dari arsip apotek. Jangan masukkan paket, arsip, hasil proyeksi, atau kunci privat ke GitHub.

1. Cadangkan data kasir dan profil yang sudah ada. Uji di luar jam transaksi pada akun Windows biasa. Pastikan .NET Framework 3.5.1 aktif, pembaruan sistem tersedia dan ruang disk cukup. Sisakan sekitar 2 GB untuk pemasangan, impor, dan berkas sementara. Kebutuhan akhirnya bergantung pada jumlah arsip.
2. Pilih ApotekPahala-Setup-2.1.4-x86.exe. MSI x86 merupakan alternatif untuk paket yang sama. Cukup jalankan salah satu. Periksa SHA-256 dengan perintah di bawah. Cocokkan dengan manifest dari sumber tepercaya. Hash tidak membuktikan identitas penerbit.
3. Setelah memasang aplikasi, jalankan Periksa-Kasir.cmd dari folder yang sama dengan periksa_kasir.py. Pastikan hasilnya LULUS. Jika gagal, catat pesan galat dan tunda impor. Jika lulus, buka Apotek Pahala Win7 x86, buat akun admin lokal dan gunakan kata sandi baru minimal 12 karakter. Dari Ringkasan pilih Analisis AI, lalu Pilih folder dan pilih hanya Data Penjualan Perhari. Tunggu sinkronisasi selesai. Untuk proyeksi bulanan, buka Prediksi Permintaan dan jalankan perhitungan jika belum tersedia.
4. Tutup dan buka ulang aplikasi. Cocokkan nama unggahan, periode, jumlah barang dan contoh penjualan dengan arsip asli. Jika bermasalah, periksa %LOCALAPPDATA%\ApotekPahalaWin7\Data dan startup.log jika ada. Jangan hapus profil untuk mengatasi masalah.
5. Uji tanpa jaringan untuk pembacaan dan prediksi lokal. Cuaca BMKG membutuhkan internet. Hindari membuka layanan lokal ke jaringan. Untuk komputer Windows 7 yang sudah tidak mendapat dukungan umum, utamakan pemakaian terisolasi dan cadangan berkala.

```bat
certutil -hashfile ApotekPahala-Setup-2.1.4-x86.exe SHA256
```

Aplikasi memakai layanan lokal 127.0.0.1 pada port 18467 dan profil tersendiri. Penghitungan bulanan memakai pohon CatBoost dan pusat K-Means hasil pelatihan x64. Arsip untuk model ini mencakup data sebelum 2022 sampai 31 Desember 2025. Pengujian historis mencakup 2025 dan proyeksi mencakup 2026. Hasil 2026 tidak mewakili tahun lain. Edisi ini tidak melatih ulang CatBoost atau memuat ZIP model eksternal. Pengadaan memakai prediksi mingguan tersimpan. Selalu verifikasi stok fisik sebelum memesan.

## Menyiapkan sertifikat penandatanganan

1. Tentukan nama penerbit sesuai identitas pribadi atau badan usaha. Tanyakan kepada penerbit sertifikat apakah identitas Indonesia diterima, dokumen apa yang diperlukan, berapa biaya total, dukungan SignTool dan kompatibilitas dengan perangkat target. Salah satu pilihan untuk ditinjau adalah [SSL.com Individual Validation](https://www.ssl.com/products/software-integrity/code-signing/iv/).
2. Pemilik identitas menyelesaikan pembelian dan verifikasi sendiri melalui situs resmi. Gunakan token perangkat keras atau layanan yang menyediakan integrasi Windows Certificate Store dengan SignTool. Jangan membagikan PIN, kata sandi atau kunci privat.
3. Di komputer pengembang Windows modern, pasang driver atau klien penerbit dan Windows SDK dengan SignTool. Hubungkan token. Jalankan pemeriksaan di bawah. Pilih sertifikat Code Signing dengan Usable bernilai True. Untuk sertifikat LocalMachine tambahkan --machine pada perintah build.
4. Ganti THUMBPRINT dan URL_RFC3161 sesuai informasi penerbit. Setujui permintaan token secara pribadi. Program menandatangani peluncur, MSI, lalu EXE dengan SHA-256 dan penanda waktu. Jika layanan tidak menyediakan kunci melalui Windows Certificate Store, gunakan integrasi resmi penerbit terlebih dahulu.
5. Periksa setiap tanda tangan dan SHA256.txt yang baru sebelum membagikan paket. Pastikan komputer tujuan juga memercayai rantai sertifikat. Tanda tangan tidak menjamin semua peringatan reputasi Windows hilang.

```powershell
python packaging/sign_windows.py
python packaging/build.py --sign THUMBPRINT --timestamp URL_RFC3161
python packaging/build.py --win7 --sign THUMBPRINT --timestamp URL_RFC3161
```

## Pembuatan paket internal

Gunakan host build x64 dengan WiX 3 di work/wix, kompiler .NET 3.5 serta Windows SDK beserta Redist/UCRT x86. Siapkan [Python 3.8.10 embeddable win32](https://www.python.org/downloads/release/python-3810/) di work/win7/app/runtime. Tambahkan Lib/site-packages serta import site ke python38._pth. Pasang dependensi packaging/requirements-win7.txt dengan interpreter x86, hanya dari wheel. Sediakan desktop, backend dan mobile-web/dist hasil build. Jalankan ekspor dari lingkungan x64 yang sudah memiliki dependensi proyek dan arsip harian. Ekspor menolak folder tujuan yang sudah ada. Jalankan build hanya setelah verifikasi model privat. Paket x86 tanpa tanda tangan dihasilkan di work/win7/output.

```powershell
python packaging/export_win7.py --archive PATH_UNGGAHAN_SQLITE3 --id ID_HARIAN
python packaging/build.py --win7
python packaging/build_setup.py work/win7/output/ApotekPahala-2.1.4-x86.msi
```

Rujukan teknis mencakup [batas arsitektur CatBoost](https://catboost.ai/docs/en/concepts/python-installation), [pustaka UCRT lokal](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment?view=msvc-170) dan [Microsoft SignTool](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool).
