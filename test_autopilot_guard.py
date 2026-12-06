"""Unit test guard rugi harian autopilot (tanpa internet).

Jalankan:  .venv/bin/python test_autopilot_guard.py

Regresi kejadian 6 Des 2026 pagi WIB:
- SOL LONG SL 05:35 WIB -$0,1379, SOL LONG SL lagi 06:02 WIB -$0,1306
  (total -$0,2685, menembus batas $0,20) karena guard lama hanya cek
  PnL terealisasi sebelum buka trade kedua (-$0,1379 masih di atas
  -$0,20), tanpa mencadangkan risiko trade baru.
- Counter hari lama pakai UTC: reset 07:00 WIB menghapus rugi pagi itu,
  autopilot buka XRP 07:19 WIB di hari WIB yang sama.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import autopilot

FAILURES = []


def check(name: str, ok: bool, detail: str = ""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


CONFIG = {"capital_usd": 10.0, "autopilot": {"max_daily_loss_pct": 0.02}}

# Batas rugi harian = 2% dari $10 = $0,20
check("batas rugi harian $0,20",
      autopilot.max_daily_loss_usd(CONFIG) == 0.20)

# Pagi bersih: trade pertama risiko $0,1117 boleh jalan
st = {"daily_pnl_usd": 0.0}
check("trade pertama pagi hari lolos",
      not autopilot.daily_loss_guard_blocks(st, CONFIG, 0.1117))

# Setelah SL pertama -$0,1379: trade kedua risiko $0,1123 HARUS ditolak
# (kasus nyata 6 Des 2026 — dulu lolos, total jadi -$0,2685)
st = {"daily_pnl_usd": -0.1379}
check("trade kedua sesudah SL -$0,1379 ditolak",
      autopilot.daily_loss_guard_blocks(st, CONFIG, 0.1123))

# Rugi kecil masih boleh lanjut kalau risiko muat di sisa batas
st = {"daily_pnl_usd": -0.05}
check("rugi -$0,05 + risiko $0,08 masih lolos",
      not autopilot.daily_loss_guard_blocks(st, CONFIG, 0.08))
check("rugi -$0,05 + risiko $0,13 ditolak (buffer slippage)",
      autopilot.daily_loss_guard_blocks(st, CONFIG, 0.13))

# PnL sudah menembus batas: apa pun ditolak, termasuk risiko 0
st = {"daily_pnl_usd": -0.2685}
check("PnL -$0,2685 menutup hari itu",
      autopilot.daily_loss_guard_blocks(st, CONFIG, 0.0))

# Hari dihitung WIB: 2026-12-05T22:35Z = 2026-12-06 05:35 WIB
# (jam tutup SL SOL pertama) harus masuk hari 2026-12-06, bukan 12-05.
ts = datetime(2026, 12, 5, 22, 35, tzinfo=timezone.utc)
check("05:35 WIB masuk hari WIB yang sama",
      ts.astimezone(autopilot.WIB).strftime("%Y-%m-%d") == "2026-12-06")
check("_today() memakai WIB",
      autopilot._today() == datetime.now(autopilot.WIB).strftime("%Y-%m-%d"))

# reset_if_new_day: hari WIB sama -> counter tidak dihapus
st = {"day": autopilot._today(), "trades_today": 3, "daily_pnl_usd": -0.2685}
st = autopilot.reset_if_new_day(st)
check("counter hari WIB sama tidak ke-reset",
      st["trades_today"] == 3 and st["daily_pnl_usd"] == -0.2685)
# hari lama -> reset
st = {"day": "2026-12-05", "trades_today": 3, "daily_pnl_usd": -0.2685}
st = autopilot.reset_if_new_day(st)
check("hari WIB baru me-reset counter",
      st["day"] == autopilot._today() and st["trades_today"] == 0
      and st["daily_pnl_usd"] == 0.0)

print()
if FAILURES:
    print(f"GAGAL: {len(FAILURES)} test — {FAILURES}")
    sys.exit(1)
print("SEMUA LULUS")
