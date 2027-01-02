# SIN-HUB V1.3 — Digital Store Evolution

Panduan rilis SIN DISTRICT untuk branch **SIN-HUB**, 3 Januari 2027. Kode toko memakai satu aplikasi python-telegram-bot, SQLite yang sama dengan FileShare dan wallet, serta gateway QRIS KiPay. Tidak ada pengisian stok, produk, promo atau saldo otomatis saat upgrade.

## Cakupan rilis dan audit

| Versi | Status pada branch |
| --- | --- |
| V1.0 · 38a84cb | Guard chat privat, operasi SQLite, validasi webhook dan klaim pengiriman tetap digunakan. |
| V1.1 · 3e144c3 | Profil, status VIP, riwayat, tracker dan dukungan pelanggan tetap tersedia. |
| V1.2 · e2b219a | Backend unggahan privat, single, batch, CodeX, kebijakan tautan, Force Subscribe, proteksi, auto-delete dan pemulihan tetap tersedia. Tidak ada dashboard FileShare pengguna. |
| Perbaikan a0cb1e7 dan e361a43 | Artikel, teks halaman dan tombol dikirim bersama. Template yang disimpan owner tetap menjadi sumber judul dan teks kustom. |
| V1.3 | Katalog, keranjang, konfirmasi tagihan, voucher, promo, favorit, notifikasi opt-in, rekomendasi dan alat admin. |

Audit menemukan dua jalur checkout terpisah, pembersihan keranjang setelah tujuh hari, callback lama dengan daftar terbatas, pembatalan yang dapat menghapus pilihan mode lain, serta risiko pesan pengiriman terlalu panjang. Jalur baru memakai satu ringkasan tervalidasi. Pilihan yang menjadi tidak tersedia masih dapat dilihat dan dihapus dari keranjang. Nominal invoice tidak boleh berbeda tanpa rincian yang sah. Kuota promo dan voucher tidak bergantung pada isi memori proses.

### Peta perubahan

| Berkas baru | Fungsi |
| --- | --- |
| [district_store.py](../district_store.py) | Migrasi, katalog, penentuan harga, voucher, validasi dan ringkasan transaksi. |
| [district_ui.py](../district_ui.py) | Navigasi toko, pencarian, detail, sampel, keranjang dan checkout. |
| [district_admin.py](../district_admin.py) | Perintah, pratinjau, konfirmasi, audit dan laporan toko. |
| [district_alerts.py](../district_alerts.py) | Satu worker notifikasi stok persisten. |
| [tests/test_store_evolution.py](../tests/test_store_evolution.py) | 33 tes integrasi V1.3 dengan SQLite sementara, Telegram dan KiPay tiruan. |
| docs/SIN_HUB_V1_3.md | Panduan rilis ini. |

| Berkas yang diubah | Perubahan |
| --- | --- |
| bot.py, sin_runtime.py | Startup, shutdown dan pemisahan input pencarian atau voucher dari alur lain. |
| sin_district.py, sin_fileshare_db.py | Integrasi skema, cart, konfirmasi, validasi invoice, pengiriman per bagian dan backup sebelum migrasi. |
| sin_hub.py, set_txt.py, sin_banners.py | Menu, artikel native, placeholder, keyboard, banner dan foto sampel. |
| sin_product_admin.py, admin_help_center.py | Registrasi perintah, detail produk, audit dan HELP STORE. |
| tests/test_hub_ui.py, tests/test_sin_district.py | Ekspektasi disesuaikan dengan konfirmasi dua tahap, pagination yang dapat dikonfigurasi, kode unik invoice dan keranjang persisten. |
| AGENTS.md, README.md, CHANGELOG.md | Aturan permanen, petunjuk dan riwayat upgrade. |

Tidak ada perubahan pada modul payment/, requirements.txt atau struktur storage media. Perubahan skema toko dilakukan di file database bersama. Branch main berada di luar lingkup rilis ini.

## Panduan pengguna

Beranda memuat lima tombol. Baris pertama berisi **LIST VIP** dan **BORONG VIP**. Baris kedua berisi **PROFIL** dan **RIWAYAT ORDER**. Baris ketiga berisi **HELP / CUSTOMER SERVICE**. Favorit juga bisa dibuka dari profil.

| Perintah yang dipertahankan | Penggunaan |
| --- | --- |
| `/start`, `/district` | Buka beranda. Parameter tautan lama tetap diproses melalui /start. |
| `/profile`, `/order` | Buka profil atau riwayat akun sendiri. |
| `/voucher KODE` | Terapkan kode pada ringkasan aktif, detail LIST VIP atau pilihan BORONG VIP. Tombol Gunakan voucher membuka input yang sama. |
| `/mycashback`, `/cashback`, `/cashbackhistory` | Lihat saldo, aturan program atau aktivitas wallet. |
| `/cancel` | Keluar dari input aktif. Untuk membatalkan tagihan gunakan tombol pada invoice. |

Tidak ada perintah pengguna baru. Buka fitur melalui katalog atau profil.

- **Cari produk** menerima 1–64 karakter selama lima menit. Pencarian parsial dan tanpa membedakan kapital mencakup nama, ID, kategori dan kata kunci. Pemilihan filter dan pencarian tersimpan terpisah untuk kedua mode. Reset pencarian mempertahankan filter dan sebaliknya.
- **Filter & urut** menyediakan semua, tersedia, diskon, baru, terlaris dan favorit. Urutan meliputi harga dua arah, nama dua arah, terbaru dan terlaris. Hari ini dihitung dari tengah malam WIB. Periode 7 dan 30 hari menggunakan jendela bergerak. Sepanjang waktu mencakup seluruh riwayat yang terverifikasi.
- **Favorit** menyimpan harga ketika produk ditambahkan. Tanda ↕ menunjukkan perubahan harga, nominal lama muncul di detail. Favorit tidak menahan stok. Produk yang tidak lagi aktif atau disembunyikan tidak ditawarkan. Produk yang kehabisan stok tetap bisa dibuka.
- **Rekomendasi** menampilkan paling banyak tiga pilihan. Urutan mempertimbangkan kategori, pembelian sendiri, penjualan dan selisih harga. Produk nonaktif, tersembunyi, habis atau sedang dilihat tidak disertakan. Produk sekali beli diperiksa terhadap order akun dan status keanggotaan Telegram.
- **Beritahu saya** merupakan langganan sekali kirim per akun dan produk yang stoknya kosong. Pengguna dapat berhenti sebelum pengiriman atau lewat tombol pada notifikasi. Setelah pemberitahuan sukses, pengguna dapat berlangganan lagi bila stok habis.
- **LIST VIP** hanya membeli satu produk. Konfirmasi detail berlaku 30 menit. Tidak ada kuantitas atau tombol kosongkan. **BORONG VIP** mendukung satu pilihan per produk lintas halaman. Pilihan tersimpan hingga dihapus sendiri atau QRIS untuk item yang dibeli berhasil dikirim. Pembatalan pesanan tidak menghapus keranjang lain.
- **Ringkasan** berlaku 15 menit. Memilih voucher atau cashback membuat ringkasan pengganti. Hanya tombol **Konfirmasi & bayar** yang memulai pembuatan invoice. Jangan bayar berdasarkan tangkapan layar. Jika ada biaya pembeli atau kode unik yang sah, tinjau total akhir sebelum membuka QRIS. Persetujuan juga dapat dilanjutkan dari riwayat.
- Jika status pembayaran belum jelas, gunakan **Verifikasi KiPay** dari detail pesanan. Refresh membaca data lokal. Mengirim foto atau menekan tombol tidak menetapkan order sebagai lunas.

## Pratinjau empat halaman

Hasil berikut diringkas dari keluaran handler dengan database uji sementara. Silver dan Gold hanya data pengujian. Tampilan produksi berasal dari produk dan desain milik admin. Layout akhir mengikuti klien Telegram.

### Katalog LIST VIP

**🛍️ LIST VIP**
Pilih produk yang ingin kamu pesan.

Kategori · Semua produk
2 produk · Halaman 1/1 · Semua

| Tombol produk, satu per baris |
| --- |
| Silver · Rp15.000 · Stok 5 · BARU |
| Gold · Rp20.000 · Stok 7 · PROMO |

Kontrol mencakup Cari produk, Kategori, Filter & urut, Favorit, Refresh dan Home. Tombol halaman tampil jika ada halaman lain.

### Detail produk

**Gold · #2**
Harga normal · Rp25.000
**Promo · Rp20.000**
Hemat Rp5.000 (20%)
Stok · 7 · Terjual 0

Tombol tersedia untuk Beli sekarang, Tambah favorit, Rekomendasi · Silver · Rp15.000, Kembali, Refresh dan Home. Lihat sample muncul bila admin sudah menetapkan foto sampel. Deskripsi, kategori, masa akses dan syarat berasal dari konfigurasi pemilik.

### Keranjang BORONG VIP

| Pilihan | Harga saat ini | Tindakan |
| --- | ---: | --- |
| Silver | Rp15.000 | Detail atau Hapus |
| Gold | Rp20.000 | Detail atau Hapus |

Subtotal normal Rp40.000, diskon produk Rp5.000, voucher HEMAT Rp3.000 dan cashback Rp0. **Total bayar Rp32.000**. Gunakan voucher, Lepas voucher dan Checkout ditampilkan pada baris tersendiri.

### Checkout sesudah memilih cashback

| Ringkasan pesanan | Nilai |
| --- | ---: |
| Subtotal harga normal | Rp40.000 |
| Diskon produk | −Rp5.000 |
| Voucher HEMAT | −Rp3.000 |
| Cashback dipakai | −Rp2.000 |
| Saldo tersedia sebelum checkout | Rp2.000 |
| Sisa saldo sesudah pelunasan | Rp0 |
| Estimasi cashback dari konfigurasi uji | Rp0 |
| **Total bayar QRIS KiPay** | **Rp30.000** |

Pembeli dapat melepas voucher atau cashback, kembali, membatalkan ringkasan, atau memilih **Konfirmasi & bayar**. Kode unik dan biaya pembeli hanya dapat diketahui dari invoice KiPay. Jika jumlah bertambah, langkah **Setuju & lihat QRIS** memakai referensi yang sama.

## Panduan admin

Gunakan akun dalam `ADMIN_IDS` di chat pribadi. Buka **/adminhelp → HELP STORE**. Perintah perubahan toko baru memeriksa masukan dengan transaksi pratinjau yang dibatalkan, kemudian memerlukan persetujuan pemilik draf dalam lima menit. Konfirmasi mengulang validasi dan mencatat perubahan dalam transaksi yang sama. Draf tidak bertahan setelah restart. Tekan **Batal** atau gunakan `/cancel` untuk draf toko.

### Produk dan kategori

| Perintah baru | Fungsi |
| --- | --- |
| `/addcategory Nama \| Deskripsi \| Urutan` | Tambah kategori. Nama maksimal 48 karakter, deskripsi 400. Angka kecil tampil lebih dulu. |
| `/categories [halaman]` | Tampilkan ID dan status hingga 12 kategori per halaman. |
| `/editcategory ID \| Nama \| Deskripsi \| Urutan \| Aktif` | Ubah lima kolom, aktif bernilai 1 atau 0. |
| `/deletecategory ID` | Nonaktifkan kategori. Produk dan relasinya tetap ada. Aktifkan kembali dengan editcategory. |
| `/setcategory PID CID` | Hubungkan ID produk ke kategori aktif. Gunakan CID 0 untuk melepaskannya. |
| `/storemeta PID \| Kata kunci \| Durasi \| Syarat \| Urutan \| Ulang \| Tampil` | Atur metadata. Ulang dan Tampil bernilai 0 atau 1. Durasi adalah informasi tampilan, bukan jadwal pengeluaran anggota. |
| `/storetext detail PID` atau `/storetext category CID` | Balas artikel native, teks atau caption berformat. Periksa pratinjau sebelum menyimpan. |
| `/storebanner detail PID` atau `/storebanner category CID` | Balas foto untuk banner khusus. Bot menyimpan file_id Telegram. |
| `/storefind kata [\| halaman]` | Cari produk termasuk yang tidak aktif atau tersembunyi. |
| `/productstats PID` | Periksa harga normal, stok, order dan jumlah terjual yang cocok dengan pembayaran. |
| `/shopsize N` | Atur 1–12 produk per halaman. Default 8. |

Gunakan `/addproduct` atau `/district_addproduct` dengan urutan harga, ID chat, nama dan deskripsi yang dipisahkan tanda pipa. Bot harus berhak membuat undangan. Perintah `/products`, `/productid`, `/district_products [halaman]`, `/changeproduct ID`, `/deleteproduct ID`, `/district_stock ID STOK`, `/setproductbanner ID` dan `/deleteproductbanner ID` tetap tersedia. Penghapusan produk berupa arsip. Stok −1 berarti tanpa batas dan 0 berarti habis. Foto sampel terpisah dari banner detail dan tautan akses berbayar.

Gunakan `/settxt` untuk template global dan `/setbanner JENIS` untuk banner. Jenis halaman toko mencakup listvip, bulkvip, categories, filter, search, preview, cart, checkout, payment dan restock. Kunci sample memakai foto dari produk. `/bannerlist [halaman]` dan `/productbanners [halaman]` memuat 12 baris per halaman. Template spesifik didahulukan atas template halaman. Template lama tidak ditulis ulang oleh migrasi.

### Voucher

Perintah lama `/district_voucher KODE fixed|percent NILAI [MIN]` menerima opsi sesudah nominal. Nilai rupiah ditulis tanpa titik atau pecahan. Satu order memakai maksimal satu voucher. Contoh konfigurasi di bawah ini hanya menunjukkan sintaks dan tidak dijalankan saat startup.

```text
/district_voucher SIN20 percent 20 50000 cap=25000 max=100 user=1 first=1 start=2027-05-01T09:00 end=2027-05-08T09:00
/editvoucher SIN20 cat=3 first=0 active=1
/voucherstats SIN20
/offvoucher SIN20
```

Tiga perintah terakhir merupakan perintah baru. Opsi `pid` dan `cat` membatasi produk dan kategori. Nilai 0 menghapus pembatas tersebut. `max`, `user` dan `cap` membatasi kuota global, kuota per akun dan potongan maksimum. Nilai 0 berarti tanpa batas. `first=1` mensyaratkan tidak ada pesanan yang masih berjalan atau sudah dibayar. Gunakan `start=-` atau `end=-` untuk menghilangkan batas waktu. Edit juga menerima `type`, `value`, `min` dan `active`.

Diskon persentase dibulatkan ke bawah dalam rupiah. Minimum dan diskon hanya berlaku pada nilai produk yang memenuhi syarat setelah promo. Diskon tidak melebihi nilai tersebut. Kuota global menggabungkan used_count lama dengan order yang masih menahan kuota. Voucher tidak dibebankan dua kali ketika webhook diulang.

### Flash sale

| Perintah baru | Fungsi |
| --- | --- |
| `/flashsale PID HARGA MULAI SELESAI KUOTA USER GABUNG` | Buat promo di bawah harga normal. |
| `/editflash ID HARGA MULAI SELESAI KUOTA USER GABUNG` | Ubah dan aktifkan jadwal berdasarkan ID promo. |
| `/endflash ID` | Nonaktifkan promo. Harga invoice yang sudah ada tetap. |
| `/flashstats [ID]` | Lihat 10 promo terakhir atau satu ID beserta penjualan, reservasi dan sisa kuota. |

Contoh sintaks untuk produk yang telah terdaftar dengan harga normal lebih tinggi dari Rp20.000 adalah `/flashsale 2 20000 2027-05-01T09:00 2027-05-01T21:00 50 1 0`. Jam masukan dan tampilan menggunakan WIB. Database menyimpan UTC. Waktu mulai inklusif dan selesai eksklusif. KUOTA dan USER bernilai 0 bila tidak dibatasi. GABUNG 1 memperbolehkan voucher. Nilai 0 mengeluarkan produk promo dari perhitungan voucher. Jadwal aktif pada produk yang sama tidak boleh bertumpuk.

## Migrasi dan aturan transaksi

- Startup menambahkan tujuh tabel, yaitu district_categories, district_sales, district_preferences, district_favorites, district_alerts, district_quotes dan district_content. Relasi produk menggunakan ID yang ada. Kombinasi pengguna dan produk pada favorit serta notifikasi bersifat unik.
- district_products memperoleh category_id, keywords, terms, duration, position, visible dan repeatable. Produk lama tetap terlihat dalam Semua produk. district_vouchers memperoleh starts_at, ceiling, per_user, product_id, category_id dan first_only. Kolom expires_at dan penghitung penggunaan lama tetap dipakai.
- district_order_items menyimpan regular_price dan sale_id bersama unit_price yang disetujui. district_orders menambah checkout_mode, qr_consent dan delivered_units. Indeks meliputi katalog, jadwal, reservasi, item, sesi, dan antrean. Pengaturan store_page_size memakai tabel settings. Perubahan admin masuk district_product_audit.
- Tabel order dan item menjadi sumber reservasi voucher dan promo. Status creating_payment, awaiting_payment dan cancellation_requested menahan kuota. Pembatalan pelanggan menunggu hasil gateway. Kegagalan atau kedaluwarsa terverifikasi melepaskan stok serta reservasi. Pesanan yang telah dibayar memakai kuota sesuai snapshot.
- Konfirmasi dan pembuatan order memakai transaksi **BEGIN IMMEDIATE**. Token, pemilik, masa berlaku, harga, ketersediaan, keranjang, saldo dan aturan voucher diperiksa ulang. Perubahan memerlukan persetujuan baru. Kunci idempotensi mencegah dua order dari token yang sama. Panggilan Telegram dan KiPay dilakukan di luar transaksi.
- Total permintaan adalah harga sesudah promo dikurangi voucher dan cashback yang disetujui. Batas lokal Rp1.000–Rp100.000.000. Penggunaan cashback bersifat opsional, maksimal saldo bebas yang tetap menyisakan minimum QRIS. Wallet lama dan reservasi DEFERRED dipakai kembali. Tidak ada perubahan tarif program.
- Nominal gateway harus cocok dengan permintaan ditambah unique_code dan fee_amount bila fee_bearer bernilai customer. Selisih yang tidak dapat dijelaskan ditolak. Konfirmasi perubahan nominal memeriksa ulang transaksi yang sama ke KiPay. Webhook dan verifikasi manual tetap memeriksa identitas dan nominal sebelum pengiriman.
- Badge BARU memakai tujuh hari sejak produk dibuat. STOK TERBATAS berarti satu sampai tiga unit. TERLARIS menggunakan jumlah unit tertinggi yang positif pada periode pilihan. Data penjualan memerlukan kecocokan order, pemilik, referensi, nominal dan pembayaran paid. Status pesanan yang dihitung adalah paid, preparing, delivering, delivery_failed dan completed. Status lain tidak dihitung.
- Satu worker stok memproses satu pelanggan per siklus dengan jeda satu detik setelah pengiriman, 15 detik saat kosong. RetryAfter diikuti hingga tiga percobaan. Akun yang memblokir bot ditandai failed. Timeout ambigu dan proses sending yang terputus ditandai unknown untuk mencegah pengiriman ulang tanpa kepastian.
- Pengiriman order besar dibagi menjadi maksimal 20 unit per pesan dan diperkecil bila teks terlalu panjang. Invite disimpan sebelum dikirim. Progres dikomit sesudah masing-masing pesan sukses. Hasil Telegram yang tidak pasti memerlukan pemeriksaan manual sebelum retry.

## Deployment bot-hosting.net

1. Jalankan prosedur backup di bawah. Gunakan **satu** proses polling. Pertahankan direktori data, jalur SQLite dan ID channel lama. Pilih repo myfsll/XUAN-FILESHARE dan branch SIN-HUB.
2. Gunakan Python 3.12 seperti lingkungan pengujian lokal. Pasang paket dengan `python -m pip install -r requirements.txt` bila panel belum memasangnya. Perintah startup adalah `python -u bot.py`.
3. Pertahankan BOT_TOKEN, ADMIN_IDS, CHANNEL_ID, SIN_DB_PATH dan SIN_BACKUP_PATH. Pertahankan izin storage, keanggotaan, pembuatan undangan, konfigurasi premium dan template. Flag premium yang ada adalah SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS dan SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI.
4. Untuk uji integrasi gunakan bot, pengguna, channel, proyek dan kredensial uji terpisah. Gunakan PAYMENT_GATEWAY=kipay, KIPAY_MODE=sandbox, KIPAY_API_KEY dan KIPAY_WEBHOOK_SECRET dari proyek sandbox. Jangan jalankan worker uji dengan salinan berisi langganan pelanggan aktif atau mengarahkan webhook uji ke layanan produksi.
5. Teruskan HTTPS ke `/kipay/webhook` pada KIPAY_WEBHOOK_PORT atau SERVER_PORT. Periksa log startup, `/health`, `/dbcheck`, `/start`, `/profile`, `/adminhelp`, pencarian, voucher, tautan lama dan batch. Uji QRIS sandbox, webhook duplikat dan restart sebelum peluncuran produksi.

Tidak ada environment variable wajib baru dan tidak ada paket runtime tambahan. requirements.txt tetap memakai python-telegram-bot 22.8 dan aiohttp. pytest dan Ruff hanya alat pengembangan.

## Backup dan rollback

1. Gunakan `/backup` dan `/dbcheck` dari chat pribadi admin. Simpan backup secara aman di luar server. Hentikan proses lama sebelum mengubah kode. Sediakan ruang untuk basis data, WAL dan snapshot.
2. Ketika district_quotes belum ada, startup membuat pre-v13-*.sqlite3 di direktori database lama dan menjalankan quick_check. Backup memuat data pribadi dan tautan akses. Jangan unggah ke Git.
3. Untuk rollback, hentikan polling, tahan checkout baru dan simpan snapshot **terbaru** dengan SQLite Backup API. Catat semua order dan pembayaran yang berubah sejak snapshot awal. Pisahkan file database, WAL dan SHM dari versi yang berbeda.
4. Uji pemulihan kode dasar e361a43 dan backup sebelum V1.3 di lingkungan terisolasi. Kode lama tidak menegakkan aturan voucher baru, kuota promo, persetujuan nominal atau progres kirim. Rekonsiliasi seluruh perubahan order, wallet, stok, undangan dan kebijakan tautan sebelum membuka layanan. Jangan menimpa database yang aktif. Bila transaksi sudah berjalan, prioritaskan perbaikan maju dengan data terbaru.

## Verifikasi dan batasan

Pengujian menggunakan Python 3.12, database sementara, mode sandbox dan mock API. Jalankan pada salinan bersih tanpa kredensial produksi.

```bash
export KIPAY_MODE=sandbox
export SIN_DB_PATH="$(mktemp -d)/test.sqlite"
python -m compileall -q .
python -m unittest discover -s tests -v
python -m pytest -q
```

- Pengujian lokal mencakup 280 tes unittest dan 283 tes pytest dengan 27 subtes. Kedua jumlah tersebut tumpang tindih. Skenario toko meliputi 73 produk, konkurensi kuota terakhir, cashback lintas mode, klik berulang, penolakan invoice tidak valid, penerusan 55 undangan setelah kegagalan, webhook duplikat setelah restart, artikel dan emoji dengan offset UTF-16, banner, akses admin dan isolasi input.
- Migrasi diuji dua kali pada salinan database buatan kode e361a43. Pemeriksaan integrity_check dan foreign_key_check lulus. Database asli pengguna tidak diperlukan untuk uji ini. Regresi sebelumnya mencakup /start, /profile, /admin, /adminhelp, laporan, FileShare privat, batch, deep-link lama, Force Subscribe dan proteksi pengiriman.
- Uji kueri lokal dengan 5.000 produk dan 10.000 transaksi sintetis menunjukkan median sekitar 37 ms per halaman dan 31 ms untuk rekomendasi pada satu pengukuran lima putaran. Puncak RSS proses kueri sekitar 50 MiB. Angka ini tidak mengukur seluruh bot di hosting, latensi jaringan atau beban produksi.
- Pencarian substring dan agregasi penjualan tetap bergantung pada volume data. Ketersediaan metode native dan tampilan tombol premium perlu diuji pada bot dan klien Telegram yang digunakan. Tidak ada pengujian pembayaran sungguhan, hosting atau pengiriman kepada pelanggan produksi.
- Integrasi saat ini tidak memiliki void otomatis. Jika terjadi gangguan setelah KiPay menerima permintaan dan sebelum referensi lokal tersimpan, periksa transaksi di KiPay sebelum membuat invoice pengganti. Periksa status delivering yang terputus sebelum `/district_retry`. Jangan mengirim ulang akses yang sudah diterima pengguna.

**Usulan V1.4** adalah memperluas rekonsiliasi transaksi yang terputus, menampilkan antrean pengiriman ambigu bagi admin, serta mengukur latensi dan RAM penuh di staging. Perubahan V1.4 berada di luar rilis ini.
