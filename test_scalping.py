"""Unit test mesin VIP SCALPING — sintetis, tanpa internet.
Jalankan: python3 test_scalping.py"""
import os
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd

import scalping as sc

PASS = 0


def check(name, cond):
    global PASS
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")
    assert cond, name
    PASS += 1


def df(rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"])


# Skor & klasifikasi
full = {k: 1.0 for k in sc.WEIGHTS}
check("skor penuh 100", sc.score_confluence(full)["score"] == 100)
check("NEED DATA mengurangi skor", sc.score_confluence({**full, "spread_vol": None})["score"] == 95)
check("A+ >=85", sc.classify(85) == "SIGNAL")
check("watchlist 75-84", sc.classify(84) == "WATCHLIST" and sc.classify(75) == "WATCHLIST")
check("<75 NO_TRADE", sc.classify(74) == "NO_TRADE")
check("swing dibatalkan", "swing" not in sc.MODES)

# Kill zone DST: 14:30 WIB = 07:30 UTC; London musim dingin 07:30 lokal
# (belum open), musim panas 08:30 BST (open).
winter = sc.kill_zone(datetime(2026, 1, 15, 7, 30, tzinfo=timezone.utc))
summer = sc.kill_zone(datetime(2026, 7, 15, 7, 30, tzinfo=timezone.utc))
check("kill zone DST-aware", winter["active"] is False and summer["active"] is True)
check("funding settlement", sc.funding_settlement_near(datetime(2026, 1, 15, 8, 3, tzinfo=timezone.utc)))

# CRT sweep low + close back
crt_df = df([(100, 101, 99, 100.5, 1), (100.5, 102, 100, 101, 1),
             (101, 101.5, 99.5, 100.8, 1)])
check("CRT BUY valid", sc.detect_crt(crt_df, 1)["valid"])
check("CRT SELL tidak valid di data sama", not sc.detect_crt(crt_df, -1)["valid"])

# Premium/discount + regime
check("discount", sc.premium_discount(102, 110, 100)["zone"] == "discount")
check("premium", sc.premium_discount(108, 110, 100)["zone"] == "premium")
check("compression", sc.atr_regime(0.5, 1.0)["regime"] == "compression")
check("expansion ekstrem", sc.atr_regime(2.5, 1.0)["regime"] == "expansion_extreme")

# OTE/FVG/OB
ote_df = df([(100 + i, 101 + i, 99 + i, 100.5 + i, 1) for i in range(20)])
check("OTE zone terbentuk", sc.ote_zone(ote_df, 1)["valid"])
fvg_df = df([(100, 100.5, 99.5, 100.2, 1), (100.2, 103, 100.2, 102.8, 1),
             (102.8, 103.5, 101.5, 103.2, 1)])
check("FVG bullish", sc.detect_fvg(fvg_df, 1)["valid"])

# Validasi level/lot/late entry
check("RR valid", sc.validate_levels("BUY", 100, 99, [101, 101.5, 102])["ok"])
check("SL sisi salah ditolak", not sc.validate_levels("BUY", 100, 101, [102])["ok"])
check("RR <1.5 ditolak", not sc.validate_levels("BUY", 100, 99, [100.5, 101, 101.2])["ok"])
lot = sc.lot_size("EUR/USD", 1000, 0.5, 1.1000, 1.0950)
check("lot EURUSD risiko $5/50pip=0.01", lot["lot"] == 0.01)
check("late entry >0.3R", sc.late_entry(100.4, 100, 99, "BUY"))
check("bukan late entry", not sc.late_entry(100.2, 100, 99, "BUY"))

# JSON ketat + format + tombol
sig = sc.build_signal_json("scalping", "XAU/USD", "BUY", 90, [3699, 3701],
                           3690, [3710, 3715, 3720], 2.0, 0.5,
                           {"lot": 0.01, "risk_usd": 5}, ["Bias searah"],
                           "CVD searah", "MSS M5", "close < SL",
                           "H4 naik/H1 naik", "trending", "London open",
                           "NEED DATA spread", ["spread_vol"],
                           datetime(2026, 1, 15, 8, 0, tzinfo=timezone.utc))
check("JSON valid", sc.validate_signal_json(sig)["ok"])
bad = dict(sig, score=70)
check("SIGNAL skor rendah ditolak", not sc.validate_signal_json(bad)["ok"])
txt = sc.format_vip_text(sig)
check("format VIP", "VIP SCALP" in txt and "Skor: 90/100" in txt and "Time Stop" in txt)
btns = sc.inline_buttons("abc123")
check("tombol inline 4", sum(len(r) for r in btns) == 4)

# Jurnal + circuit breaker + korelasi
with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, "j.jsonl")
    sc.journal_append({"symbol": "EUR/USD", "classification": "NO_TRADE", "score": 50}, path)
    sc.journal_append({"symbol": "EUR/USD", "classification": "SIGNAL",
                       "direction": "BUY", "score": 90}, path)
    recs = sc.journal_read(path)
    check("jurnal termasuk NO_TRADE", len(recs) == 2)
    check("korelasi EUR/GBP", sc.correlation_conflict("GBP/USD", "BUY", recs))
    losses = [{"outcome": "loss", "r_multiple": -1, "ts": datetime.now(timezone.utc).isoformat()}] * 3
    check("circuit breaker 3 loss", sc.circuit_breaker(losses)["blocked"])

print(f"\n{PASS} pass, 0 fail")

# --- master spec: config tunggal, pipeline, hash-chain, kill switch ---
assert sum(sc.WEIGHTS.values()) == 100
assert sc.PIPELINE_STAGES == ["SCAN", "SETUP", "WAIT", "ENTRY", "MANAGE", "EXIT"]
assert sc.pipeline_stage("SIGNAL") == "ENTRY"
assert sc.pipeline_stage("WATCHLIST") == "WAIT"
assert sc.pipeline_stage("NEED_DATA") == "SCAN"
assert sc.pipeline_stage("NO_TRADE", ["x"]) == "SETUP"
assert sc.pipeline_stage("SIGNAL", outcome="win") == "EXIT"
import tempfile, os as _os
_tmp = _os.path.join(tempfile.mkdtemp(), "j.jsonl")
sc.journal_append({"symbol": "XAU/USD", "classification": "NO_TRADE"}, _tmp)
sc.journal_append({"symbol": "BTC/USDT", "classification": "SIGNAL"}, _tmp)
_v = sc.journal_verify_chain(_tmp)
assert _v["ok"] and _v["checked"] == 2, _v
print("master-spec tests OK")
