# Tes Autopilot (Paper Only) — 2026-11-23 02:13-02:15 WIB

Semua tes tanpa uang asli. Modal $10, Binance spot, paper_trading: true.

## 1. Scan kering (dry-run) — live, 2026-11-23 02:12 WIB

Perintah: `.venv/bin/python autopilot.py --once --dry-run` (4,4 detik)

| Pair | Harga | RSI | Score | Verdict |
|---|---|---|---|---|
| BTC/USDT | $60.748,17 | 48,6 | -2/5 | WAIT |
| ETH/USDT | $1.715,23 | 54,9 | -1/5 | WAIT |
| SOL/USDT | $70,40 | 51,5 | -1/5 | WAIT |
| XRP/USDT | $0,9291 | 54,8 | 3/5 | **LONG** |
| BNB/USDT | $557,63 | 54,8 | -1/5 | WAIT |

XRP LONG dicatat sebagai "dry-run, tidak dibuka" — tidak ada posisi dibuka,
tidak ada pesan Telegram terkirim. Sama seperti tes sebelumnya: XRP satu-satunya sinyal.

## 2. Tes unit logika — 28/28 PASS

Perintah: `.venv/bin/python /tmp/test_autopilot.py` (state + paper_trades
di-backup dulu dan dikembalikan sesudah tes, jadi tidak ada trade palsu tersisa)

- Config: capital $10, paper true, scan 15 menit ✅
- Spot sizing XRP: qty 10,761946 (= $10 / $0,9292), TP +0,75%, SL -0,50%,
  risiko $0,05 ✅
- Buka posisi → trades_today 1, cek TP hit / SL hit / harga tengah ✅
- Tutup di TP: P&L +$0,075, posisi bersih, P&L harian ter-update ✅
- Posisi ke-2 ditolak saat 1 posisi terbuka (max 1) ✅
- Stop rugi harian (-$0,25) memblokir entry baru ✅
- Limit 3 trade/hari memblokir entry baru ✅
- Callback (dengan tg.call dimock): auto:on/off mengubah state ✅,
  take:XRP membuka posisi + mengirim tombol [Tutup posisi] ✅,
  take saat posisi terbuka ditolak ✅, close:pos menutup posisi ✅,
  skip membalas "dilewatin" ✅, detail mengirim ulang analisa ✅
- /analisa LONG memasang tombol [✅ Ambil] [❌ Skip] [📊 Detail] ✅
- /status dan /auto memasang tombol [🤖 Auto ON] [⏸️ Auto OFF] ✅

## 3. Yang TIDAK dites live (butuh tap user di Telegram)

- Tap tombol sungguhan di HP user (callback_query asli dari Telegram).
  Parsing callback_data + answerCallbackQuery sudah dites di atas dengan mock;
  pengiriman pesan bertombol sungguhan dites sekali ke chat user (lihat bawah).
- Penutupan posisi otomatis oleh monitor (TP/SL hit live): logika
  check_position + close sudah dites dengan harga sintetis; monitor live
  baru terbukti saat ada posisi paper terbuka dan harga bergerak ke TP/SL.

## 4. Tes tombol sungguhan (setelah restart poller)

- Pesan tes bertombol dikirim ke chat user 5549247124 via poller baru
  (PID 2824, 2026-11-23 02:15 WIB): `sendMessage` dengan
  `reply_markup` inline keyboard [🤖 Auto ON] [⏸️ Auto OFF] diterima
  Telegram tanpa error (`TEST_MSG_SENT_OK`). Pesan itu ada di Telegram user.
- Autopilot default OFF — user menyalakan sendiri dengan /auto on atau
  tombol 🤖 Auto ON di Telegram.
- Poller baru (PID 2824) terverifikasi jalan: log `poll_bot.log` menunjukkan
  `getMe: enigmacircletradebot` + `autopilot thread started` +
  `[autopilot] loop jalan, auto=OFF, scan tiap 15 mnt`, tanpa traceback.

## Catatan penting

- Autopilot hanya ambil LONG (spot tidak bisa short; SHORT dilewati).
- SHORT dari tombol ✅ manual tetap dicatat sebagai paper simulasi saja.
- Live trading tetap OFF: paper_trading=true, tidak ada API key Binance.
