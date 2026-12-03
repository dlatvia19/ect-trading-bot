# Bot Asisten Trading Crypto — Binance, Paper Mode Dulu

Bot Telegram buat analisa teknikal + fundamental, fokus scalping tipis-tipis.
Default: **paper trading / sinyal saja — tidak ada uang asli yang bergerak.**

## Yang bot ini lakukan

- **Teknikal (`ta.py`):** EMA 9/21/50, RSI 14, MACD 12/26/9, Bollinger 20/2,
  ATR 14, volume SMA 20, support/resistance dari swing 20 candle terakhir.
  Skor confluence -5..+5.
- **Sinyal (`signal.py`):** LONG cuma kalau EMA 9>21>50, RSI 45-70,
  MACD hist > 0, harga di atas BB tengah, skor ≥ 3. SHORT kebalikannya.
  Selain itu = WAIT, jangan paksa entry.
  TP tipis 0,7% (0,5-1,0%), SL 0,5% atau 1x ATR (yang lebih lebar),
  target RR 1:1,5. Position size = risiko 1% modal per trade.
- **Fundamental (`fundamental.py`):** funding rate + open interest Binance
  Futures (publik), Fear & Greed Index, headline berita crypto.
  BLOCK kalau funding ekstrem (>0,1%) atau sentimen ekstrem berlawanan
  arah sinyal. Kalau sumbernya tidak terbaca, balik netral — tidak crash.
- **Eksekusi (`execution.py`):** Binance via ccxt, **spot dulu (default)**.
  Futures bisa diaktifkan nanti lewat `market_type: futures` — jangan
  sebelum paham leverage & liquidation.

## Watchlist — 5 pair saja

BTC/USDT, ETH/USDT, SOL/USDT, XRP/USDT, BNB/USDT — TF default 15m.
Dipilih karena likuid, volatilitas relatif rendah, gampang dianalisa.
Sengaja dihindari: DOT/ATOM/AVAX (quote volume < $10M/24h, tipis).

## Cara jalanin (paper mode)

```bash
cd ~/workspace/trading-bot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Tes analisa — tanpa token Telegram, tanpa API key
.venv/bin/python main.py --symbol BTC/USDT --timeframe 15m
.venv/bin/python main.py --scan            # scan 5 pair
.venv/bin/python main.py --symbol XRP/USDT --paper   # catat paper trade
```

## Cara jalanin bot Telegram

1. Buka Telegram → cari **@BotFather** → `/newbot` → ikuti langkahnya,
   copy token yang dikasih.
2. Jalankan dengan token dari env (jangan pernah tulis token di file!):
```bash
TELEGRAM_BOT_TOKEN="123456:ABC..." .venv/bin/python bot.py
```
3. Di Telegram, chat bot kamu:
   - `/start` — sapaan & perintah
   - `/analisa BTC/USDT 15m` — analisa 1 pair
   - `/sinyal` — scan 5 pair watchlist
   - `/paper` — 5 paper trade terakhir
   - `/status` — mode, exchange, watchlist
   - `/auto on` / `/auto off` / `/auto status` — autopilot paper

## Autopilot (paper only) + tombol

Bot yang jalan di Telegram adalah `poll_bot.py` (di
`~/workspace/custom-connectors/custom.telegram/bin/`), bukan `bot.py`
di atas — tokennya disimpan aman di Secure Vault, bukan di env.

**Tombol di tiap sinyal LONG/SHORT:**
- ✅ **Ambil** — catat paper trade dengan entry/TP/SL sinyal itu
- ❌ **Skip** — lewatin sinyal itu
- 📊 **Detail** — kirim ulang analisa lengkap pair itu

**Tombol lain:**
- 🤖 **Auto ON** / ⏸️ **Auto OFF** — di `/status` dan `/start`
- 🔒 **Tutup posisi** — tutup posisi paper yang sedang terbuka di harga
  pasar saat itu (P&L dihitung dan dicatat)

**Cara nyalain autopilot:** kirim `/auto on` atau tap 🤖 Auto ON.
Bot lalu scan 5 pair tiap 15 menit dan, kalau ada LONG yang lolos
(skor ≥ 3 + fundamental tidak BLOCK), ambil sendiri sebagai paper trade,
lalu pantau tiap 60 detik sampai kena TP atau SL dan kabarin hasilnya.
Default-nya OFF — user yang menyalakan.

**Aturan autopilot (modal $10, Binance spot, jangan tamak):**
- Modal $10, satu trade memakai penuh $10 (min notional spot ~$10)
- TP 0,7% (+$0,07), SL 0,5% (-$0,05), RR ~1:1,5
- Max 3 trade/hari, max 1 posisi terbuka
- Max rugi harian 2% ($0,20) — kena batas itu, autopilot stop hari itu
- Hanya LONG (spot tidak bisa short; sinyal SHORT dilewati autopilot)
- State tersimpan di `autopilot_state.json` (auto ON/OFF, chat_id,
  posisi terbuka, counter harian — reset 00:00 UTC)

**Tes autopilot:** lihat `AUTOPILOT_TEST.md` (scan dry-run live + 28 tes
unit logika posisi/limit/tombol, semua lolos). Tes CLI:
```bash
.venv/bin/python autopilot.py --status
.venv/bin/python autopilot.py --once --dry-run   # scan saja, tanpa buka posisi
.venv/bin/python autopilot.py --monitor-once     # cek posisi terbuka 1x
```

## Forex — analisa dulu, eksekusi manual

Bot juga bisa analisa forex, tanpa broker dan tanpa eksekusi otomatis.
Perintah di Telegram:

```
/forex — scan 4 pair forex (EUR/USD, GBP/USD, USD/JPY, XAU/USD)
/analisa EUR/USD 15m — analisa 1 pair forex (boleh tanpa "/": EURUSD, XAUUSD)
```

- Data: Yahoo Finance chart API v8 (publik, tanpa API key). XAU/USD
  memakai GC=F (gold futures) sebagai proxy emas; DXY ditampilkan
  sebagai konteks arah dolar saja.
- Logika TA sama dengan crypto (EMA 9/21/50, RSI 14, MACD, Bollinger,
  ATR, skor minimal 3). Skor forex /4 karena komponen volume tidak
  dipakai — volume Yahoo untuk FX tidak bermakna.
- TP/SL tipis: majors TP 10 pips / SL 7 pips; XAU/USD TP $3,00 / SL $2,00
  (dilebarkan ke 1x ATR kalau ATR lebih besar, RR dijaga ~1:1,4).
- Fundamental crypto (Fear & Greed / funding) tidak berlaku di forex.
- Tombol ✅ Ambil di sinyal forex hanya MENCATAT sinyal paper ke
  `forex_paper_trades.json` — bot tidak membuka posisi dan tidak
  menyentuh autopilot/posisi crypto. Eksekusi dilakukan manual oleh
  user di brokernya sendiri. Broker forex adalah keputusan di masa
  depan, belum dipilih.

## Cara eksekusi live nanti (Binance)

**Jangan buru-buru.** Urutannya:

1. Uji paper dulu minimal beberapa hari, lihat apakah sinyalnya masuk akal.
2. Buat API key di Binance → API Management → **aktifkan Spot Trading saja**,
   **matikan Withdrawal**, whitelist IP kalau bisa.
3. Simpan key di env, jangan di file / chat:
```bash
export BINANCE_API_KEY="..."
export BINANCE_SECRET_KEY="..."
export CONFIRM_LIVE_TRADING="yes"
```
4. Ubah `paper_trading: false` di `config.yaml`, baru jalankan.
   Kalau salah satu dari tiga syarat di atas tidak terpenuhi,
   bot tetap paper — tidak ada order uang asli yang terkirim.

Catatan: di Binance spot, SL/TP harus dipasang sebagai order terpisah
(OCO / stop-limit). Order market saja belum aman — itu langkah berikutnya
setelah paper terbukti jalan.

## Catatan teknis — Binance di VM ini

- `api.binance.com` mengembalikan **HTTP 451** (restricted location).
- `data-api.binance.vision` jalan (200) — itu yang dipakai sebagai URL
  publik utama di `ta.py` / `config.yaml`.
- ccxt Binance secara default `trust_env=False` (bypass proxy) dan
  `load_markets()` memanggil endpoint futures `fapi` → 451 juga.
  Solusinya di kode: `session.trust_env=True` + `set_markets()` untuk
  5 pair watchlist saja, plus fallback REST langsung ke binance.vision
  kalau ccxt gagal.
- Funding rate / OI futures (`fapi.binance.com`) juga kena 451 di VM ini,
  jadi di tes ini terbaca `null` dan filter balik netral dengan catatan —
  di laptop/HP user (lokasi normal) endpoint itu biasanya jalan.

## ⚠️ Peringatan jujur

Tidak ada bot yang menjamin profit — apalagi scalping. Bot ini cuma
bikin analisa disiplin dan konsisten. Yang bikin selamat itu:
modal cuma $10, TP tipis 0,7% / SL 0,5%, max 3 trade/hari,
max rugi harian $0,20, SL selalu dipasang,
dan jangan trading pakai uang panas / uang kebutuhan.
Kalau sinyalnya WAIT, ya WAIT — tidak entry juga sebuah keputusan.

## File

| File | Isi |
|---|---|
| `config.yaml` | Exchange, watchlist 5 pair, risk, TP/SL |
| `ta.py` | Ambil OHLCV Binance + semua indikator |
| `signal.py` | Aturan LONG/SHORT/WAIT + TP/SL + position size |
| `fundamental.py` | Funding, Fear & Greed, berita (publik) |
| `execution.py` | Paper log + wiring live Binance (gated) |
| `bot.py` | Bot Telegram (/start, /analisa, /sinyal, /paper, /status) |
| `autopilot.py` | Autopilot paper: scan 15 mnt + monitor TP/SL + state |
| `autopilot_state.json` | State autopilot (ON/OFF, chat, posisi, counter harian) |
| `AUTOPILOT_TEST.md` | Hasil tes autopilot + tombol |
| `main.py` | CLI test tanpa token/key |
| `paper_trades.json` | Log paper trade |
| `TEST_RESULT.md` | Hasil tes live terakhir |
