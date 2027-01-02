# Pratinjau SIN-HUB V1.1

Contoh teks dan urutan tombol dari pengujian lokal menggunakan akun simulasi. Nama, ID, produk, saldo dan pesanan di bawah hanya data uji. Telegram menentukan font, lebar kolom dan warna. Tanda · di antara tombol menunjukkan satu baris.

## Beranda

~~~text
S I N - H U B

Halo, Ayu! ✨
Selamat malam dan selamat datang di SIN-HUB.

┌──────────────┬──────────────┐
│ AKUN         │ INFO         │
╞──────────────╪──────────────╡
│ USER ID      │ 42           │
├──────────────┼──────────────┤
│ STATUS       │ 2 VIP        │
├──────────────┼──────────────┤
│ SALDO        │ Rp0          │
└──────────────┴──────────────┘

Silakan pilih layanan di bawah ini.
~~~

- **👑 LIST VIP** · **🛒 BORONG VIP**
- **👤 PROFIL** · **📦 RIWAYAT**
- **📁 FILE SHARE**
- **💬 HELP / CUSTOMER SERVICE**

## Profil

~~~text
👤 PROFIL SAYA

Ayu · @ayu_uji
User ID · 42
Bergabung · 02/01/2027 · 21.18 WIB

Keanggotaan
👑 VIP aktif · 2
💰 Cashback · Rp0

Statistik
Total pesanan · 1
Pesanan lunas · 0
Total belanja · Rp0
~~~

- **👑 VIP Saya** · **📦 Riwayat**
- **💰 Cashback**
- **🔄 Refresh** · **🏠 Home**

## VIP Saya

~~~text
👑 VIP SAYA

• VIP Studio
• VIP Lounge
~~~

- **⬅️ Kembali** · **🔄 Refresh**
- **🏠 Home**

## Cashback

~~~text
💰 CASHBACK

Saldo · Rp0

Aktivitas terakhir
Belum ada aktivitas cashback.
~~~

- **⬅️ Kembali** · **🔄 Refresh**
- **🏠 Home**

## Riwayat

~~~text
📦 RIWAYAT PESANAN

Total pesanan · 1
Lunas · 0    Menunggu · 1

Pilih pesanan untuk melihat detail.
~~~

- **🟡 SD-01AABBCCDD · Rp12.500**
- **🔄 Refresh** · **🏠 Home**

## Detail pesanan

~~~text
📦 DETAIL PESANAN

ID: SD-01AABBCCDD
Status: MENUNGGU PEMBAYARAN

Rincian produk
• VIP Studio × 1 — Rp12.500

Subtotal: Rp12.500
Diskon: Rp0
Total pembayaran: Rp12.500

Pembayaran
ID Transaksi: SBX-SD-01AABBCCDD
Nominal invoice: Rp12.501
Status gateway: PENDING
Kedaluwarsa: Belum tersedia

PROGRES 3/7
✅ Pesanan dibuat
✅ Membuat invoice
🔄 Menunggu pembayaran
▫️ Pembayaran diverifikasi
▫️ Menyiapkan produk
▫️ Mengirim produk
▫️ Pesanan selesai

Aktivitas terakhir
• 02/01/2027 · 21.18 WIB — Menyiapkan invoice: Order dibuat; invoice sedang disiapkan.
• 02/01/2027 · 21.18 WIB — Menunggu pembayaran: Invoice QRIS berhasil dibuat.
~~~

- **💳 Verifikasi KiPay**
- **⬅️ Kembali** · **🔄 Refresh**
- **🏠 Home**

## LIST VIP

~~~text
🛍️ LIST VIP
Pilih produk yang ingin kamu pesan.

Periksa foto sampel dan konfirmasi harga sebelum membayar.
~~~

- **VIP Studio · Rp12.500**
- **VIP Lounge · Rp12.500**
- **🔄 Refresh** · **🏠 Home**

## Konfirmasi produk

~~~text
🛒 KONFIRMASI PEMBELIAN

📦 Produk: VIP Studio
💰 Harga: Rp12.500
👛 Saldo Cashback: Rp0

Pilih metode pembayaran. Penggunaan cashback bersifat opsional.
~~~

- **💳 BAYAR NORMAL**
- **❌ Batal** · **🏠 Home**

## BORONG VIP

~~~text
🛒 BORONG VIP

Dipilih · 1 produk
Total · Rp12.500

Tekan produk untuk mengubah pilihan.
~~~

- **✓ VIP Studio · Rp12.500**
- **VIP Lounge · Rp12.500**
- **Kosongkan pilihan**
- **Lanjut checkout**
- **🔄 Refresh** · **🏠 Home**

## File Share pengguna

~~~text
📁 FILE SHARE

Bagikan file melalui tautan pribadi.

⏳ File kiriman dijadwalkan terhapus setelah 2 jam. Tautan bisa dipakai kembali.

Buka tautan dari admin untuk menerima file tunggal atau batch. Hanya admin dapat mengunggah.
~~~

- **📖 Panduan**
- **🏠 Home**

## Panduan

~~~text
📖 PANDUAN FILE SHARE

1. Buka tautan file atau batch.
2. Bergabunglah ke channel wajib bila diminta, lalu tekan CHECK SUBSCRIPTION.
3. Akses file dalam 2 jam. Perlindungan konten mengikuti pengaturan admin.
~~~

- **⬅️ Kembali** · **🏠 Home**

## Pusat bantuan

~~~text
🎧 PUSAT BANTUAN

Pilih kategori bantuan yang kamu perlukan.
~~~

- **💳 Kendala pembayaran**
- **👑 Kendala VIP**
- **📦 Kendala pesanan**
- **📁 Kendala File Share**
- **🐞 Laporkan bug**
- **Hubungi admin**
- **🏠 Home**

## Tulis laporan

~~~text
📦 Kendala pesanan

Jelaskan kendala dalam satu pesan teks, maksimal 1.000 karakter. Sertakan ID pesanan bila ada. Jangan kirim PIN, token atau kata sandi.
~~~

- **❌ Batal**

## Konfirmasi laporan

~~~text
📦 Kendala pesanan

Pesanan saya masih menunggu pembayaran. Bisa dibantu?

Kirim laporan ini ke admin?
~~~

- **✅ Kirim laporan**
- **❌ Batal**

## Status laporan

~~~text
✅ Laporan #1 terkirim ke admin.

🎧 PUSAT BANTUAN

Pilih kategori bantuan yang kamu perlukan.
~~~

- **💳 Kendala pembayaran**
- **👑 Kendala VIP**
- **📦 Kendala pesanan**
- **📁 Kendala File Share**
- **🐞 Laporkan bug**
- **Hubungi admin**
- **🏠 Home**

## File Share admin

~~~text
📁 FILE SHARE

Bagikan file melalui tautan pribadi.

⏳ File kiriman dijadwalkan terhapus setelah 2 jam. Tautan bisa dipakai kembali.
~~~

- **📤 Upload file**
- **📦 Batch file**
- **📖 Panduan**
- **🏠 Home**

## Upload file

~~~text
📤 UPLOAD FILE

Kirim media atau dokumen di chat ini. Bot akan menyimpan file dan mengirim tautannya.
~~~

- **⬅️ Kembali** · **🏠 Home**

## Batch

~~~text
📦 Mode batch aktif. Kirim file satu per satu, lalu tekan Selesai.
~~~

- **📤 Tambah file**
- **✅ Selesai**
- **❌ Batal**

## Laporan admin

~~~text
#1 · 📦 Kendala pesanan
Ayu · @ayu_uji · 42
02/01/2027 · 21.18 WIB

Pesanan saya masih menunggu pembayaran. Bisa dibantu?

Admin menerima notifikasi: 1
~~~

- **🏠 Home**
