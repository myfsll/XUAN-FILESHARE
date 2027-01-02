# SIN-HUB · Aturan permanen mulai V1.2

Berlaku pada semua versi berikutnya sampai ada instruksi eksplisit baru dari pemilik.

## PRESERVE RICH MESSAGE

Gunakan set_txt.py dan rich_text_engine.py. Pertahankan payload native, blok artikel dan tabel, emoji premium beserta ID, entitas teks dan caption, offset UTF-16 setelah substitusi, format HTML, banner, media, gaya dan emoji tombol, serta konfigurasi admin. Jika edit tidak mendukung native, kirim ulang melalui metode native yang kompatibel. Dilarang meratakan konten menjadi teks biasa atau menimpa template admin saat migrasi.

## NO FILESHARE BUTTON ON USER MENU

Jangan tampilkan tombol FILE SHARE, MY FILES, FILE MANAGER, UPLOAD FILE, BATCH FILE, DOWNLOAD CENTER atau pintasan dashboard FileShare pada seluruh menu pengguna, bantuan, navigasi dinamis maupun Mini App. Pertahankan unggahan admin di chat pribadi, perintah, tautan lama, tombol operasional batch, konfirmasi, Force Subscribe, pengiriman serta kontrol admin.

## Verifikasi

Kerjakan di SIN-HUB. Pertahankan isolasi pembayaran dan FileShare. Uji migrasi pada salinan, gunakan mock Telegram dan KiPay sandbox. Jalankan compileall, unittest discover -s tests dan pytest termasuk tests/test_advanced_share.py dan tests/test_hub_ui.py. Jangan menyimpan kredensial, database, backup atau password dalam Git.
