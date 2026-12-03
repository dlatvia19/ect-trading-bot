"""Unit test Sniper panel (HalfTrend) — data sintetis (tanpa internet).

Jalankan:  python3 test_sniper.py
- Flip detection: naik lalu turun -> SELL; turun lalu naik -> BUY.
- Arah TP/SL benar untuk BUY dan SELL; SL minimal 1x ATR dari entry.
- No repaint: sinyal tidak berubah kalau bar berjalan ditambah/diubah.
- Statistik: TP dihitung hanya kalau kena SEBELUM SL.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np
import pandas as pd

import sniper

FAILURES = []


def check(name: str, ok: bool, detail: str = ""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def make_df(closes, start_ts="2026-11-28 00:00", freq="30min"):
    """Candle sintetis dari deret close. open = close sebelumnya,
    high/low = max/min(o, c) + sumbu kecil."""
    closes = np.asarray(closes, dtype=float)
    open_ = np.concatenate([[closes[0]], closes[:-1]])
    high = np.maximum(open_, closes) + 0.5
    low = np.minimum(open_, closes) - 0.5
    ts = pd.date_range(start_ts, periods=len(closes), freq=freq, tz="UTC")
    return pd.DataFrame({"ts": ts, "open": open_, "high": high,
                         "low": low, "close": closes, "volume": 0.0})


def ramp_then_reverse():
    """160 bar naik +2, lalu 160 bar turun -2 (dari 100)."""
    up = 100 + 2 * np.arange(160)
    down = up[-1] - 2 * np.arange(1, 161)
    return np.concatenate([up, down])


def fall_then_rise():
    """160 bar turun -2, lalu 160 bar naik +2 (dari 400)."""
    down = 400 - 2 * np.arange(160)
    up = down[-1] + 2 * np.arange(1, 161)
    return np.concatenate([down, up])


def test_flip_sell():
    df = sniper.halftrend(make_df(ramp_then_reverse()))
    sigs = sniper.collect_signals(df)
    ok = len(sigs) >= 1 and sigs[-1]["direction"] == "SELL"
    check("flip naik->turun = SELL", ok,
          f"sinyal={len(sigs)} terakhir={sigs[-1]['direction'] if sigs else '-'}")


def test_flip_buy():
    df = sniper.halftrend(make_df(fall_then_rise()))
    sigs = sniper.collect_signals(df)
    ok = len(sigs) >= 1 and sigs[-1]["direction"] == "BUY"
    check("flip turun->naik = BUY", ok,
          f"sinyal={len(sigs)} terakhir={sigs[-1]['direction'] if sigs else '-'}")


def test_direction_correctness():
    for name, closes in [("naik-turun", ramp_then_reverse()),
                         ("turun-naik", fall_then_rise())]:
        df = sniper.halftrend(make_df(closes))
        sigs = sniper.collect_signals(df)
        good = True
        for s in sigs:
            if s["direction"] == "BUY":
                good &= (s["sl"] < s["entry"] < s["tp1"] < s["tp2"] < s["tp3"])
                good &= (s["entry"] - s["sl"]) >= s["atr"] - 1e-9
            else:
                good &= (s["sl"] > s["entry"] > s["tp1"] > s["tp2"] > s["tp3"])
                good &= (s["sl"] - s["entry"]) >= s["atr"] - 1e-9
        check(f"arah TP/SL benar + SL>=1 ATR ({name})", bool(good),
              f"{len(sigs)} sinyal diperiksa")


def test_sl_widened_to_1atr():
    """Garis HalfTrend yang terlalu dekat entry harus dilebarkan ke 1 ATR."""
    ts = pd.date_range("2026-11-28", periods=3, freq="30min", tz="UTC")
    df = pd.DataFrame({
        "ts": ts, "open": [100.0, 100.0, 100.0], "high": [101.0, 101.0, 101.0],
        "low": [99.0, 99.0, 99.0], "close": [100.0, 100.0, 100.0],
        "volume": 0.0, "atr": [2.0, 2.0, 2.0],
        "ht": [99.9, 99.9, 99.9], "trend": [1, 1, 1], "flip": [0, 0, 1],
    })
    plan = sniper._plan_from_flip(df, 2)
    ok = (plan["direction"] == "BUY" and abs(plan["sl"] - 98.0) < 1e-9
          and abs(plan["tp1"] - 102.0) < 1e-9)
    check("SL dilebarkan ke 1 ATR (ht cuma 0.1 dari entry)",
          ok, f"sl={plan['sl']} tp1={plan['tp1']}")


def test_no_repaint():
    """Bar berjalan (belum tutup) tidak boleh mengubah sinyal."""
    closed = make_df(ramp_then_reverse())
    last_ts = pd.Timestamp(closed.iloc[-1]["ts"])
    # Bar berjalan: mulai 30 mnt setelah bar terakhir, sekarang baru +5 mnt.
    forming = pd.DataFrame({
        "ts": [last_ts + pd.Timedelta(minutes=30)],
        "open": [closed.iloc[-1]["close"]],
        "high": [closed.iloc[-1]["close"] + 50],   # lonjakan besar di bar berjalan
        "low": [closed.iloc[-1]["close"] - 50],
        "close": [closed.iloc[-1]["close"] + 50],
        "volume": [0.0],
    })
    full = pd.concat([closed, forming], ignore_index=True)
    now = last_ts + pd.Timedelta(minutes=35)
    dropped = sniper.drop_forming_bar(full, now=now)
    ok_len = len(dropped) == len(closed)
    sig_closed = sniper.collect_signals(sniper.halftrend(closed))
    sig_dropped = sniper.collect_signals(sniper.halftrend(dropped))
    ok_sig = ([(s["index"], s["direction"]) for s in sig_closed]
              == [(s["index"], s["direction"]) for s in sig_dropped])
    # Ubah isi bar berjalan ekstrem -> sinyal tetap sama.
    forming2 = forming.copy()
    forming2.loc[0, "close"] = closed.iloc[-1]["close"] - 80
    forming2.loc[0, "low"] = closed.iloc[-1]["close"] - 80
    full2 = pd.concat([closed, forming2], ignore_index=True)
    dropped2 = sniper.drop_forming_bar(full2, now=now)
    sig2 = sniper.collect_signals(sniper.halftrend(dropped2))
    ok_mut = ([(s["index"], s["direction"]) for s in sig_closed]
              == [(s["index"], s["direction"]) for s in sig2])
    check("no repaint: bar berjalan dibuang", ok_len and ok_sig and ok_mut,
          f"len {len(dropped)} vs {len(closed)}, sinyal sama={ok_sig}, "
          f"tetap sama setelah diubah={ok_mut}")


def test_stats_tp_before_sl():
    """Evaluator: TP3 kena sebelum SL -> +3R; SL kena duluan -> -1R."""
    ts = pd.date_range("2026-11-28", periods=6, freq="30min", tz="UTC")
    df = pd.DataFrame({
        "ts": ts,
        "open": [100, 100, 100, 100, 100, 100],
        "high": [101, 107, 101, 101, 101, 101],
        "low": [99, 99, 99, 97, 99, 99],
        "close": [100, 100, 100, 100, 100, 100],
        "volume": 0.0,
        "atr": [2.0] * 6, "ht": [98.0] * 6, "trend": [1] * 6,
        "flip": [0, 0, 0, 0, 0, 0],
    })
    # Sinyal 1 (BUY, bar 0): entry 100, sl 98, tp1 102, tp2 104, tp3 106.
    # Bar 1: high 107 -> TP3 kena sebelum SL. Sinyal 2 (BUY, bar 2):
    # entry 100, sl 98, bar 3 low 97 -> SL kena.
    sigs = [
        {"direction": "BUY", "entry": 100.0, "sl": 98.0, "risk": 2.0,
         "tp1": 102.0, "tp2": 104.0, "tp3": 106.0, "index": 0},
        {"direction": "BUY", "entry": 100.0, "sl": 98.0, "risk": 2.0,
         "tp1": 102.0, "tp2": 104.0, "tp3": 106.0, "index": 2},
    ]
    stats = sniper.evaluate_signals(df, sigs)
    ok = (stats["total"] == 2 and stats["tp3"] == 1 and stats["tp1"] == 1
          and stats["sl_hit"] == 1 and abs(stats["total_r"] - 2.0) < 1e-9)
    check("statistik: TP sebelum SL dihitung, SL duluan = -1R", ok, str(stats))


def test_stats_consistency():
    """Di data sintetis: tp1+sl_hit+unresolved == total, R dalam batas."""
    df = sniper.halftrend(make_df(ramp_then_reverse()))
    sigs = sniper.collect_signals(df)
    stats = sniper.evaluate_signals(df, sigs)
    ok = (stats["tp1"] + stats["sl_hit"] + stats["unresolved"] == stats["total"]
          and -stats["total"] <= stats["total_r"] <= 3 * stats["total"])
    check("statistik konsisten (tp1+sl+unresolved=total)", ok, str(stats))


if __name__ == "__main__":
    test_flip_sell()
    test_flip_buy()
    test_direction_correctness()
    test_sl_widened_to_1atr()
    test_no_repaint()
    test_stats_tp_before_sl()
    test_stats_consistency()
    print(f"\n{7 - len(FAILURES)}/7 lulus" if not FAILURES
          else f"\nGAGAL: {FAILURES}")
    sys.exit(1 if FAILURES else 0)
