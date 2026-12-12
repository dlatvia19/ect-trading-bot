"""Unit test Forex TA Engine v2 — data sintetis (tanpa internet).

Jalankan:  python3 test_forex_ta_engine.py
Semua fetch live di-monkeypatch; yang diuji murni logika engine.
"""
from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np
import pandas as pd

import forex_ta_engine as eng


def make_df(start: float, drift: float, n: int = 120, seed: int = 7,
            vol: float = 0.0004) -> pd.DataFrame:
    """Candle sintetis: random walk + drift tetap. drift>0 uptrend."""
    rng = np.random.default_rng(seed)
    steps = drift + rng.normal(0, vol, n)
    close = start + np.cumsum(steps)
    open_ = np.concatenate([[start], close[:-1]])
    high = np.maximum(open_, close) + rng.uniform(0, vol / 2, n)
    low = np.minimum(open_, close) - rng.uniform(0, vol / 2, n)
    end = pd.Timestamp.now(tz="UTC").floor("15min") - pd.Timedelta(minutes=15)
    ts = pd.date_range(end=end, periods=n, freq="15min", tz="UTC")
    return pd.DataFrame({"ts": ts, "open": open_, "high": high,
                         "low": low, "close": close, "volume": 0.0})


def patch_env(h1_pts: int = 1, pivots_p: float = 1.10, dxy_chg: float = -0.10):
    """Mock semua sumber live: H1 bias, pivot, DXY, OHLCV (per-test)."""
    eng._h1_bias = lambda symbol, now=None: (h1_pts, "mock", {})
    eng._session = lambda: {"name": "London", "active": True}
    eng._daily_pivots = lambda ticker, now=None: {
        "p": pivots_p, "r1": pivots_p + 0.001, "s1": pivots_p - 0.001,
        "r2": pivots_p + 0.002, "s2": pivots_p - 0.002}
    eng.get_dxy = lambda: {"value": 103.0, "chg_pct": dxy_chg}


def run_case(name: str, df: pd.DataFrame, h1: int, expect: str,
             dxy_chg: float = -0.10):
    patch_env(h1_pts=h1, dxy_chg=dxy_chg)
    eng.fetch_forex_ohlcv = lambda symbol, timeframe="15m", limit=100: df
    ta = eng.analyse_forex_v2("EUR/USD")
    plan = eng.build_forex_plan_v2(ta)
    ok = ta["verdict"] == expect
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: verdict={ta['verdict']} "
          f"(harap {expect}) score={ta['score']}/{ta['score_max']} "
          f"RSI={ta['rsi14']} ADX={ta['adx']} StochK={ta['stoch_k']} "
          f"pattern={ta['pattern']} RR={plan.rr}")
    assert ok, f"{name}: {ta['verdict']} != {expect}"
    return ta, plan


def test_indicators():
    df = make_df(1.10, 0.0002)
    k, d = eng._stochastic(df)
    assert 0 <= float(k.iloc[-1]) <= 100, "Stoch di luar 0-100"
    adx, pdi, mdi = eng._adx(df)
    assert 0 <= float(adx.iloc[-1]) <= 100, "ADX di luar 0-100"
    tenkan, kijun, sa, sb, ct, cb = eng._ichimoku(df)
    assert np.isfinite(float(tenkan.iloc[-1])), "Tenkan NaN"
    assert float(ct.iloc[-1]) >= float(cb.iloc[-1]), "cloud top < bottom"
    fib = eng._fib_levels(df)
    assert fib["high"] > fib["236"] > fib["382"] > fib["500"] > fib["618"] > fib["786"] > fib["low"], "Fib tidak urut"
    print("[PASS] indikator: Stoch/ADX/Ichimoku/Fib dalam batas wajar")


def test_patterns():
    # Bullish engulfing buatan: candle merah lalu hijau menelan.
    df = make_df(1.10, 0.0, n=10)
    df.loc[8, ["open", "close"]] = [1.1000, 1.0990]
    df.loc[8, ["high", "low"]] = [1.1001, 1.0989]
    df.loc[9, ["open", "close"]] = [1.0988, 1.1002]
    df.loc[9, ["high", "low"]] = [1.1003, 1.0987]
    assert eng._candle_pattern(df) == "bullish_engulfing", "engulfing tidak kedeteksi"
    print("[PASS] pola candle: bullish_engulfing terdeteksi")


def test_session():
    s = eng._session()
    assert s["name"] and isinstance(s["active"], bool)
    print(f"[PASS] sesi sekarang: {s['name']} (aktif={s['active']})")


def main():
    test_indicators()
    test_patterns()
    test_session()
    # 1. Uptrend kuat + bias H1 naik + DXY turun -> LONG
    run_case("uptrend+H1 naik", make_df(1.10, 0.00004, seed=13), h1=1, expect="LONG")
    # 2. Downtrend kuat + bias H1 turun + DXY naik -> SHORT
    run_case("downtrend+H1 turun", make_df(1.10, -0.00004, seed=8), h1=-1,
             expect="SHORT", dxy_chg=0.10)
    # 3. Sideways (drift 0) -> WAIT
    run_case("sideways", make_df(1.10, 0.0, seed=9), h1=0, expect="WAIT")
    # 4. VETO: skor tembus 7 tapi bias H1 berlawanan -> WAIT + veto tercatat.
    # Stoch di-mock ke 60/50 supaya tidak overbought dan skor M15 penuh.
    orig_stoch = eng._stochastic
    orig_macd = eng._macd
    eng._stochastic = lambda df, k=14, d=3: (
        pd.Series([60.0] * len(df), index=df.index),
        pd.Series([50.0] * len(df), index=df.index))
    eng._macd = lambda close: (
        pd.Series([0.001] * len(close), index=close.index),
        pd.Series([0.0] * len(close), index=close.index),
        pd.Series([0.001] * len(close), index=close.index))
    patch_env(h1_pts=-1)
    eng.fetch_forex_ohlcv = lambda symbol, timeframe="15m", limit=100: make_df(1.10, 0.00012, seed=7)
    ta = eng.analyse_forex_v2("EUR/USD")
    eng._stochastic = orig_stoch
    eng._macd = orig_macd
    print(f"[{'PASS' if ta['verdict'] == 'WAIT' and ta['veto'] else 'FAIL'}] veto lawan H1: "
          f"verdict={ta['verdict']} score={ta['score']}/10 veto={'ya' if ta['veto'] else 'tidak'}")
    assert ta["verdict"] == "WAIT" and ta["veto"], "veto tidak jalan"
    # 5. Plan LONG punya RR >= 1.5 dan TP/SL wajar
    patch_env(h1_pts=1)
    eng.fetch_forex_ohlcv = lambda symbol, timeframe="15m", limit=100: make_df(1.10, 0.00004, seed=13)
    ta = eng.analyse_forex_v2("EUR/USD")
    plan = eng.build_forex_plan_v2(ta)
    assert plan.verdict == "LONG" and plan.rr >= 1.5, f"RR {plan.rr} < 1.5"
    assert plan.tp > plan.entry > plan.sl, "TP/entry/SL LONG tidak urut"
    print(f"[PASS] plan LONG: entry {plan.entry} TP {plan.tp} SL {plan.sl} RR 1:{plan.rr}")
    # 6. XAU/USD: unit dolar, TP $3 / SL $2 minimal
    patch_env(h1_pts=1)
    eng.fetch_forex_ohlcv = lambda symbol, timeframe="15m", limit=100: make_df(3500.0, 0.15, seed=7, vol=0.4)
    ta = eng.analyse_forex_v2("XAU/USD")
    plan = eng.build_forex_plan_v2(ta)
    assert plan.tp_dist >= 3.0 and plan.sl_dist >= 2.0, "TP/SL XAU di bawah lantai"
    print(f"[PASS] plan XAU: TP +${plan.tp_dist} SL -${plan.sl_dist}")
    # 7. Data basi (akhir pekan) tidak boleh jadi sinyal walau skor kuat
    patch_env(h1_pts=1)
    stale = make_df(1.10, 0.00004, seed=13)
    stale["ts"] = stale["ts"] - pd.Timedelta(days=2)
    eng.fetch_forex_ohlcv = lambda symbol, timeframe="15m", limit=100: stale
    ta = eng.analyse_forex_v2("EUR/USD")
    assert ta["verdict"] == "WAIT" and ta["data_status"] == "BASI", ta
    print("[PASS] data basi -> WAIT, bukan sinyal live")
    # 8. Candle berjalan dibuang (anti-repaint)
    fresh = make_df(1.10, 0.00004, seed=13)
    forming = fresh.iloc[[-1]].copy()
    forming["ts"] = pd.Timestamp.now(tz="UTC").floor("15min")
    eng.fetch_forex_ohlcv = lambda symbol, timeframe="15m", limit=100: pd.concat([fresh, forming], ignore_index=True)
    ta = eng.analyse_forex_v2("EUR/USD")
    assert ta["candles"] == len(fresh), (ta["candles"], len(fresh))
    print("[PASS] candle berjalan tidak ikut skor")
    print("\nSEMUA TEST LULUS")


if __name__ == "__main__":
    main()
