# SIN-HUB V1.3 — Digital Store Evolution

Bot Telegram untuk SIN DISTRICT, VIP, profil, pesanan, bantuan dan distribusi berkas. Lihat [riwayat perubahan](CHANGELOG.md) serta [panduan deployment](#deployment-di-bot-hostingnet).

## Aturan permanen hingga versi terakhir

- **PRESERVE RICH MESSAGE**. Pertahankan payload native, artikel, tabel, entitas pesan dan caption, emoji premium beserta ID, HTML, format teks, gaya tombol, template dan banner admin. Gunakan set_txt.py. Placeholder native menyesuaikan offset UTF-16. Untuk artikel native yang tidak dapat diedit sebagai caption, bot mengirim foto terpisah dan artikel melalui sendRichMessage. Letakkan blok dinamis dan keyboard pada artikel native yang sama. Gunakan sin_banners.py untuk media dan set_txt.py untuk konten. Media storage menggunakan copy_message tanpa menimpa caption. Pastikan bot mendukung metode native sebelum mengaktifkan template tersebut.
- **NO FILESHARE BUTTON ON USER MENU**. Semua menu pengguna, bantuan, navigasi, keyboard dinamis dan Mini App mendatang harus bebas pintasan FileShare, My Files, File Manager, Upload File, Batch File dan Download Center. Pertahankan tombol operasional pada alur aktif, perintah, kontrol admin, deep-link, serta Force Subscribe. Perubahan kedua aturan ini memerlukan instruksi eksplisit pemilik. Lihat [AGENTS.md](AGENTS.md).

## SIN DISTRICT V1.3

Baca [panduan lengkap V1.3](docs/SIN_HUB_V1_3.md) untuk perintah admin, contoh layar, aturan promo, perubahan database, deployment dan rollback. Versi ini menggunakan database dan gateway yang sama. Tidak ada produk bawaan, promo otomatis, dependensi runtime baru atau perubahan konfigurasi wajib.

| Beranda | Tindakan |
| --- | --- |
| LIST VIP | Cari dan pilih satu produk. Lihat sampel bila tersedia, periksa detail, lalu buka ringkasan. |
| BORONG VIP | Pilih beberapa produk lintas halaman. Keranjang SQLite tetap ada setelah restart. |
| PROFIL | Lihat VIP, pesanan, saldo dan favorit pribadi. |
| RIWAYAT ORDER | Lihat detail, verifikasi pembayaran dan lanjutkan persetujuan nominal KiPay jika diperlukan. |
| HELP / CUSTOMER SERVICE | Kirim laporan atau hubungi layanan pelanggan. |

- Katalog menampilkan delapan produk per halaman secara default. Filter, pencarian dan urutan tersimpan per pengguna dan per mode. Pilih **Beritahu saya** pada produk habis untuk satu pemberitahuan ketersediaan.
- **Konfirmasi & bayar** memeriksa ulang keranjang, kepemilikan, stok, kuota, aturan produk, harga, voucher dan saldo. Ringkasan berlaku 15 menit. Bila KiPay menambahkan kode unik atau biaya pembeli, periksa total baru sebelum membuka QRIS. Satu invoice tetap dipakai.
- Admin menggunakan **/adminhelp → HELP STORE** di chat pribadi. Perintah perubahan toko V1.3 menyediakan pratinjau dan konfirmasi sekali pakai. Harga promo merupakan jadwal terpisah dari harga normal.
- Pada startup pertama dengan database sebelum V1.3, snapshot tervalidasi bernama `pre-v13-*.sqlite3` dibuat di samping database. Periksa ruang disk dan simpan backup di luar hosting. [Prosedur pemulihan V1.3](docs/SIN_HUB_V1_3.md#backup-dan-rollback) memperhitungkan saldo dan invoice aktif.

## Tautan dan perintah V1.2

Admin mengirim media dalam chat pribadi atau memakai /createbatch. Untuk pesan storage yang diteruskan, balas dengan /genlink. Kode adalah bagian sesudah ?start= pada tautan. Gunakan kode batch b_… untuk mengelola batch. Default permanen, tanpa password dan tanpa batas. Kode SQLite, b_ dan CodeX lama tetap dikenali. Kode storage lama tanpa pemilik hanya dapat dikelola admin. Jangan ganti CHANNEL_ID. Alias CodeX yang bertumpang tindih dengan sumber terproteksi dapat ditolak agar kebijakan tidak bisa dilewati.

| Perintah | Akses dan fungsi |
| --- | --- |
| /linkinfo KODE | Pemilik atau admin melihat metadata, waktu WIB, status dan kuota. |
| /setexpire KODE DURASI | Pilih 10m, 30m, 1h, 6h, 12h, 24h, 1d, 3d, 7d, 30d atau permanent. Waktu mulai ketika dikonfirmasi. |
| /setlimit KODE JUMLAH | Angka positif hingga 9 digit atau unlimited. Hitungan sukses sebelumnya tetap berlaku. |
| /setpassword KODE | Kirim 8–128 karakter lewat pesan privat berikutnya. Jangan memakai password akun lain. Pesan dihapus jika Telegram mengizinkan. |
| /removepassword KODE | Hapus perlindungan password. |
| /revoke KODE, /restore KODE | Nonaktifkan atau pulihkan akses. Masa berlaku dan kuota tetap berlaku. |
| /resume [SESI] | Tampilkan hingga lima sesi pribadi yang dapat diteruskan atau lanjutkan satu sesi setelah verifikasi ulang. |
| /filestats, /storageinfo | Statistik admin, estimasi byte dari metadata dan antrean penghapusan. Ukuran aktual kapasitas Telegram tidak tersedia. |
| /topfiles [HALAMAN], /deliveries [HALAMAN] | Peringkat pengiriman dan sesi bermasalah, sepuluh baris per halaman mulai dari 1. |
| /ownerfiles ID [HALAMAN] | Admin mencari kode berdasarkan ID pemilik. |

Perubahan kebijakan memerlukan hak pemilik atau ADMIN_IDS dan konfirmasi sekali pakai selama lima menit. Callback share:y dan share:n membawa nonce. Gunakan /cancel selama input password. Password disimpan sebagai hash scrypt dengan salt acak. Lima kesalahan per akun dan tautan dalam sepuluh menit memicu jeda sepuluh menit. Draf input dan konfirmasi hilang saat restart.

## Migrasi dan pemulihan V1.2

1. Ikuti [prosedur update](#deployment-di-bot-hostingnet). Tidak ada variabel atau dependency runtime tambahan. Sediakan ruang untuk backup dan WAL. Saat menjalankan kode V1.2 untuk pertama kali dengan database lama, bot membuat pre-v12-*.sqlite3 di sebelah database melalui SQLite Backup API dan memeriksa quick_check sebelum migrasi. Simpan salinan terenkripsi di luar hosting. Database memuat data pelanggan dan hash.
2. Migrasi transaksional menambah share_links, share_sessions, share_audit, share_failures, kolom status dan identitas item di delivery_events, penanda delivery di pending_deletions, dan indeks. Data waktu disimpan dalam UTC. Jumlah akses terverifikasi per tautan dihitung sejak V1.2. Riwayat lama dan penghitung batch lama tetap disimpan. Kunci welcome_message yang sudah pensiun diarsipkan terpisah dari template aktif.
3. Satu proses polling menjalankan paling banyak empat sesi sekaligus, satu per pengguna. Setiap sesi mengirim berurutan. Reservasi memakai BEGIN IMMEDIATE. Batch memakai satu akses pada sukses pertama. Kegagalan pasti tanpa sukses melepaskan reservasi. RetryAfter mengikuti waktu tunggu Telegram dengan batas tiga percobaan per item. Untuk jeda panjang, lanjutkan lewat /resume. Periksa /deliveries setelah restart. PROCESSING yang terputus menjadi UNKNOWN. Verifikasi penerimaan bersama pengguna sebelum memutuskan tindakan manual. Item UNKNOWN tidak dikirim ulang dan reservasi yang belum terhitung tetap ditahan.
4. Jadwal baru mengikuti DELETE_AFTER dalam detik, hanya untuk pengiriman privat yang tercatat sukses. Worker memproses 25 jadwal per siklus. Entri sebelum V1.2 tanpa bukti jenis pesan ditahan karena antrean lama juga memuat instruksi pembayaran. File yang telanjur terkirim mungkin perlu dihapus sendiri oleh penerima. Sumber storage serta item batch batal tetap tersimpan.
5. Jika rollback diperlukan, hentikan bot dan ambil snapshot terbaru terlebih dahulu. Versi V1.1 tidak menegakkan kebijakan V1.2 dan tidak memfilter jadwal lama. Jangan membuka akses publik dengan kode lama selama ada tautan terbatas. Uji pemulihan pada salinan terisolasi, rekonsiliasi transaksi dan saldo sesudah snapshot, lalu periksa integritas dan izin sebelum membuka layanan. Jangan menimpa database aktif atau mencampur file WAL dari snapshot berbeda.

## Panduan pengguna dan admin

| Perintah | Fungsi |
| --- | --- |
| `/start` | Mengirim beranda baru. Parameter lama berupa kode file, batch, CodeX dan order tetap didukung. |
| `/profile` | Menampilkan profil pribadi, VIP aktif, saldo, favorit dan total belanja. |
| `/order` | Membuka riwayat terbaru, lima pesanan per halaman. |
| `/district` | Membuka kembali menu toko dengan mekanisme pesan V1.0. |
| `/cancel` | Membatalkan input pencarian, voucher, banner, draf toko, bantuan, password atau SET TXT yang aktif. |
| `/reports` | Admin membaca laporan terbaru, status notifikasi dan laporan sebelumnya. |
| `/admin`, `/adminhelp` | Membuka panel dan panduan admin. Alias bantuan lama tetap aktif. |
| `/settxt` | Daftar template. Pengeditan juga tersedia dari konfigurasi panel admin. |
| `/setbanner <jenis>` | Mengatur foto menggunakan ID file Telegram. Gunakan welcome, profile, fileshare, history, support, district, listvip, bulkvip, categories, filter, search, preview, cart, checkout, restock atau payment. |

### Perilaku halaman

- **Beranda** memakai sapaan Asia/Jakarta. Pagi mulai pukul 05.00, siang 11.00, sore 15.00 dan malam 18.00. Teks kustom tetap tersimpan. Template menerima `{first_name}`, `{full_name}`, `{username}`, `{user_id}`, `{greeting}`, `{vip_count}`, `{cashback_balance}` dan placeholder lama seperti `{NAME}` atau `{ID}`. Nilai VIP dan cashback berasal dari konteks beranda dan profil. Gunakan `/setwelcometxt` untuk beranda.
- **Profil** membaca tanggal pertama yang tersimpan, saldo wallet yang sama dan keanggotaan Telegram per channel produk aktif. Beberapa produk dalam satu channel dihitung sekali. Pemeriksaan dilakukan dalam kelompok maksimal empat. Jika pemeriksaan sebagian gagal, jumlah hanya mencakup keanggotaan yang terkonfirmasi.
- **Riwayat** mengurutkan pesanan terbaru lebih dahulu. Total belanja menghitung nilai order setelah diskon dan cashback satu kali per invoice yang cocok dan berstatus paid, dengan status pesanan paid, preparing, delivering, delivery_failed atau completed. Kode unik QRIS tidak masuk total belanja. Status pengiriman dapat berbeda dari status pembayaran. 🟢 selesai, 🟡 menunggu, 🔵 diproses, 🔴 gagal, ⚫ kedaluwarsa, ⚪ dibatalkan.
- **Refresh** hanya membaca status lokal. Pilih **Verifikasi KiPay** pada detail transaksi yang masih menunggu untuk meminta sinkronisasi gateway secara eksplisit. Hanya pembayaran terverifikasi yang dapat memicu pengiriman. Membuka beranda dari QRIS mempertahankan pesan invoice.
- **File Share** berjalan melalui perintah, media dan tautan. Upload dan batch tetap khusus admin. Gunakan chat pribadi dan penuhi Force Subscribe. Akses lama tidak berubah.
- **Pusat bantuan** menerima laporan pembayaran, VIP, pesanan dan bug. Kirim satu pesan teks hingga 1.000 karakter, periksa pratinjau, lalu pilih Kirim atau Batal. Hindari menulis kredensial. Draf aktif disimpan di memori hingga 10 menit, maksimal 256 sesi. Draf hilang saat restart. Laporan terkonfirmasi tersimpan di SQLite dan bisa dibaca admin meskipun notifikasi gagal.

### Rute tombol

| Callback | Tujuan |
| --- | --- |
| `district:menu`, `hub:home` | Beranda, tanpa membatalkan pesanan atau mengosongkan keranjang. |
| `district:listvip`, `district:bulk_vip`, `hub:listvip:N`, `hub:bulk:N` | Katalog delapan produk per halaman, dapat diatur melalui /shopsize. |
| `hub:item`, `hub:cancel`, `hub:pick`, `hub:clear` | Preview, batal konfirmasi, tentukan pilihan BORONG dan kosongkan pilihan. Tombol checkout lama juga melalui ringkasan. |
| `hub:profile`, `hub:cash`, `hub:vip:N` | Profil, aktivitas cashback dan keanggotaan. |
| `district:history`, `district:track:REF`, `hub:orders`, `hub:detail`, `hub:part` | Riwayat dan detail lokal. Asal h atau p dan nomor halaman disimpan dalam tombol untuk navigasi setelah restart. |
| `hub:verify` | Verifikasi eksplisit pesanan milik pengguna. |
| `hub:files`, `hub:guide`, `hub:upload`, `hub:batch` | Tombol lama kembali ke beranda. |
| `district:help`, `hub:report`, `hub:send`, `hub:stop`, `reports:N` | Bantuan, draf, konfirmasi, batal dan pembacaan laporan khusus admin. |

Nomor halaman dimulai dari nol. Tautan lama dan callback LIST VIP, BORONG VIP dan pembatalan invoice tetap diterima. Tampilan warna tombol bergantung pada aplikasi Telegram.

Rute hub:s memisahkan listvip dan bulk untuk filter, pencarian, kategori, favorit, stok, voucher, cashback, ringkasan dan persetujuan nominal. Rute shopadmin memakai nonce terikat pada admin di chat pribadi.

### Riwayat upgrade V1.0 ke V1.1

Tidak ada environment variable atau dependency runtime baru. Startup menambahkan tabel `hub_reports` dan indeks `idx_order_qris` serta `idx_order_instruction`. Pertahankan direktori SQLite. Cek ruang disk, batasi akses backup karena berisi laporan pelanggan, dan gunakan satu instance polling. Sesudah update, uji juga `/profile`, `/order`, navigasi dari banner, serta satu laporan uji di bot sandbox.

## Deployment di bot-hosting.net

1. Jalankan `/backup` dari chat pribadi admin sebelum upgrade. Simpan salinan di tempat aman, jalankan `/dbcheck`, lalu hentikan instance lama. Pertahankan direktori data dan nilai `SIN_DB_PATH` lama. Backup juga memuat data pelanggan dan tautan akses.
2. Pilih repo `myfsll/XUAN-FILESHARE` dan branch `SIN-HUB`. Gunakan Python 3.12, instal dengan `python -m pip install -r requirements.txt`, lalu gunakan startup `python -u bot.py`. Jika panel sudah memasang requirements, cukup jalankan startup. Jangan menjalankan dua instance dengan token yang sama.
3. Isi `BOT_TOKEN`, `ADMIN_IDS` (ID numerik dipisah koma), dan `CHANNEL_ID` (ID channel storage privat). Gunakan disk persisten untuk `SIN_DB_PATH` dan `SIN_BACKUP_PATH` (default `data/backups`). Beri bot izin yang sesuai untuk akses storage, verifikasi keanggotaan dan pembuatan invite VIP.
4. Untuk pengujian terpisah gunakan token bot uji, database salinan, channel uji, `PAYMENT_GATEWAY=kipay`, `KIPAY_MODE=sandbox`, `KIPAY_API_KEY` dari proyek sandbox dan `KIPAY_WEBHOOK_SECRET` yang sesuai. Mode lokal saja tidak mengganti jenis akun gateway. Jangan gunakan kunci produksi dalam pengujian.
5. Arahkan HTTPS publik ke `/kipay/webhook`. Listener memakai `KIPAY_WEBHOOK_PORT`, lalu `SERVER_PORT`, lalu 8080. Tanpa API key atau secret, listener nonaktif. Aplikasi tidak menyediakan halaman web di root.
6. Periksa log, `/health`, `/start`, `/admin`, satu link lama, satu batch, lalu `/kipaytest 10000` dan `/kipaystatus <TRX_ID>` di sandbox. Simulasi hanya untuk transaksi SBX. Periksa ulang setelah restart.

## Operasi dan pemulihan

- Handler menerima interaksi di chat pribadi pemilik. Batas awal 12 update per 5 detik per akun dengan maksimal 4096 entri di memori. Admin membuat link, pengguna membuka link sesuai Force Subscribe. Gunakan channel storage khusus konten yang boleh dibagikan. Format CodeX lama dapat dihitung dari ID, sehingga token lama tidak cocok sebagai otorisasi VIP.
- Startup menambahkan tabel `pending_deletions` dan indeks tanpa mengganti database. Satu worker membaca maksimal 25 jadwal tiap siklus, melindungi menu aktif dan mencoba ulang hingga tiga kali pada gangguan jaringan. Jadwal yang sudah ada di memori versi lama tidak bisa dipulihkan.
- Broadcast memakai halaman 100 penerima. Broadcast terputus berstatus `partial` saat startup. Periksa `/broadcaststats` sebelum mengirim lagi.
- Untuk invoice yang masih pending, gunakan Verifikasi KiPay atau `/kipaystatus`. Selalu periksa gateway sebelum mengulang transaksi. Jika Telegram timeout saat pengiriman, periksa penerimaan akses terlebih dahulu. Gunakan `/district_retry <ORDER_REF>` hanya jika diperlukan. Status delivering memiliki masa tunggu 10 menit. Jika order terminal menerima pembayaran terlambat, admin perlu menanganinya secara manual.
- Rollback dilakukan dengan menghentikan bot, mencadangkan kondisi terbaru dan mengikuti [panduan rollback V1.3](docs/SIN_HUB_V1_3.md#backup-dan-rollback). Pertahankan data terbaru. Pulihkan backup lama hanya setelah rekonsiliasi transaksi baru.

## Verifikasi lokal

Jalankan dari salinan repo terpisah tanpa kredensial aktif. Tes menggunakan SQLite sementara dan mock.

```bash
python -m compileall -q .
SIN_DB_PATH="$(mktemp -d)/test.sqlite" python -m unittest discover -s tests -v
```

Untuk memasukkan tiga tes media berbentuk fungsi, jalankan juga `python -m pytest -q` di lingkungan pengujian terpisah yang memiliki pytest.

Detail audit dan batas pengujian tersedia di [CHANGELOG.md](CHANGELOG.md).

⚙️ CONFIGURATION

Set these environment variables in your hosting panel:

- `BOT_TOKEN`: Telegram bot token (keep private)
- `BOT_USERNAME`: bot username without `@` (optional; fetched automatically if omitted)
- `CHANNEL_ID`: numeric ID of the private file-storage channel
- `DELETE_AFTER`: seconds before deleting the delivered file from the user's chat (default: `7200`)
- `ADMIN_IDS`: comma-separated Telegram numeric user IDs allowed to manage the bot
- `SIN_DB_PATH`: optional SQLite path (default: `data/sin_fileshare.sqlite3`)

The bot must be an administrator in the private storage channel. SQLite stores reusable file-link mappings and required-channel configuration across restarts.


### KiPay QRIS adapter (sandbox foundation)

The repository includes a server-side KiPay adapter and a signed webhook receiver. Existing File Share upload, reusable links, batch delivery, Force Subscribe, admin tools, and SQLite data remain separate and are preserved.

Configure these hosting environment variables:

- `PAYMENT_GATEWAY=kipay` — selects the KiPay adapter.
- `KIPAY_MODE=sandbox` — sandbox-only test/simulation commands are enabled only when explicitly set.
- `KIPAY_API_KEY` — KiPay sandbox project API key.
- `KIPAY_WEBHOOK_SECRET` — webhook signing secret from the KiPay project.
- `KIPAY_BASE_URL=https://api.kipay.biz.id` — API base URL.
- `KIPAY_WEBHOOK_HOST=0.0.0.0`
- `KIPAY_WEBHOOK_PORT=8080` — use the port assigned/exposed by your hosting provider.

Set the webhook URL in the KiPay dashboard to the public HTTPS address of your bot host followed by `/kipay/webhook` (for example, `https://YOUR_PUBLIC_HOST/kipay/webhook`). The host must forward that public HTTPS route to the configured listening port. Do not expose the API key or webhook secret in GitHub or Telegram.

Admin sandbox commands:

- `/kipaytest <AMOUNT>` — create a sandbox QRIS invoice and show its QR image.
- `/kipaystatus <TRX_ID>` — fetch the latest status from KiPay and synchronize the local record.
- `/kipaysimulate <TRX_ID>` — simulate payment for an SBX transaction.

The webhook validates the KiPay HMAC-SHA256 signature and timestamp, fetches the transaction status server-to-server, checks the final amount, and applies status changes idempotently. Duplicate deliveries cannot mark a transaction paid twice. Sandbox payment tests do not deliver any product.

### Content protection

Admin controls:
- `/setprotection on` — enable Telegram protected content for future file deliveries.
- `/setprotection off` — disable protected content.
- `/protection` — show the current setting.

The setting is stored in SQLite and defaults to OFF. When enabled, single-file and batch deliveries use Telegram's `protect_content` option to restrict forwarding and saving through Telegram clients. This is a platform restriction, not DRM; it cannot prevent screenshots, screen recording, or capture using another device.

### User and batch management

- `/createbatch` — start a private, admin-only multi-file upload session
- Upload files one by one, then use **Tambah file**, **Selesai**, or **Batal**
- A batch link uses `?start=b_<token>`, remains reusable, and delivers items in upload order
- Default batch limit is 20 files; admins can set 1–100 with `/setbatchlimit <NUMBER>`
- Batch sessions expire after two hours; completed batch records persist in SQLite
- Batch access is gated by Force Subscribe just like existing single-file links

### Admin command groups

Admin-only commands are registered in `sin_admin.py`. Use `/help` as an admin to see the live command list:
- User: `/users`, `/userinfo`, `/ban`, `/unban`, `/banned`, `/userstats`
- File: `/files`, `/fileinfo`, `/searchfile`, `/deletefile`, `/storage`, `/cleanup`
- Batch: `/batches`, `/batchinfo`, `/deletebatch`, `/searchbatch`, `/batch_stats`, `/setbatchlimit`
- Broadcast: `/broadcast <TEXT>`, `/cancelbroadcast`, `/broadcaststats`
- Configuration: `/setlogchannel`, `/setmaintenance`, `/botinfo`
- Monitoring: `/stats`, `/uptime`, `/ping`, `/system`, `/activity`, `/logs`
- Database: `/backup`, `/dbstats`, `/dbcheck`, `/health`

Notes:
- `/broadcast <TEXT>` currently supports text payloads only and requires confirmation. FloodWait is retried; delivery results are recorded.
- `/setlogchannel` stores the configured ID, but automatic forwarding of logs is not yet wired.
- `/storage` reports file sizes recorded from uploaded Telegram metadata; it is not a Telegram cloud-storage quota measurement.
- `/deletefile` checks batch references and asks for confirmation before revoking the link. The source and index are retained.
- `/cleanup` clears expired in-memory batch sessions and retains the storage messages and private indexes.
- A hosting restart command is intentionally not exposed because restart behavior depends on the hosting supervisor.
- Keep the hosting volume persistent so the SQLite database and backups survive container replacement.

### Force Subscribe admin commands

- `/addchannel <CHAT_ID>` — add or update a required channel; bot must be an admin and be able to create invite links for private channels
- `/delchannel <CHAT_ID>` — remove a required channel
- `/channels` — list required channels
- `/testchannels` — test bot access and administrator status

Users must join every configured channel before using /start deep links or uploading files. API verification errors fail closed.

⚠️ Never expose your bot token in public repositories

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

▶️ RUN THE BOT

python bot.py  

✅ SIN - FILE SHARE is running...

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

⭐ SUPPORT THE PROJECT

<p align="center">
  <img src="https://img.shields.io/badge/⭐_Star-yellow?style=for-the-badge">
  <img src="https://img.shields.io/badge/🍴_Fork-orange?style=for-the-badge">
  <img src="https://img.shields.io/badge/🚀_Build-green?style=for-the-badge">
</p>



## XUAN-FILESHARE Welcome & SIN DISTRICT Store

The private /start command opens the SIN-HUB menu. The existing single-file, batch and CodeX routes still work. Admins can customize welcome templates. Support offers reports and a direct contact link.

SIN DISTRICT customer menu:
- **LIST VIP** — one-time product selection. The existing catalogue, products, prices, and single-selection behavior are preserved. Selecting a product opens a per-product sample preview and confirmation screen before the QRIS invoice is created. The confirmation is tied to the Telegram user, product ID, quoted price, and a 30-minute session; price and stock are revalidated in the same SQLite transaction that creates the order. There are no quantity controls or clear-selection button in this mode.
- **BORONG VIP** — independent multi-selection cart. Tapping a product toggles it on/off; selected buttons use green styling, unselected buttons use blue styling, and only this mode has **KOSONGKAN PILIHAN**.
- **PROFIL** — active memberships, wallet and favorites.
- **RIWAYAT ORDER** — customer order history and tracker.
- **HELP / CUSTOMER SERVICE** — contact support.

Menu layouts use up to two inline buttons per row (the original LIST VIP product catalogue remains one product per row). SIN DISTRICT, LIST VIP, and BORONG VIP each have independent optional banners. When a banner is absent, the bot falls back to a text menu. Banner records are keyed by banner type and (for product samples) the database `PRODUCT_ID`; they include the Telegram `file_id`, admin ID, and update timestamp. The image itself remains hosted by Telegram and is not committed to Git. Banner replacement is an upsert after a valid photo is received, so a failed upload does not remove the previous image.

The SQLite BORONG cart persists until explicit removal or QRIS delivery for the purchased items. LIST VIP uses a separate, expiring confirmation. Cancelling an order does not clear another cart. Checkout re-reads product active state, current price, and stock before reserving stock and creating a KiPay invoice.

Official Telegram inline button styling uses `primary` (blue), `success` (green), and `danger` (red). This project pins `python-telegram-bot==22.8`, which exposes the `InlineKeyboardButton.style` field. Styling is displayed only by supported Telegram clients (released after February 9, 2026); older clients show normal buttons.

Payment and fulfilment:
- Only an approved, revalidated summary can create a KiPay QRIS invoice.
- The webhook verifies the signed event, fetches the transaction from KiPay, checks the amount, and updates payment status idempotently.
- A verified payment triggers a unique Telegram invite link for each purchased unit. Links are limited to one member and expire after `DISTRICT_INVITE_TTL` seconds (default 86400). The bot must be an administrator of each destination channel/group.
- Failed invite creation is recorded, admin notifications are sent, and `/district_retry <ORDER_REF>` retries delivery without regenerating links already persisted for that order.
- Finite stock is reserved at checkout and released on invoice failure or verified expiry. A user cancellation is recorded as `cancellation_requested`; the invoice is not falsely marked void because this integration has no gateway void endpoint. The QRIS image is removed from the chat, and the store menu is shown again. A successful KiPay status wins over a concurrent cancellation request. Regression coverage exercises both pending-invoice cancellation navigation and a paid-webhook race during cancellation.
- Fixed and percentage vouchers support time windows, product or category scopes, usage limits, first purchase and caps. See the V1.3 guide.

Admin banner commands:
- `/setbanner welcome|profile|fileshare|history|support|district|listvip|bulkvip|categories|filter|search|preview|cart|checkout|restock|payment` — request and save a replacement menu photo.
- `/bannerlist` — list configured banners and update metadata.
- `/deletebanner <TYPE>` — remove a menu banner.
- `/setproductbanner <PRODUCT_ID>` — save a sample photo for a database product.
- `/deleteproductbanner <PRODUCT_ID>` — remove a product sample photo.
- `/productbanners` — list configured product sample photos.

Admin commands:
- `/district_addproduct HARGA | CHAT_ID | NAMA | DESKRIPSI`
- `/district_products`
- `/district_stock <PRODUCT_ID> <STOK|-1>` (`-1` means unlimited)
- `/district_orders`, `/district_order <ORDER_REF>`
- `/district_voucher CODE percent|fixed VALUE [MIN_TOTAL]`
- `/district_retry <ORDER_REF>`
- `/district_testimonial <ORDER_REF>`

Configure:
- `KIPAY_MODE=sandbox` or `KIPAY_MODE=production` explicitly.
- Existing KiPay API key, webhook secret, public HTTPS webhook routing, and `PAYMENT_GATEWAY=kipay` settings.
- `DISTRICT_INVITE_TTL=86400` (optional; minimum 300 seconds).
- Set the bot as admin in every Telegram channel/group used as a product destination.

Products are not preloaded with invented inventory. An administrator must add the actual product destination chat IDs and verify bot admin permissions before selling. Live payment and public HTTPS webhook connectivity must be tested with the merchant's real KiPay project before production use.

### Order tracker and delivery safety refinements

- The tracker has separate stages for order creation, invoice creation, waiting for payment,
  payment verification, access preparation, delivery, and completion.
- Failed invoice, expired invoice, cancelled order, and delivery failure each have a
  distinct terminal/warning marker.
- The customer **Verifikasi KiPay** button checks the current transaction status directly
  with KiPay, validates the amount, updates the local payment record, and starts
  fulfillment when payment is confirmed.
- The tracker displays the gateway transaction ID, invoice amount, gateway status,
  and invoice expiry when a payment record exists.
- Delivery uses an atomic database claim so a webhook and an explicit verification request cannot
  start two concurrent invite-generation jobs for the same order.
- Admin retry refuses to restart a delivery marked active for less than 10 minutes;
  stale deliveries can be reopened for manual retry.
- Sandbox transactions are rejected when `KIPAY_MODE=production`, and production
  mode rejects sandbox transaction identifiers.

### Admin Help Center and keyboard layouts

- Admin-only `/help` opens the categorized **SIN DISTRICT — ADMIN HELP CENTER**.
- Help categories are generated from the command handlers registered by the running application. Commands that are not registered are omitted, and empty categories are hidden.
- Every Help Center callback re-checks the caller against `ADMIN_IDS`; callback data uses the `admin_help:` namespace. The Help Center does not display credentials or secret values.
- Category pages provide command usage and descriptions, with navigation back to the Help Center or the SIN DISTRICT menu.
- Shared keyboard helpers in `keyboard_layout.py` arrange two-column and single-column rows. Telegram still determines button width from each label and the client viewport.
- SIN DISTRICT, LIST VIP, checkout, Force Subscribe, support-report, and Help Center layouts use the shared builders. BORONG VIP uses one button per row; multi-select, selected/unselected styles, clear, checkout, and back actions remain intact.
- If a configured menu banner cannot be sent, the menu falls back to a text message. The Help Center itself does not depend on banner configuration.

## Admin Help Center and keyboard layout

- Run `/help` from the bot's private chat as a configured admin. The command catalogue is not shown in groups.
- The Help Center builds its category pages from the application's registered command handlers, so unregistered commands are omitted.
- Help callbacks use the `admin_help:` namespace and re-check the current Telegram user against `ADMIN_IDS` on every interaction.
- Text and photo-caption messages are edited with the matching Telegram method; the Help Center does not depend on configured banners.
- Shared keyboard layout helpers are in `keyboard_layout.py`. BORONG VIP uses one button per row and retains multi-select, clear, checkout, and back actions.


### Supported media and private-chat-only uploads

File Share accepts Telegram photos, videos, animations/GIFs, audio, voice messages, round video notes, stickers, and documents (including arbitrary file extensions such as ZIP, PDF, APK, and archives). Links redeliver media using its matching Telegram media type; sticker and video-note messages are sent without captions because Telegram does not support captions for those methods.

**Important:** upload and batch-link creation are accepted only in the bot's private chat. Messages sent in groups or supergroups are ignored and are never forwarded to the storage channel or indexed, even if SIN FILESHARE is an administrator in that group. Use the bot's private chat to create links.
