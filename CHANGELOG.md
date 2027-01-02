# Changelog

## SIN-HUB V1.3 — Digital Store Evolution · 3 Januari 2027

Berangkat dari e361a43 pada SIN-HUB. Mempertahankan V1.0–V1.2 serta perbaikan artikel dan keyboard terbaru.

- Katalog dinamis dengan kategori, pencarian, filter, urutan, favorit, penjualan terverifikasi, rekomendasi dan pemberitahuan stok pilihan pengguna. Delapan produk per halaman secara default.
- Detail, sampel, keranjang, ringkasan dan persetujuan nominal KiPay. Harga dan stok diperiksa dalam transaksi yang sama dengan reservasi. Konfirmasi LIST VIP terpisah dari BORONG VIP. Keranjang tidak lagi dibersihkan karena tidak aktif selama tujuh hari.
- Voucher lama tetap berlaku. Ada batas waktu, cakupan, plafon dan kuota per akun. Flash sale menggunakan jadwal UTC, tampilan WIB, kebijakan penggabungan dan reservasi berdasarkan order. Wallet cashback lama tetap digunakan.
- Invoice dengan nominal yang tidak cocok ditolak. Kode unik dan biaya pelanggan yang sah memerlukan persetujuan total akhir. Pembatalan pesanan tidak menghapus pilihan toko lain. Pengiriman akses berukuran besar menyimpan kemajuan per pesan.
- HELP STORE, pratinjau perubahan admin, konfirmasi, audit, pencarian serta laporan produk, promo dan voucher. Migrasi aditif dan backup pre-v13. Tidak ada dependensi runtime atau variabel baru.
- Artikel native, templat HTML, offset UTF-16, banner, emoji premium dan gaya tombol tetap didukung. Beranda lima tombol. Tanpa pintasan FileShare pengguna. Alur FileShare privat, tautan lama, webhook dan pengiriman terverifikasi tetap tersedia.

Lihat [panduan operasi dan perubahan V1.3](docs/SIN_HUB_V1_3.md).

## SIN-HUB V1.2 — Advanced FileShare · 2 Januari 2027

Berdasarkan V1.1 pada commit 3e144c3 di SIN-HUB.

- Beranda lima tombol. Semua pintasan FileShare pengguna dihilangkan. Tombol operasional dan administrasi tetap tersedia.
- Artikel native dipertahankan bersama banner terpisah, posisi entitas UTF-16 diperbarui dan media storage disalin dengan caption aslinya.
- Tautan acak, kedaluwarsa, kuota atomik, password, pembatasan percobaan, konfirmasi, pencabutan dan audit perubahan.
- Pengiriman single, batch, CodeX dan Force Subscribe menggunakan pemeriksaan yang sama. Jurnal per item mendukung /resume tanpa mengulang status sukses atau tidak pasti.
- Backup sebelum migrasi, statistik dan pencarian pemilik. Jadwal lama tanpa bukti jenis pesan ditahan. /deletefile dan /deletebatch menonaktifkan tautan setelah konfirmasi.
- Tidak ada dependency atau variabel baru. Lihat README untuk dampak rollback. Logika transaksi KiPay dan hak akses produk tetap terpisah.

## SIN-HUB V1.1 — Interface & Navigation · 2 Januari 2027

Perubahan dari V1.0 (`38a84cb`) pada branch `SIN-HUB`.

- Beranda enam tombol dan sapaan WIB, template lama, banner per halaman dan navigasi yang melindungi invoice. /start tanpa parameter tetap mengirim pesan baru.
- /profile menampilkan identitas, tanggal bergabung, VIP, wallet dan statistik pesanan berdasarkan pengguna. Riwayat memuat lima transaksi per halaman dengan detail, indikator dan tombol kembali.
- Refresh dan district:track membaca data lokal. Verifikasi KiPay memiliki tombol tersendiri yang menggunakan alur verifikasi dan pengiriman V1.0. File dalam payment/ tidak berubah.
- Katalog enam produk per halaman, pilihan BORONG lintas halaman dan penanganan checkout dari caption foto. File Share menampilkan durasi auto-delete dan pilihan sesuai hak akses.
- V1.0 hanya menyediakan kontak bantuan. V1.1 mempertahankan kontak tersebut dan menambahkan lima kategori, konfirmasi, notifikasi admin, penyimpanan laporan dan /reports.
- Migrasi aditif menambah hub_reports serta indeks pencarian pesan QRIS dan instruksi. Tidak ada perubahan nilai transaksi atau saldo saat migrasi. Tidak ada dependency runtime atau variabel konfigurasi baru.
- Ditambahkan 18 tes offline untuk antarmuka, navigasi, checkout, isolasi akses, laporan, banner dan kompatibilitas. Tes Telegram dan KiPay memakai mock. RAM 1 GB, perangkat pengguna, webhook publik, dan bot produksi belum diuji langsung.

## SIN-HUB V1.0 — Foundation & Stability · 2 Januari 2027

Audit dilakukan terhadap branch `SIN-HUB` pada commit `8e8b4b3`. Ruang lingkup mencakup alur polling dan callback, media dan deep-link, Force Subscribe, menu, banner, template, produk, SQLite, cashback, KiPay, testimoni, kontrol admin, dependensi, dokumentasi, workflow CI dan pengujian.

### Perbaikan

- Menghapus konflik registrasi /admin dan menyambungkan /adminhelp. Memulihkan tabel akun default dan reset template, serta membaca ID pesan dari respons JSON untuk template native.
- Membatasi upload batch ke admin, mengabaikan media grup dan membersihkan permintaan link sebelumnya saat pengguna membuka link lain sebelum verifikasi.
- Mengganti timer terpisah dengan antrean persisten untuk auto-delete. Lock menu dilepas ketika tidak digunakan lagi. Backup dan pemeriksaan integritas dipindahkan ke thread. Broadcast membaca penerima bertahap dan dapat dibatalkan ketika berjalan.
- Memvalidasi nominal integer, referensi order dan ID transaksi secara konsisten. Menonaktifkan redirect HTTP KiPay, membatasi gambar QR hingga 2 MiB dan menambahkan dukungan SERVER_PORT.
- Menyatukan penyimpanan invoice dan pemasangan ke order dalam satu transaksi. Mengunci penulisan sebelum validasi stok serta transisi pembayaran. Membatasi klaim pengiriman ke invoice paid yang sesuai. Menyatukan pencatatan penjualan dengan penyelesaian order. Kegagalan testimoni lokal tidak membatalkan pengiriman.
- Menambahkan log JSON dengan penyamaran kredensial yang dikonfigurasi, pembatasan laju, pengecekan kepemilikan chat dan pencatatan error handler. Tidak ada penambahan dependensi.
- Migrasi aditif menambahkan pending_deletions dan indeks waktu jatuh tempo, referensi file batch, menu, order pengguna, item dan event. Skema deep-link lama dipertahankan.

### Pengujian dan batas audit

Lima kegagalan awal terkait welcome dan reset direproduksi dari 200 tes. Ditambahkan 13 tes offline untuk registrasi, navigasi, otorisasi, migrasi salinan SQLite sintetis, backup, restart, antrean, transaksi bersamaan, rollback, webhook bertanda tangan, pengiriman dan timeout. Lihat README untuk menjalankan suite.

Belum diuji pada database produksi, akun Telegram langsung, KiPay sandbox eksternal, routing hosting atau batas RAM 1 GB. SQLite untuk operasi singkat masih sinkron. Verifikasi membership per channel dan pengiriman batch panjang dapat menambah latensi. Pantau ukuran database dan direktori backup. Telegram dan SQLite tidak berbagi transaksi atomik. Rekonsiliasi invoice yang terputus dan hasil kirim ambigu masih memerlukan pemeriksaan. Menu baru, fitur lanjutan dan otomasi rekonsiliasi terjadwal berada di luar V1.0.
