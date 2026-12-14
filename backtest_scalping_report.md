# Backtest Scalping E.C.T — Skor Konfluensi 0–100, Threshold 85 vs 75

Tanggal backtest: 2026-12-15 (WIB). Live logic **tidak diubah**, tidak ada deploy.
Sumber aturan: `scalping.py`, `config/strategy.yaml`, `vip_signal.py` (`_assess`),
gerbang arah `alerts.py` + `ta.analyse` M15, `signal_journal.jsonl`.

## Kesimpulan jujur (baca ini dulu)

1. **SIGNAL (≥85 + lolos semua block) tidak pernah terjadi dalam 159 hari evaluasi
   BTC/ETH: 0 trade.** Bukan karena pasar sepi — karena dua syarat block saling
   meniadakan secara struktur (lihat §3). Menurunkan threshold ke 75 **tidak
   menyelesaikan masalah**, karena block tetap menggugurkan semuanya: kandidat
   ≥75 tanpa block juga **0**.
2. Skor itu sendiri **tidak menunjukkan daya prediksi** pada data ini: korelasi
   skor vs hasil (R gross) = **0,007** (≈ nol), dan PF gross per pita skor datar
   di ~0,95–0,98 dari <60 sampai 75–84. Pita ≥85 hanya 7 kandidat, PF gross 0,77.
3. Bahkan bila block diabaikan (hipotetis), threshold 75 menghasilkan PF gross
   0,97 (129 trade) dan threshold 85 PF gross 0,77 (7 trade) — **di bawah 1
   sebelum biaya**. Setelah biaya transaksi realistis hasilnya jauh negatif,
   karena jarak SL median hanya 0,23% dari harga sedangkan fee dua sisi
   memakan median 0,88R (skenario taker 0,10%/sisi).
4. Jurnal live belum bisa memvalidasi apa pun: 30 record, semuanya NO_TRADE,
   skor maks 68, tanpa outcome, rentang ±35 menit (2026-12-14 18:22–18:57 UTC).

Artinya: bobot 0–100 dan threshold 85 saat ini **belum terbukti**; yang terbukti
adalah gerbangnya mustahil lolos. Perbaikan harus menyentuh definisi
bias/premium-discount (dan ketersediaan data forex), bukan sekadar angka threshold.

## 1. Data & metode

- **Data asli**: klines M5 Binance Vision (`data-api.binance.vision`, endpoint yang
  sama dengan `ta.py`), BTC/USDT & ETH/USDT, 51.840 candle/symbol,
  2026-06-17 19:10 UTC – 2026-12-14 19:05 UTC, tanpa gap.
- **Periode evaluasi**: 2026-07-08 – 2026-12-14 UTC (±159 hari) setelah warmup
  21 hari untuk EMA H4/H1. Hanya candle tutup yang dinilai (anti-repaint).
- **Replika live**: scan tiap tutup M15 (seperti `scan_and_alert` 15 menit);
  arah hanya bila verdict `ta.analyse` M15 = LONG/SHORT (|skor| ≥ 3);
  komponen skor persis `vip_signal._assess` crypto: bias EMA 9/21/50 H4+H1,
  premium/discount swing H4 50 bar, CRT M15, OTE/OB/FVG M5, SNR zona 0,25 ATR,
  orderflow CVD taker-buy (recent 6 vs prior 12 candle M5), kill_zone crypto
  penuh, `spread_vol` = NEED DATA (0 poin, seperti live), `news_clear` diasumsikan
  True (+5, **generous** — di live sebagian waktu blackout), block funding
  settlement ±5 menit, SL swing M5 10 bar ± 0,25 ATR, TP 1R/1,5R/2R.
- **Eksekusi hipotetis**: entry di open M5 berikutnya setelah sinyal (bukan harga
  sinyal), late-entry >0,3R dibatalkan (tidak ada yang kena). Exit utama sesuai
  config: TP2 (1,5R) vs SL dengan time-stop 20 menit (4 candle M5), keluar di
  close bila tak kena keduanya. Bila SL & TP kena di candle yang sama, dianggap
  SL dulu (konservatif; pada kandidat ≥75 kejadian ini 0).
- **Portfolio**: non-overlap per symbol, maks 6/hari (WIB), korelasi BTC–ETH
  searah diblokir. Circuit breaker & dedup sig_id live tidak direplika.
- **Biaya**: dilaporkan gross, plus skenario fee taker 0,10%/sisi (0,20% notional)
  dan maker 0,02%/sisi sebagai sensitivitas. Slippage tidak dimodelkan (hasil
  nyata akan lebih buruk). DD % dihitung pada risiko 0,5%/trade (config).

Kandidat ter-evaluasi (lolos gerbang verdict): **16.533** (BTC 8.345, ETH 8.188).

## 2. Distribusi skor

| Pita skor | Kandidat | % |
|---|---:|---:|
| <60 | 14.625 | 88,5% |
| 60–74 | 1.770 | 10,7% |
| 75–84 (WATCHLIST) | 131 | 0,8% |
| ≥85 (A+) | 7 | 0,04% |

Median skor 42, p90 = 60, p99 = 74, maks 88. Skor ≥75 hanya 138 kali dalam
159 hari (±0,87/hari untuk 2 symbol), dan ketujuh kandidat ≥85 semuanya
berskor tepat 88 — plafon praktis mesin ini (lihat §3).

## 3. Temuan struktural: block bias × premium/discount saling meniadakan

Block terbanyak: premium/discount 11.954, SL terlalu lebar (>1,5 ATR) 11.411,
bias H4/H1 tidak searah penuh 11.168.

| Syarat lolos | Kandidat |
|---|---:|
| Bias searah penuh saja | 5.365 |
| Premium/discount benar saja | 4.579 |
| SL ≤1,5 ATR saja | 5.122 |
| **Bias + premium/discount bersamaan** | **0** |
| Bias + SL sempit | 1.696 |
| Premium/discount + SL sempit | 1.418 |
| Semua block lolos | **0** |

Komponen bias tidak pernah mencapai fraksi 1,0 (hanya 0 / 0,25 / 0,5): BUY
dituntut bias H4+H1 naik penuh **dan** harga di zona discount (<40% range swing
H4 50 bar ≈ 200 jam); SELL dituntut bias turun penuh **dan** harga di premium
(>60%). Pada lookback ini keduanya praktis mustahil bersamaan — harga di
discount berarti EMA H4/H1 belum stack naik, dan sebaliknya. Akibatnya:

- Plafon skor crypto = 88 (bias maks 7,5 dari 15 karena selalu dihalving,
  `spread_vol` selalu 0 dari 5), dan itu pun menuntut semua komponen lain sempurna.
- Ketujuh kandidat ≥85 semuanya gugur block (5× premium/discount, 2× bias),
  sehingga klasifikasi live-nya WATCHLIST, bukan SIGNAL.
- **Forex lebih mustahil lagi** (aritmetika kode, bukan backtest): EUR/GBP/USDJPY
  orderflow + spread NEED DATA → plafon 80 < 85 sebelum block apa pun; XAU
  orderflow parsial maks 0,5 → plafon 87,5, tetap kena kontradiksi bias×PD
  dan kill zone. Jadi jalur SIGNAL forex saat ini tertutup secara matematis
  untuk 3 dari 4 pair.

## 4. Hasil: threshold 85 vs 75

### 4a. Dengan aturan live penuh (skor + block) — yang sebenarnya dikirim ke member

| Threshold | Trade | WR | PF | DD |
|---|---:|---:|---:|---:|
| ≥85 (SIGNAL) | **0** | — | — | — |
| ≥75 (andaikan WATCHLIST di-push) | **0** | — | — | — |

Tidak ada metrik kinerja yang bisa diklaim dari sistem live saat ini, karena
sistemnya tidak pernah mengeluarkan sinyal pada data 159 hari ini.

### 4b. Hipotetis: block diabaikan, hanya threshold skor (portfolio, TP2 + time-stop 20 mnt)

| Threshold | Trade | WR gross | PF gross | Total R gross | Max DD gross (@0,5% risk) | PF net taker 0,10%/sisi |
|---|---:|---:|---:|---:|---:|---:|
| ≥85 | 7 | 42,9% | 0,77 | −0,86R | −1,0% (−2,0R) | 0,00 (WR 0%) |
| ≥75 | 129 | 43,4% | 0,97 | −1,19R | −4,4% (−9,1R) | 0,05 (WR 12,4%, DD −51%) |
| ≥70 | 324 | 44,4% | 1,04 | +4,41R | −4,3% | 0,06 |
| ≥65 | 715 | 46,6% | 1,10 | +22,6R | −5,9% | 0,06 |
| ≥60 | 926 | 43,3% | 0,89 | −34,5R | −23,8% | 0,05 |

Catatan kejujuran: angka ≥65/≥70 yang tampak >1 **bukan** bukti edge — hasil
portfolio tidak monoton (≥60 runtuh ke 0,89) karena trade skor rendah yang
masuk lebih dulu memblokir trade berikutnya (non-overlap + cap harian), dan
semua pita kandidat-level (§5) PF-nya <1 gross. Ini pola noise/seleksi, bukan
gradien kualitas. Split-half kandidat ≥75: paruh pertama PF gross 1,11
(mean +0,04R), paruh kedua PF 0,80 (mean −0,07R) — tidak stabil.

### 4c. Sensitivitas exit (kandidat ≥75, n=138, gross, overlapping)

| Exit | WR | PF gross | Mean R |
|---|---:|---:|---:|
| TP1 (1R), time-stop 20 mnt | 44,9% | 0,91 | −0,030 |
| TP2 (1,5R), time-stop 20 mnt (utama) | 42,8% | 0,96 | −0,016 |
| TP1, 60 mnt | 50,7% | 1,04 | +0,017 |
| TP2, 60 mnt | 44,9% | 1,04 | +0,016 |
| TP2, 4 jam | 39,1% | 0,99 | −0,004 |
| TP3 (2R), 4 jam | 34,1% | 1,05 | +0,030 |

Time-stop 20 menit memotong 90/138 trade (65%) sebelum TP2/SL tercapai.
Horizon lebih panjang sedikit memperbaiki gross, tapi tetap ≈1 sebelum biaya —
dan biaya adalah masalah utamanya (§6).

## 5. Apakah bobot skor memprediksi hasil?

Kandidat-level (overlapping, TP2 + time-stop 20 mnt, gross):

| Pita skor | n | WR | PF gross | Mean R |
|---|---:|---:|---:|---:|
| <60 | 14.625 | 45,6% | 0,98 | −0,005 |
| 60–74 | 1.770 | 44,9% | 0,98 | −0,006 |
| 75–84 | 131 | 42,7% | 0,97 | −0,010 |
| ≥85 | 7 | 42,9% | 0,77 | −0,123 |

Korelasi skor↔R gross = **0,007**. Tidak ada gradien: skor tinggi tidak lebih
baik dari skor rendah pada sampel ini.

Komponen (kandidat skor ≥60, n=1.908, gross; hati-hati bias seleksi — untuk
mencapai ≥60 komponen berbobot besar hampir wajib penuh):

| Komponen (bobot) | Level | n | PF gross | Mean R | Bacaan |
|---|---|---:|---:|---:|---|
| bias (15) | 0 / 0,25 / 0,5 | 481/438/989 | 0,90/1,18/0,95 | −0,036/+0,054/−0,019 | Tidak monoton; 1,0 tak pernah ada |
| sweep_crt (20) | 0 / 1 | 58/1.850 | 1,05/0,98 | +0,018/−0,007 | CRT nyaris selalu ada di skor ≥60 (deteksi longgar); tak membedakan |
| ote_ob_fvg (15) | 0 / 0,5 / 1 | 37/1.678/193 | 0,68/0,99/0,97 | −0,146/−0,003/−0,010 | Level 0,5 hampir selalu (FVG/OB lookback longgar) |
| snr (10) | 0 / 0,5 / 1 | 69/954/885 | 1,03/0,89/1,10 | +0,009/−0,042/+0,031 | Satu-satunya yang tampak membantu di level penuh |
| orderflow CVD (15) | 0 / 0,6 / 1 | 438/947/523 | 1,01/1,00/0,91 | +0,005/+0,001/−0,030 | Berlawanan arah: CVD penuh justru terburuk |
| rr SL sempit (5) | 0 / 1 | 1.004/904 | 0,90/1,04 | −0,029/+0,018 | Membantu, tapi bobotnya terkecil |
| kill_zone (10) | selalu 1 (crypto) | — | — | — | Tak teruji di crypto |
| spread_vol (5) | selalu NEED DATA | — | — | — | Tak pernah menyumbang poin |
| news_clear (5) | diasumsikan 1 | — | — | — | Tak teruji historis |

## 6. Biaya membunuh scalp ini

Jarak SL median kandidat ≥75 = **0,227%** dari harga (≥85: 0,123%). Fee dua sisi
0,20% (taker 0,10%/sisi) = median **0,88R** per trade (mean 1,12R); bahkan
maker 0,02%/sisi = mean 0,22R — tetap jauh di atas mean gross −0,016R.
Agar impas setelah fee taker, strategi butuh mean gross > +1,1R/trade, yang
tidak mendekati hasil mana pun di atas. Spread + slippage belum dihitung.
Kesimpulan: dengan SL sesempit ini di spot, **tidak ada threshold yang
menyelamatkan**; struktur biayanya yang tidak cocok.

## 7. Jurnal live

`signal_journal.jsonl`: 30 record (BTC 9, XAU 8, ETH 7, EUR/GBP/JPY masing-masing
2), semua NO_TRADE, skor 20–68, 2026-12-14 18:22–18:57 UTC, tanpa outcome.
Konsisten dengan backtest (skor ≥75 langka, SIGNAL mustahil), tapi terlalu
sedikit untuk validasi apa pun.

## 8. Rekomendasi (tanpa mengubah live di tugas ini)

1. **Perbaiki kontradiksi bias×premium/discount dulu** — mis. premium/discount
   dari range yang lebih pendek (H1) atau bias cukup satu TF, atau PD jadi
   komponen skor saja bukan block. Selama keduanya block, SIGNAL = 0 selamanya.
2. **Forex**: sediakan data spread/orderflow asli atau turunkan plafon secara
   eksplisit per pair; plafon 80 untuk EUR/GBP/JPY membuat janji A+ ≥85 kosong.
3. **Jangan turunkan threshold ke 75 sebagai "solusi"** — backtest menunjukkan
   0 trade juga (block), dan hipotetis tanpa block PF gross 0,97 / net ≈ 0.
4. **Uji ulang bobot setelah gerbang diperbaiki**, dengan target sampel ≥100
   trade lolos gerbang; komponen yang layak dipertahankan sementara: SNR penuh
   dan SL sempit; CRT/OTE perlu deteksi lebih ketat agar membedakan; CVD
   perlu ditinjau (hasilnya terbalik pada sampel ini).
5. **Perhitungkan biaya sejak desain**: SL minimum harus jauh di atas biaya
   dua sisi (mis. risiko ≥0,5% harga untuk spot taker), atau arahkan eksekusi
   ke instrumen berbiaya lebih rendah — dan nyatakan itu ke member.
6. Catat outcome setiap WATCHLIST/SIGNAL di jurnal (field outcome/r_multiple
   sudah disiapkan circuit breaker) agar validasi berikutnya dari data live,
   bukan hanya backtest.

## Batasan backtest

- Hanya BTC/ETH crypto; forex tidak di-backtest (feed historis existing tidak
  menyediakan spread/orderflow, dan plafon skornya sudah tertutup secara
  aritmetika — §3). XAU belum diuji.
- `news_clear` diasumsikan selalu True (+5) — hasil live akan sama atau lebih
  jarang; circuit breaker, dedup, dan cap sesi tidak direplika.
- EMA dihitung dari riwayat panjang; live memakai 200 candle terakhir
  (perbedaan kecil pada nilai EMA, tidak mengubah temuan struktural).
- Satu periode pasar (±5 bulan, 2 symbol berkorelasi); kandidat ≥85 hanya 7,
  jadi metrik pita atas tidak signifikan secara statistik — justru itu temuannya:
  sistem terlalu jarang memberi sinyal untuk divalidasi.
- Fee adalah skenario, bukan jadwal resmi akun member; slippage/spread diabaikan.
