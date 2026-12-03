# Hasil Tes Live — 2026-11-23 01:48-01:50 WIB (2026-11-22 18:48-18:50 UTC)

Perintah:
```bash
cd ~/workspace/trading-bot
.venv/bin/python main.py --symbol BTC/USDT --timeframe 15m
.venv/bin/python main.py --scan --timeframe 15m
.venv/bin/python main.py --symbol XRP/USDT --timeframe 15m --paper
.venv/bin/python bot.py   # tanpa TELEGRAM_BOT_TOKEN
```

Semua tes exit 0, tanpa Telegram token, tanpa API key Binance,
tanpa uang asli (paper mode).

## BTC/USDT 15m — WAIT

- Harga: **$60,739.71**
- EMA9 60,811.79 / EMA21 60,827.37 / EMA50 60,587.47 — campur, no trend jelas
- RSI 14: **48.33** | MACD hist: **-65.006** | ATR 14: 240.24 (0.396%)
- Support $60,537.43 | Resistance $61,411.34
- Score TA: **-2/5** → verdict **WAIT**

## Scan 5 pair @ 15m

| Pair | Harga | RSI | MACD hist | Score | Verdict |
|---|---|---|---|---|---|
| BTC/USDT | $60,739.71 | 48.33 | -65.006 | -2/5 | WAIT |
| ETH/USDT | $1,715.71 | 55.55 | -1.284 | 1/5 | WAIT |
| SOL/USDT | $70.42 | 52.18 | -0.022 | 1/5 | WAIT |
| XRP/USDT | $0.9298 | 56.50 | +0.000248 | 3/5 | **LONG** |
| BNB/USDT | $558.80 | 60.84 | -0.349 | 1/5 | WAIT |

(ETH/SOL di run ulang beberapa menit kemudian: ETH $1,715.48 RSI 55.27
score -1, SOL $70.41 RSI 51.89 score 1 — tetap WAIT. Harga live wajar
bergeser sedikit antar run.)

## XRP/USDT 15m — LONG (satu-satunya sinyal, paper trade tercatat)

- Harga/entry: **$0.9297**
- EMA9 0.92847 > EMA21 0.92738 > EMA50 0.92613, RSI 56.31,
  MACD hist +0.000242, harga di atas BB tengah 0.9267, score **3/5**
- TP: **$0.936673 (+0.75%)** | SL: **$0.925051 (-0.50%)** | RR **1:1.5**
- Qty: **2,151.23 XRP** untuk risiko **$10** dari modal $1,000 (1%)
- Paper trade tercatat di `paper_trades.json` (mode paper, no real money)

## Fundamental (semua pair)

- Fear & Greed: **11 — Extreme Fear** → bias +1 (kontrarian ringan)
- Funding rate / open interest: **null di VM ini** — `fapi.binance.com`
  kena HTTP 451 (restricted location), sama seperti `api.binance.com`.
  Filter menangani ini dengan graceful: balik netral + catat di `notes`,
  tidak crash, tidak BLOCK palsu.
- Berita: tidak terbaca di VM ini (HTTPError via proxy) → netral, sama.
- Block: **false** untuk semua pair di tes ini.

## Bot Telegram tanpa token

```
$ .venv/bin/python bot.py
TELEGRAM_BOT_TOKEN tidak diset — bot Telegram tidak jalan,
tapi CLI (main.py) tetap bisa dipakai.
```
Exit 0, `bot.py` tetap bisa di-import.

## Catatan

- Data publik Binance diambil via `data-api.binance.vision`
  (ccxt + `trust_env=True` + pre-seed 5 market, fallback REST).
  Lihat `ta.py` untuk penjelasan lengkap kenapa ini diperlukan.
- Verdict di atas adalah snapshot saat tes — bukan rekomendasi entry
  sekarang. Harga sudah bergerak sejak itu; jalankan `/sinyal` /
  `main.py --scan` lagi sebelum ambil keputusan.
