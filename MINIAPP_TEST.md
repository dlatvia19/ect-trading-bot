# Tes Mini App (Telegram Web App) — 2026-11-23 ~02:20 WIB

Semua tes tanpa uang asli. Modal $10, Binance spot, paper_trading: true.
Mini App = dashboard web (artifact `enigma-trade-mini-app`) + poller yang
menangani pesan `web_app_data` dari Telegram.

## 1. Mini App (web_static artifact)

- Dibangun sebagai artifact `enigma-trade-mini-app` ("Enigma Trade Mini App").
- Isi: header ENIGMA TRADE + modal paper $10 + status autopilot; 5 kartu
  pair (BTC/ETH/SOL/XRP/BNB USDT) dengan harga live + % 24j dari Binance
  public API (data-api.binance.vision, fallback api.binance.com), refresh
  tiap 15 detik; badge sinyal cepat client-side dari klines 15m (EMA 9/21 +
  RSI 14, LONG jika EMA9 > EMA21 dan RSI 45-70, selain itu WAIT) dengan
  label "sinyal cepat (perkiraan, bot tetap penentu)"; tombol besar
  🤖 Auto ON, ⏸️ Auto OFF, 📊 Scan Sinyal, 📈 Posisi & Paper Trades;
  tombol ✅ Ambil / ❌ Skip di kartu LONG; catatan "Mode paper — belum
  pakai uang asli. Modal $10, TP 0,7% / SL 0,5%, max 3 trade/hari."
- Tombol mengirim JSON via Telegram.WebApp.sendData:
  {action:"auto_on"|"auto_off"|"sinyal"|"paper"|"status"} dan
  {action:"take"|"skip", symbol, timeframe:"15m"}.
- Aman dibuka di luar Telegram: kalau Telegram.WebApp tidak ada, tampil
  notice "Buka lewat Telegram biar tombolnya nyambung ke bot", tidak crash.
- Tidak ada secret / API key di halaman. Tidak ada data palsu.

Status build: **SELESAI, sukses (v1 live, 02:20 WIB)**. Audit builder lolos
dua kali (pass, tanpa console error, tanpa overflow horizontal di mobile
390px). Screenshot mobile/desktop: header, status autopilot, notice
luar-Telegram, 5 kartu pair, tombol kontrol besar, catatan paper — sesuai
spec. Probe: klik 🤖 Auto ON dan 📊 Scan Sinyal berhasil tanpa error.
Catatan verifikasi: di sandbox audit, Telegram script dan Binance diblokir
egress lockdown, jadi yang terverifikasi di sana adalah jalur guard (pesan
belum-nyambung, tidak crash) dan status error jujur "gagal muat, coba
refresh" di tiap kartu. Yang belum bisa diverifikasi di sandbox: harga/
sinyal live dari Binance dan pengiriman sendData ke bot beneran — keduanya
hanya bisa dibuktikan saat halaman dibuka dari Telegram asli; kode fetch
(dengan fallback host) dan payload sendData sudah sesuai spec persis.
Tombol Refresh tidak terjangkau probe karena viewport, tapi fungsi refresh
terbukti dari timestamp "Update terakhir" yang terisi dan interval 15 detik.

## 2. Poller — handler web_app_data (13/13 PASS)

Perintah: `.venv/bin/python /tmp/test_miniapp.py` (tg.call di-mock;
autopilot_state.json & paper_trades.json di-backup dan dikembalikan,
tidak ada trade/state palsu tersisa)

- web_app auto_on → state ON + balasan "Autopilot ON" ✅
- web_app auto_off → state OFF + balasan "Autopilot OFF" ✅
- web_app status → balasan status autopilot ✅
- web_app paper → balasan daftar paper trades ✅
- web_app skip XRP → balasan "dilewatin" ✅
- web_app sinyal → ack "Lagi analisa" + hasil scan ✅
- web_app take XRP/USDT (live analyse, XRP LONG) → posisi paper terbuka
  XRP/USDT LONG + balasan konfirmasi + tombol [🔒 Tutup posisi] ✅
- web_app JSON rusak → balasan error ✅
- web_app aksi tak dikenal → balasan "tidak dikenal" ✅
- Callback inline lama tetap jalan setelah refactor (auto:on → state ON) ✅
- Routing di main loop: update message yang berisi `web_app_data`
  ditangani sebelum teks biasa; setiap aksi selalu dibalas di chat ✅
  (verifikasi: py_compile OK + tes handler di atas; tap asli dari HP
  user belum dites — butuh Mini App ter-publish + tombol menu terpasang.)

Refactor di poll_bot.py: logika auto/take/skip dipindah ke helper
set_auto() / do_take() / do_skip() yang dipakai bersama oleh
handle_callback (tombol inline) dan handle_web_app_data (Mini App) —
tidak ada duplikasi logika trading.

## 3. Poller setelah restart

- Poller lama PID 2824 dimatikan (dicek pgrep dulu), poller baru
  **PID 3736** jalan dengan nohup + venv trading-bot.
- Log bersih: `poll_bot starting… / getMe: enigmacircletradebot /
  autopilot thread started / [autopilot] loop jalan, auto=OFF, scan tiap 15 mnt`,
  tanpa traceback. Autopilot tetap OFF (default).

## 4. Yang masih pending (butuh persetujuan user)

- **Publish Mini App** (artifact.share) — TIDAK dilakukan di sini,
  butuh persetujuan satu tap dari user.
- **Pasang tombol menu bot** (setChatMenuButton dengan URL publik hasil
  publish) — baru bisa setelah publish, belum dilakukan.
- Tap asli dari Mini App di HP user (end-to-end: buka Mini App → tap
  tombol → balasan muncul di chat) — baru bisa dites setelah dua langkah
  di atas selesai.
- Live trading tetap OFF: paper_trading=true, tidak ada API key Binance.

## 5. Edit deep-link (v2) — 2026-11-23 ~02:26 WIB

Latar: `artifact.share` pada v1 DITOLAK karena halaman memuat script
dari telegram.org (integrasi eksternal tidak didukung sharing).
Perbaikan: script Telegram dicopot total, tombol jadi deep link.

### 5a. Halaman (artifact v2 live, 02:26 WIB)

- Grep pada index.html final (oleh builder): **nol** hasil untuk
  `telegram-web-app`, `Telegram.WebApp`, `sendData`, `WebApp.`,
  `tg-theme`, dan tidak ada satu pun tag `<script src=...>` — tidak ada
  script eksternal/CDN sama sekali. Fetch harga publik Binance
  (data-api.binance.vision, fallback api.binance.com) dipertahankan.
- Semua tombol aksi berupa link `<a href="https://t.me/enigmacircletradebot?start=<payload>">`
  (target _blank, rel noopener):
  Auto ON `start=auto_on`, Auto OFF `start=auto_off`, Scan Sinyal
  `start=sinyal`, Posisi & Paper Trades `start=paper`, Status
  `start=status`, Ambil `start=take_<SIMBOL>_15m` (mis. `take_XRPUSDT_15m`),
  Skip `start=skip_<SIMBOL>` (mis. `skip_XRPUSDT`). Link take/skip
  dibangun di JS dari simbol tanpa slash, hanya tampil di kartu LONG.
- Sisanya dipertahankan: header ENIGMA TRADE, modal paper $10, status
  autopilot, 5 kartu pair harga live + %24j (refresh 15 detik), badge
  sinyal cepat "perkiraan, bot tetap penentu", catatan mode paper
  TP 0,7% / SL 0,5% max 3 trade/hari. Notice luar-Telegram diganti:
  tombol adalah link yang membuka chat bot. Tidak ada secret/API key.
- `artifact.share` dan `setChatMenuButton` TIDAK dilakukan di sini —
  parent yang melakukannya setelah edit ini.

### 5b. Poller — handler deep link /start <payload> (15/15 PASS)

Perintah: `.venv/bin/python /tmp/test_deeplink.py` (tg.call di-mock;
autopilot_state.json & paper_trades.json di-backup dan dikembalikan,
tidak ada trade/state palsu tersisa). Fungsi baru `handle_deeplink()`
di poll_bot.py, dipanggil dari main loop sebelum handler /command
biasa; memakai ulang set_auto()/do_take()/do_skip()/handle()/
handle_sinyal() — tanpa duplikasi logika trading.

- `/start auto_on` → state ON + balasan "Autopilot ON" ✅
- `/start auto_off` → state OFF + balasan "Autopilot OFF" ✅
- `/start sinyal` → ack "Lagi analisa" + handle_sinyal dipanggil ✅
- `/start take_XRPUSDT_15m` (analyse di-stub LONG) → posisi paper
  XRP/USDT LONG terbuka + konfirmasi ✅
- `/start skip_XRPUSDT` → balasan "dilewatin" ✅
- `/start` tanpa payload → return False, welcome normal lewat handle() ✅
- `/start bogus_xyz` → welcome + hint "tidak dikenal" ✅
- `/start paper` → daftar paper trades ✅
- `/start status` → teks status + autopilot ✅
- `/start take_BTCUSDT_15m` saat posisi terbuka → ditolak
  "Masih ada posisi terbuka" ✅
- Regresi: `web_app_data` auto_on tetap jalan ✅; `handle("/start")`
  biasa tetap welcome ✅
- Catatan tes: satu FAIL awal ("take saat posisi terbuka") ternyata
  bug urutan di skrip tes (posisi belum dibuka ulang sebelum kasus itu),
  bukan bug poller — setelah skrip diperbaiki, 15/15 PASS.

### 5c. Poller setelah restart

- Poller lama PID 3736 dimatikan. Catatan: perintah restart pertama
  sempat mematikan shell-nya sendiri karena `pkill -f "poll_bot.py"`
  cocok dengan baris perintah shell itu sendiri — poller sempat mati
  total, lalu dinyalakan ulang secara eksplisit.
- Poller baru **PID 5363** jalan dengan nohup + venv trading-bot.
- Log bersih: `poll_bot starting… / getMe: enigmacircletradebot /
  autopilot thread started / [autopilot] loop jalan, auto=OFF, scan tiap 15 mnt`,
  tanpa traceback. Autopilot tetap OFF (default).

### 5d. Masih pending

- Publish Mini App v2 + pasang tombol menu bot (parent).
- Tap deep link asli dari HP user (end-to-end) — baru bisa setelah publish.
- Live trading tetap OFF: paper_trading=true, tidak ada API key Binance.
