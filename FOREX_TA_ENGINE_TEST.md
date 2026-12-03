# Forex TA Engine v2 — Test Report

Tanggal: 2026-11-23 ~23:15 WIB. File: `forex_ta_engine.py`, test: `test_forex_ta_engine.py`.

## Unit test (data sintetis, tanpa internet) — 10/10 LULUS
- Indikator: Stochastic 0–100, ADX 0–100, Ichimoku finite, cloud top ≥ bottom, Fib urut.
- Pola candle: bullish_engulfing terdeteksi.
- Sesi: New York aktif (cek jam UTC).
- Uptrend + H1 naik → LONG 7/10, RR 1:1.5.
- Downtrend + H1 turun → SHORT -8/10, RR 1:1.5.
- Sideways → WAIT 5/10.
- VETO: skor 8/10 tapi bias H1 berlawanan → WAIT + veto tercatat.
- Plan LONG: entry 1.10737, TP 1.10842, SL 1.10667, RR 1:1.5.
- Plan XAU: TP +$3.0, SL -$2.0 (lantai terpenuhi).

Bug yang ketemu & diperbaiki saat test:
1. `pts, reasons = [], 0` tertukar → `pts, reasons = 0, []`.
2. Data sintetis awal terlalu parabolik (RSI 85, Stoch 98 → 0 poin, skor 6/10) — perilaku engine benar (jangan kejar harga overextended); drift test dilunakkan ke 0.00012.

## Live scan (Yahoo Finance, market buka) — 23 Nov 2026 ~23:15 WIB
| Pair | Verdict | Skor | Harga | H1 | RSI | ADX | Entry | TP | SL | RR |
|---|---|---|---|---|---|---|---|---|---|---|
| EUR/USD | SHORT | -7/10 | 1.08992 | turun | 21.9 | 59.3 | 1.08992 | 1.08861 | 1.09079 | 1:1.5 |
| GBP/USD | SHORT | -7/10 | 1.30244 | turun | 29.0 | 52.4 | 1.30244 | 1.30083 | 1.30351 | 1:1.5 |
| USD/JPY | LONG | 8/10 | 159.468 | netral | 68.5 | 30.8 | 159.468 | 159.627 | 159.362 | 1:1.5 |
| XAU/USD | WAIT | 5/10 | 3667.60 | netral | 60.5 | 45.3 | — | — | — | — |

DXY saat scan: 104.41 (+0.50%) — dolar menguat, selaras dengan SHORT EUR/GBP dan LONG USD/JPY.

## Integrasi bot
- `poll_bot.py`: 4 titik pemakaian forex (`do_forex_take`, `handle_forex`, `/analisa`, detail) dialihkan dari `forex_signal` ke `forex_ta_engine.analyse_symbol_forex_v2`. `forex_signal.py` tetap ada sebagai fallback (tidak dihapus).
- Poller di-restart manual (PID lama 1836 → baru 8595, 23:24 WIB): `getMe: enigmacircletradebot`, autopilot ON. Watchdog 5-menit tetap jalan.
- /forex dan /analisa forex sekarang menampilkan analisa v2 (label "[TA Engine v2]", skor /10, bias H1, Stoch/ADX/Ichimoku, pivot, Fib, sesi, DXY).
