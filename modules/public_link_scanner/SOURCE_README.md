# Telegram Public Link Scanner — Cloud Migration

## Arsitektur tanpa VPS
- Cloudflare Worker menerima Telegram webhook dan memicu GitHub Actions.
- GitHub Actions menjalankan Python + Telethon hanya saat scan diminta.
- Telethon memakai `StringSession` di memori; tidak membuat file session.
- Setelah scan, aplikasi memanggil logout dan memutus koneksi.

## Biaya dan privasi
- Disarankan repository GitHub **Private**. GitHub Free memberikan kuota Actions bulanan untuk private repositories; pemakaian di luar kuota dapat dikenai biaya. Atur billing/spending limit agar tidak ada pembelian tambahan.
- Standard GitHub-hosted runners pada repository publik gratis, tetapi source code dan metadata workflow dapat dilihat publik. Jangan ubah repo menjadi public hanya demi gratis.
- Cloudflare Workers Free memiliki batas penggunaan; setelah kuota terlampaui request dapat gagal.
- Bot webhook bisa menerima pesan terus-menerus, tetapi scan hanya berjalan ketika GitHub Actions runner tersedia. Ini bukan worker 24/7.

## Upload
Upload **isi folder paket ini** ke folder proyek yang sudah ada di repository GitHub. Izinkan GitHub mengganti file dengan nama sama. Jangan menghapus repository.

## GitHub Actions secrets
Settings → Secrets and variables → Actions → New repository secret:
- `BOT_TOKEN` — token BotFather.
- `TELEGRAM_API_ID` — dari https://my.telegram.org.
- `TELEGRAM_API_HASH` — dari https://my.telegram.org.
- `WORKER_INTERNAL_URL` — URL Worker, misalnya `https://nama-worker.username.workers.dev`.
- `WORKER_INTERNAL_SECRET` — secret acak panjang yang sama dengan `INTERNAL_SECRET` di Cloudflare.

## Cloudflare Worker setup
1. Buat Worker baru di dashboard Cloudflare.
2. Buat KV namespace, misalnya `SCAN_STATE`.
3. Pasang isi `cloudflare-worker/src/index.js` sebagai kode Worker.
4. Tambahkan KV binding dengan variable name `SCAN_STATE`.
5. Tambahkan Worker secrets/variables:
   - `BOT_TOKEN`
   - `TELEGRAM_WEBHOOK_SECRET`
   - `GITHUB_REPO` — format `owner/repo`.
   - `GITHUB_PAT` — fine-grained PAT dengan Actions: Read and write untuk repository ini.
   - `ALLOWED_USER_IDS` — ID Telegram pemilik bot.
   - `INTERNAL_SECRET` — sama dengan `WORKER_INTERNAL_SECRET` GitHub Actions secret.
6. Deploy Worker. URL default biasanya berbentuk `https://nama-worker.username.workers.dev`.
7. Daftarkan webhook Telegram dengan `setWebhook`, URL `https://<worker>/telegram/webhook`, dan `secret_token` yang sama dengan `TELEGRAM_WEBHOOK_SECRET`.
8. Kirim `/id` ke bot. Masukkan angka ID itu ke `ALLOWED_USER_IDS`, lalu deploy ulang Worker.

## Cara pakai
- `/scan` atau `/scan qr` — login melalui QR resmi Telegram. Pindai dari Telegram → Settings → Devices → Link Desktop Device.
- `/scan otp` — login dengan nomor telepon dan kode yang dikirim melalui metode pilihan Telegram. Masukkan nomor dalam format internasional, misalnya `+628...`.
- Saat bot menunggu OTP, `/resend` meminta kode pengganti melalui sesi login yang sama; gunakan hanya kode terbaru. Maksimal dua permintaan ulang per sesi. Jika permintaan login sudah kedaluwarsa di sisi Telegram, batalkan lalu mulai ulang.
- Jika akun memakai 2-Step Verification, bot akan meminta password 2FA setelah metode login berhasil.
- `/cancel` — batalkan saat bot sedang menunggu QR, nomor, kode, atau password 2FA.

## Batasan keamanan saat ini
- OTP dan password 2FA hanya diminta melalui chat privat bot yang dibatasi ke `ALLOWED_USER_IDS`. Pesan input dihapus sesegera mungkin (best effort), lalu nilainya dienkripsi saat disimpan sementara dan tidak dicatat ke log. Jangan pernah membagikan kode atau password kepada bot lain atau orang lain.
- Metode pengiriman kode ditentukan Telegram; bot tidak memaksa SMS. Kode ulang diminta pada sesi login Telethon yang sama agar hash permintaan dan OTP tetap berpasangan.
- QR hanya berlaku sementara; jangan bagikan QR.
- `StringSession` tidak ditulis ke disk. Logout dicoba dalam blok `finally`. Jika logout gagal, bot memberi peringatan agar sesi scanner dicabut dari Settings → Devices.
- Hanya user ID yang ada di `ALLOWED_USER_IDS` boleh menjalankan scan.

## Batas cakupan scan
- Profil username.
- Public channel/grup yang akun kelola dan yang muncul di dialog.
- Link `t.me` / `telegram.me` dan username `@...` yang ditemukan pada pesan.
- Riwayat dibatasi 300 pesan terbaru per dialog dan maksimal 80 dialog. Laporan mencantumkan batas ini; bukan seluruh riwayat akun sepanjang masa.
- Status `resolvable` berarti Telethon dapat me-resolve username saat scan. `unknown` bukan bukti link mati.
- Status creator/admin dicatat jika tersedia; menjadi admin tidak otomatis membuktikan pencipta asli.
