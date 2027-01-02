# SIN-HUB · Aturan permanen mulai V1.2

Berlaku pada semua versi berikutnya sampai ada instruksi eksplisit baru dari pemilik.

## PRESERVE RICH MESSAGE

Gunakan set_txt.py dan rich_text_engine.py. Pertahankan payload native, blok artikel dan tabel, emoji premium beserta ID, entitas teks dan caption, offset UTF-16 setelah substitusi, format HTML, banner, media, gaya dan emoji tombol, serta konfigurasi admin. Jika edit tidak mendukung native, kirim ulang melalui metode native yang kompatibel. Dilarang meratakan konten menjadi teks biasa atau menimpa template admin saat migrasi.

## NO FILESHARE BUTTON ON USER MENU

Jangan tampilkan tombol FILE SHARE, MY FILES, FILE MANAGER, UPLOAD FILE, BATCH FILE, DOWNLOAD CENTER atau pintasan dashboard FileShare pada seluruh menu pengguna, bantuan, navigasi dinamis maupun Mini App. Pertahankan unggahan admin di chat pribadi, perintah, tautan lama, tombol operasional batch, konfirmasi, Force Subscribe, pengiriman serta kontrol admin.

## Verifikasi

Kerjakan di SIN-HUB. Pertahankan isolasi pembayaran dan FileShare. Uji migrasi pada salinan, gunakan mock Telegram dan KiPay sandbox. Jalankan compileall, unittest discover -s tests dan pytest termasuk tests/test_advanced_share.py dan tests/test_hub_ui.py. Jangan menyimpan kredensial, database, backup atau password dalam Git.

## SIN-HUB V1.3 — Digital Store Evolution

- Pertahankan lima tombol beranda dengan susunan 2–2–1. LIST VIP dan BORONG VIP, PROFIL dan RIWAYAT ORDER, lalu HELP / CUSTOMER SERVICE. Letakkan fitur toko di dalam halaman tersebut. Callback FileShare lama kembali dengan aman tanpa membuka dashboard pengguna.
- Gunakan set_txt.py, rich_text_engine.py, sin_banners.py dan keyboard_layout.py. Sertakan blok dinamis dan keyboard dalam artikel native yang sama. Jangan meratakan artikel, tabel, emoji atau entitas ketika berpindah halaman. Pisahkan foto sampel dari konten delivery.
- Katalog membaca SQLite per halaman. Gunakan district_store untuk harga, aturan voucher dan kuota. LIST VIP memakai konfirmasi pribadi. BORONG VIP memakai keranjang persisten. Jangan memotong keranjang karena umur, membatalkan pesanan atau mengganti mode.
- Hitung rupiah dalam integer. Validasi ulang semua nilai di transaksi penulisan. Satu token ringkasan berarti satu order. Pertahankan nominal yang disepakati, wallet lama dan verifikasi KiPay. Jangan lepaskan reservasi pada cancellation_requested atau mengulangi pengiriman yang hasilnya belum pasti.
- Perubahan admin toko memerlukan ADMIN_IDS, chat privat, pratinjau, konfirmasi pemilik dan audit. Migrasi bersifat aditif dan dapat diulang. Uji konkurensi, restart, notifikasi opt-in, artikel native dan ketiadaan tombol FileShare dengan tests/test_store_evolution.py bersama seluruh suite lama. Gunakan mock dan data sementara tanpa transaksi produksi.
