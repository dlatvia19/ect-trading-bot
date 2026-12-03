# Tes Forex (Analisa Dulu, Eksekusi Manual) — 2026-11-23 ~03:00 WIB

Semua tes tanpa broker, tanpa API key, tanpa uang asli. Sinyal forex
PAPER ONLY — user mengeksekusi manual di brokernya sendiri.

## 1. Sumber data — Yahoo Finance chart API v8 (dipilih)

Dites dari VM ini dengan curl + Python, tanpa API key:
- `query1.finance.yahoo.com/v8/finance/chart/EURUSD=X` → 200, 480 candle 15m
- `GBPUSD=X` → 200, 480 candle · `USDJPY=X` → 200, 480 candle
- `GC=F` (emas) → 200, 357 candle · `DX-Y.NYB` (DXY) → 200, 357 candle
- `XAUUSD=X` → 404 (tidak ada) — jadi XAU/USD memakai GC=F
  (gold futures COMEX) sebagai proxy emas.
- Candle null di akhir (pasar tutup akhir pekan) dibuang; harga
  terakhir = close non-null terakhir.

Alternatif yang TIDAK dipakai: Dukascopy / TwelveData / Alpha Vantage
butuh API key atau akun — tidak diminta ke user, tidak dibuat.

## 2. Scan live (2026-11-23 ~03:00 WIB, TF 15m)

| Pair | Harga | RSI | Score | Verdict | TP | SL |
|---|---|---|---|---|---|---|
| EUR/USD | 1.0975 | 51.18 | 2/4 | WAIT | — | — |
| GBP/USD | 1.3082 | 39.69 | -2/4 | WAIT | — | — |
| USD/JPY | 158.512 | 40.72 | -4/4 | **SHORT** | 158.3457 (-16.6 pips) | 158.6229 (-11.1 pips) |
| XAU/USD | 3515.40 | 43.53 | -2/4 | WAIT | — | — |

DXY saat scan: 103.84 (+0.09% vs ~5 jam lalu).
Catatan: TP/SL USD/JPY dilebarkan lantai 1x ATR (ATR > 7 pips),
jadi TP 16.6 pips / SL 11.1 pips, RR tetap 1:1.5.
Skor forex /4 (bukan /5) karena komponen volume tidak dipakai —
volume Yahoo untuk FX tidak bermakna.

## 3. Tes handler Telegram — 30/30 PASS

Perintah: `.venv/bin/python /tmp/test_forex.py` (tg.call di-mock,
data Yahoo live; `forex_paper_trades.json` + `autopilot_state.json`
di-backup dan dikembalikan bersih).

- `/forex` → marker, `handle_forex` kirim 4 pesan (1 per pair) ✅
- USD/JPY SHORT dapat tombol ✅ Ambil (`fxtake:USD/JPY:15m`) ✅
- `/analisa EUR/USD`, `/analisa eur/usd`, `/analisa XAUUSD`,
  `/analisa USDJPY 15m` → semua routing ke forex ✅
- `/analisa BTC/USDT` tetap crypto (ada "Fundamental bias") ✅
- Deep-link `/start forex` → scan 4 pair ✅;
  `/start forex_EURUSD` → analisa EUR/USD ✅; `/start` biasa → welcome ✅
- `do_forex_take` USD/JPY (SHORT) → 1 record di
  `forex_paper_trades.json` dengan note "eksekusi manual" ✅;
  autopilot crypto tidak tersentuh (enabled True, posisi None) ✅;
  `paper_trades.json` crypto tidak bertambah ✅
- `do_forex_take` EUR/USD (WAIT) ditolak, record tetap 1 ✅
- Callback `fxtake` / `fxdetail` / `fxskip` jalan ✅
- `web_app_data` action `forex` kirim 4 pair ✅
- `/start` & `/status` menyebut forex ✅

## 4. Crypto tetap jalan

`main.py --symbol BTC/USDT` setelah perubahan: BTC WAIT, score -2/5,
RSI 48.79 — analisa crypto tidak berubah.

## 5. Poller setelah restart

- Poller lama PID 5363 dimatikan (dicek `pgrep` dulu).
- Poller baru **PID 11121** jalan dengan nohup + venv trading-bot.
  Log bersih: `poll_bot starting… / getMe: enigmacircletradebot /
  autopilot thread started / [autopilot] loop jalan, auto=ON, scan
  tiap 15 mnt`, tanpa traceback (grep traceback = 0).
  Autopilot crypto tetap ON (tidak diubah).

## 6. Yang belum / tidak dites live

- Tap tombol forex sungguhan dari HP user (callback asli Telegram) —
  parsing callback + answerCallbackQuery sudah dites dengan mock.
- Eksekusi forex live: TIDAK ada — bot hanya memberi sinyal paper,
  user eksekusi manual. Broker adalah keputusan user di masa depan.
