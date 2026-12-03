# Tes Mini App Forex (Enigma Forex Mini App) — 2026-11-23 ~03:12 WIB

Mini App forex khusus, pengganti Mini App crypto (`enigma-trade-mini-app`).
Artifact: `enigma-forex-mini-app` (v1 live, BELUM dipublish — parent yang
publish + pindah tombol menu bot + hapus artifact crypto).

Semua tanpa broker, tanpa API key, tanpa uang asli. Sinyal forex PAPER
ONLY — user eksekusi manual di brokernya sendiri.

## 1. Snapshot (diambil live saat build, 03:09 WIB 23 Nov 2026)

Sumber snapshot: Yahoo Finance chart API v8 (query1), candle 15m,
dihitung dengan algoritma yang sama persis dengan `forex_signal.py`
(EMA 9/21/50, RSI 14, MACD 12/26/9, Bollinger 20/2, ATR 14, skor /4,
tanpa volume). Nilai snapshot sama persis dengan scan live bot 03:00 WIB.

| Pair | Harga | RSI | Score | Verdict | Entry / TP / SL |
|---|---|---|---|---|---|
| EUR/USD | 1,0975 | ~51 | +2/4 | WAIT | — |
| GBP/USD | 1,3082 | ~40 | −2/4 | WAIT | — |
| USD/JPY | 158,512 | ~41 | −4/4 | **SHORT** | 158,512 / TP 158,346 / SL 158,623 |
| XAU/USD (proxy GC=F) | 3.515,40 | ~44 | −2/4 | WAIT | — |

DXY snapshot: 103,84 (+0,09%). Label per kartu: "Snapshot 03:09 WIB,
23 Nov 2026". TP/SL: majors TP 10 pips / SL 7 pips (lantai 1x ATR),
XAU TP $3,00 / SL $2,00.

## 2. Sumber live yang dicoba halaman (best-effort, tiap 15 detik)

- Yahoo Finance chart API v8: `query1.finance.yahoo.com/v8/finance/chart/`
  lalu fallback `query2.finance.yahoo.com` — ticker EURUSD=X, GBPUSD=X,
  USDJPY=X, GC=F (emas), DX-Y.NYB (DXY).
- Kalau satu sumber tembus, nilai snapshot diganti dan ditandai "· live".
- Kalau semua gagal, snapshot tetap tampil dengan tanggalnya — tidak
  ada pesan error kosong. Pelajaran dari app crypto: fetch dari dalam
  halaman gagal untuk semua sumber di HP user + cloud browser, sementara
  curl dari server balas 200 — jadi snapshot adalah jalur utama, live
  adalah bonus.

## 3. Hasil audit builder — PASS (audit ke-2 bersih)

- 0 console error, 0 overflow horizontal di 390px, content critique
  "no findings".
- Temuan audit pertama (kartu USD/JPY & XAU/USD gagal render + DXY
  kosong karena mismatch kunci tp_dist/tpDist pada plan snapshot)
  sudah diperbaiki dan terverifikasi hilang.
- Audit membuktikan keempat kartu terisi dari snapshot (nilai di atas),
  DXY header 103,84 +0,09%, dan section "Detail teknikal" USD/JPY
  bisa diklik-expand (tabel EMA/RSI/MACD/BB/ATR/S-R + 4 alasan skor).
- Fetch live Yahoo gagal di sandbox audit karena egress lockdown
  (expected) — halaman tetap menampilkan snapshot berlabel, sesuai desain.
- Live replacement di HP user BELUM terbukti (sama seperti app crypto).

## 4. Fundamental (baked saat build, per 23 Nov 2026)

- Tabel suku bunga (terverifikasi via web search saat build): Fed
  3,75–4,00% (EFFR 3,88%), ECB deposit 2,50%, BoE 4,00% (per 5 Nov
  2026), BoJ ±1,25%. Label "Update: 23 Nov 2026".
- Kalender ekonomi minggu 23–27 Nov 2026: PCE + GDP Rabu 25 Nov
  (acara utama), Thanksgiving Kamis 26 Nov. Label: "Kalender minggu
  ini (per 23 Nov 2026) — cek ForexFactory untuk update real-time".
- Catatan konteks pasar 2-3 kalimat (driver USD + emas minggu ini).
- DXY live attempt + snapshot fallback.

## 5. Deep-link payloads (diverifikasi dari kode poll_bot.py)

Semua tombol adalah link `https://t.me/enigmacircletradebot?start=<payload>`:

| Tombol | Payload |
|---|---|
| 📊 Scan Forex di Bot | `forex` |
| Kartu EUR/USD (detail/ambil di bot) | `forex_EURUSD` |
| Kartu GBP/USD | `forex_GBPUSD` |
| Kartu USD/JPY | `forex_USDJPY` |
| Kartu XAU/USD | `forex_XAUUSD` |

CATATAN: TIDAK ada payload `forex_take_*` / `forex_skip_*` di poller —
`take_*`/`skip_*` hanya untuk crypto (USDT). Tombol "✅ Ambil Sinyal
di Bot" di kartu LONG/SHORT memakai `start=forex_<PAIRCOMPACT>`, yang
membuka analisa pair itu di bot; di pesan bot itulah tombol ✅ Ambil
(callback `fxtake:SYMBOL:TF`) / ❌ Skip muncul. Ini disengaja dan
dijelaskan di label tombol.

## 6. Kepatuhan pelajaran app crypto

- Tidak ada script eksternal sama sekali: tanpa telegram.org, tanpa
  CDN, tanpa TradingView widget, tanpa font eksternal (system fonts +
  inline CSS/JS saja). Cara cek: builder audit + grep halaman final —
  0 tag `<script src=...>` eksternal (dilaporkan builder; verifikasi
  independen dari parent: halaman tetap belum dipublish).
- Snapshot selalu tampil dulu, live hanya pengganti.
- Tombol deep-link saja, bukan `Telegram.WebApp.sendData`.
- Artifact crypto (`enigma-trade-mini-app`) TIDAK dihapus oleh build
  ini. Tombol menu bot belum dipindah — langkah parent setelah publish.

## 7. Yang belum / tidak dites live

- Tap deep-link asli dari HP user + penggantian live dari HP user —
  baru bisa setelah publish + tombol menu dipindah.
- Eksekusi forex live: TIDAK ada — bot hanya memberi sinyal paper,
  user eksekusi manual. Broker adalah keputusan user di masa depan.
