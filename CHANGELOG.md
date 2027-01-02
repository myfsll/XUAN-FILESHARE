# Changelog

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
