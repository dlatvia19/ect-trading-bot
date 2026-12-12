"""Forex TA Tools Engine v2 — mesin analisa teknikal forex untuk robot.

Menggantikan skor /4 forex_signal.py (EMA+RSI+MACD+BB, 1 timeframe)
dengan confluence /10 + multi-timeframe, khusus forex (paper, eksekusi
manual oleh user — bot TIDAK eksekusi).

Struktur (mirip EA EnigmaSMC: bias H1 + entry M15):
  - Bias: EMA 9/21/50 di H1.
  - Entry: M15 — EMA stack, RSI 14, MACD 12/26/9, Bollinger 20/2,
    Stochastic 14/3/3, ADX 14 (+DI/-DI), Ichimoku (9/26/52),
    posisi vs pivot harian, pola candle (engulfing / pin bar).
  - Konteks: DXY (arah dolar) + sesi London/New York.

Skor /10 — +1 bullish / -1 bearish / 0 netral per komponen:
  1. Bias H1 (EMA stack)      6. ADX (>25 + arah DI)
  2. EMA stack M15            7. Ichimoku (harga vs cloud, Tenkan/Kijun)
  3. RSI 14                   8. Bollinger (posisi vs mid-band)
  4. MACD histogram           9. Pivot harian (harga vs P)
  5. Stochastic (%K vs %D)    10. DXY (selaras arah pair)
Verdict: LONG kalau skor >= 7, SHORT kalau <= -7, selain itu WAIT.
Veto: kalau bias H1 berlawanan arah, verdict jadi WAIT walau skor
lolos — jangan lawan trend besar.
Gerbang kualitas (anti sinyal asal bunyi): hanya candle yang SUDAH
TUTUP; data basi (candle tutup terakhir terlalu tua, mis. akhir pekan)
= WAIT; bias H1 wajib searah; ADX >= 20; RSI/Stochastic tidak jenuh;
harga tidak overextended dari EMA21 (>1,2 ATR); ruang ke
support/resistance cukup untuk target; pola candle berlawanan memveto;
di luar sesi London/New York ambang skor naik ke 8. Skor bukan
probabilitas menang dan bukan jaminan profit.

TP/SL (sama seperti forex_signal.py — untung tipis, jangan tamak):
  Majors TP 10 pips / SL 7 pips; XAU TP $3 / SL $2; SL dilebarkan
  ke 1x ATR kalau ATR lebih besar; TP dijaga >= 1.5x SL (RR >= 1.5).
Volume TIDAK dipakai — data Yahoo FX tidak bermakna.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from forex_data import YAHOO_SYMBOL, _fetch_yahoo, fetch_forex_ohlcv, get_dxy
from forex_signal import PIP, _tp_sl_distances
from ta import _atr, _ema, _macd, _rsi, _swing_levels

SCORE_MAX = 10
LONG_MIN = 7
SHORT_MIN = -7
TF_MINUTES = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "60m": 60, "1d": 1440}


def _utc_ts(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def closed_candles(df: pd.DataFrame, timeframe: str,
                   now: datetime | None = None) -> pd.DataFrame:
    """Hanya candle yang intervalnya sudah selesai (anti-repaint).

    Candle berjalan tidak pernah ikut skor: verdict tidak boleh berubah
    hanya karena candle yang sama belum tutup."""
    if df is None or df.empty:
        return df
    now_ts = _utc_ts(now or datetime.now(timezone.utc))
    minutes = TF_MINUTES.get(timeframe, 15)
    out = df.copy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    out = out[out["ts"] + pd.Timedelta(minutes=minutes) <= now_ts]
    return out.reset_index(drop=True)


def data_freshness(df: pd.DataFrame, timeframe: str,
                   now: datetime | None = None) -> dict:
    """Kesegaran candle tutup terakhir. Basi bila umur tutupnya melewati
    max(45 menit, 3x timeframe): scan 15 menit + toleransi delay feed,
    tapi data Jumat tidak boleh jadi sinyal Sabtu/Minggu."""
    now_ts = _utc_ts(now or datetime.now(timezone.utc))
    minutes = TF_MINUTES.get(timeframe, 15)
    if df is None or df.empty:
        return {"status": "BASI", "age_minutes": None, "candle_close": None,
                "max_age_minutes": max(45, minutes * 3)}
    close_ts = _utc_ts(df.iloc[-1]["ts"]) + pd.Timedelta(minutes=minutes)
    age = (now_ts - close_ts).total_seconds() / 60
    max_age = max(45, minutes * 3)
    # Timestamp masa depan = data tidak masuk akal, jangan diklaim live.
    status = "LIVE" if -5 <= age <= max_age else "BASI"
    return {"status": status, "age_minutes": round(age, 1),
            "candle_close": close_ts.isoformat(),
            "max_age_minutes": max_age}


# ---------------------------------------------------------------- indikator
def _stochastic(df: pd.DataFrame, k: int = 14, d: int = 3):
    """%K dan %D Stochastic. 0..100."""
    low_n = df["low"].rolling(k).min()
    high_n = df["high"].rolling(k).max()
    rng = (high_n - low_n).replace(0, np.nan)
    pct_k = 100 * (df["close"] - low_n) / rng
    return pct_k, pct_k.rolling(d).mean()


def _adx(df: pd.DataFrame, n: int = 14):
    """ADX Wilder + DI+ / DI-. Return (adx, plus_di, minus_di) series."""
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift()
    tr = pd.concat([high - low, (high - prev_close).abs(),
                    (low - prev_close).abs()], axis=1).max(axis=1)
    up = high.diff()
    down = -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    atr_w = tr.ewm(alpha=1 / n, adjust=False).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_w.replace(0, np.nan)
    minus_di = 100 * minus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_w.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1 / n, adjust=False).mean()
    return adx, plus_di, minus_di


def _ichimoku(df: pd.DataFrame):
    """Tenkan (9), Kijun (26), Senkou A/B, cloud top/bottom."""
    high, low = df["high"], df["low"]
    tenkan = (high.rolling(9).max() + low.rolling(9).min()) / 2
    kijun = (high.rolling(26).max() + low.rolling(26).min()) / 2
    senkou_a = (tenkan + kijun) / 2
    senkou_b = (high.rolling(52).max() + low.rolling(52).min()) / 2
    cloud_top = pd.concat([senkou_a, senkou_b], axis=1).max(axis=1)
    cloud_bottom = pd.concat([senkou_a, senkou_b], axis=1).min(axis=1)
    return tenkan, kijun, senkou_a, senkou_b, cloud_top, cloud_bottom


def _daily_pivots(ticker: str, now: datetime | None = None) -> dict | None:
    """Pivot klasik (P, R1, S1, R2, S2) dari candle harian terakhir
    yang sudah lengkap. None kalau data tidak cukup / terlalu tua."""
    try:
        df = _fetch_yahoo(ticker, range_="5d", interval="1d")
    except Exception:
        return None
    if df is None or len(df) < 2:
        return None
    df = closed_candles(df, "1d", now)
    if df is None or len(df) < 1:
        return None
    prev = df.iloc[-1]  # hari terakhir yang benar-benar sudah tutup
    now_ts = _utc_ts(now or datetime.now(timezone.utc))
    if now_ts - _utc_ts(prev["ts"]) > pd.Timedelta(days=4):
        return None
    p = (float(prev["high"]) + float(prev["low"]) + float(prev["close"])) / 3
    return {
        "p": p,
        "r1": 2 * p - float(prev["low"]),
        "s1": 2 * p - float(prev["high"]),
        "r2": p + (float(prev["high"]) - float(prev["low"])),
        "s2": p - (float(prev["high"]) - float(prev["low"])),
    }


def _fib_levels(df: pd.DataFrame, window: int = 20) -> dict:
    """Level retracement Fibonacci dari swing high/low 20 candle terakhir."""
    recent = df.tail(window)
    hi, lo = float(recent["high"].max()), float(recent["low"].min())
    span = hi - lo
    return {
        "high": hi, "low": lo,
        "236": hi - 0.236 * span, "382": hi - 0.382 * span,
        "500": hi - 0.500 * span, "618": hi - 0.618 * span,
        "786": hi - 0.786 * span,
    }


def _candle_pattern(df: pd.DataFrame) -> str:
    """Pola 1-2 candle terakhir: engulfing / pin bar / none."""
    if len(df) < 2:
        return "none"
    prev, cur = df.iloc[-2], df.iloc[-1]
    po, pc = float(prev["open"]), float(prev["close"])
    co, cc = float(cur["open"]), float(cur["close"])
    ch, cl = float(cur["high"]), float(cur["low"])
    body = abs(cc - co)
    if body == 0:
        return "doji"
    # Engulfing: badan candle ini menelan badan candle sebelumnya.
    if pc < po and cc > co and cc >= po and co <= pc:
        return "bullish_engulfing"
    if pc > po and cc < co and cc <= po and co >= pc:
        return "bearish_engulfing"
    # Pin bar: sumbu panjang satu arah, badan kecil.
    lower_wick = min(co, cc) - cl
    upper_wick = ch - max(co, cc)
    if lower_wick > 2 * body and upper_wick < 0.5 * body:
        return "bullish_pin"
    if upper_wick > 2 * body and lower_wick < 0.5 * body:
        return "bearish_pin"
    return "none"


def _session() -> dict:
    """Sesi forex dari jam UTC sekarang. London 07-16, New York 12-21."""
    h = datetime.now(timezone.utc).hour + datetime.now(timezone.utc).minute / 60
    if 12 <= h < 16:
        return {"name": "London+New York (overlap)", "active": True}
    if 7 <= h < 12:
        return {"name": "London", "active": True}
    if 16 <= h < 21:
        return {"name": "New York", "active": True}
    if 0 <= h < 7:
        return {"name": "Asia", "active": False}
    return {"name": "Sepi (tutup NY)", "active": False}


def _dxy_points(symbol: str, dxy: dict | None) -> tuple[int, str]:
    """Arah DXY selaras dengan pair? EUR/GBP/XAU: DXY turun = bullish.
    USD/JPY: DXY naik = bullish (JPY melemah)."""
    if not dxy:
        return 0, "DXY tidak tersedia"
    chg = dxy["chg_pct"]
    if symbol == "USD/JPY":
        if chg > 0.05:
            return 1, f"DXY naik {chg:+.2f}%: selaras LONG USD/JPY"
        if chg < -0.05:
            return -1, f"DXY turun {chg:+.2f}%: lawan LONG USD/JPY"
        return 0, f"DXY datar {chg:+.2f}%"
    if chg < -0.05:
        return 1, f"DXY turun {chg:+.2f}%: selaras LONG {symbol}"
    if chg > 0.05:
        return -1, f"DXY naik {chg:+.2f}%: lawan LONG {symbol}"
    return 0, f"DXY datar {chg:+.2f}%"


# ------------------------------------------------------------------- analisa
@dataclass
class ForexPlanV2:
    symbol: str
    timeframe: str
    verdict: str          # LONG | SHORT | WAIT
    entry: float
    tp: float
    sl: float
    tp_dist: float        # pip (atau $ untuk XAU)
    sl_dist: float
    rr: float
    reasons: list


def _h1_bias(symbol: str, now: datetime | None = None) -> tuple[int, str, dict]:
    """Bias H1 dari EMA stack candle tutup. Return (poin, alasan, EMA)."""
    df = fetch_forex_ohlcv(symbol, "1h", limit=100)
    df = closed_candles(df, "1h", now) if df is not None else None
    if df is None or len(df) < 60:
        return 0, "Bias H1: data tidak cukup", {}
    fresh = data_freshness(df, "1h", now)
    if fresh["status"] != "LIVE":
        return 0, "Bias H1: data basi, tidak dipakai", {"freshness": fresh}
    close = df["close"]
    e9, e21, e50 = float(_ema(close, 9).iloc[-1]), float(_ema(close, 21).iloc[-1]), float(_ema(close, 50).iloc[-1])
    if e9 > e21 > e50:
        return 1, "Bias H1: EMA 9>21>50 (uptrend)", {"ema9": e9, "ema21": e21, "ema50": e50}
    if e9 < e21 < e50:
        return -1, "Bias H1: EMA 9<21<50 (downtrend)", {"ema9": e9, "ema21": e21, "ema50": e50}
    return 0, "Bias H1: EMA campur (no trend)", {"ema9": e9, "ema21": e21, "ema50": e50}


def analyse_forex_v2(symbol: str, timeframe: str = "15m",
                     now: datetime | None = None) -> dict:
    """Analisa TA engine v2 untuk 1 pair forex. Raise kalau data gagal.

    Skor hanya dari candle tutup. Data basi tetap dihitung untuk
    ditampilkan sebagai konteks, tapi verdict dipaksa WAIT."""
    symbol = symbol.upper()
    if symbol not in YAHOO_SYMBOL:
        raise ValueError(f"Pair forex tidak dikenal: {symbol}")
    df = fetch_forex_ohlcv(symbol, timeframe)
    if df is None:
        raise RuntimeError(f"Gagal ambil data {symbol} {timeframe} dari Yahoo Finance")
    df = closed_candles(df, timeframe, now)
    if df is None or len(df) < 60:
        raise ValueError(f"Data candle tutup kurang untuk {symbol} {timeframe}")
    freshness = data_freshness(df, timeframe, now)

    close = df["close"]
    df["ema9"] = _ema(close, 9)
    df["ema21"] = _ema(close, 21)
    df["ema50"] = _ema(close, 50)
    df["rsi14"] = _rsi(close, 14)
    macd_line, macd_sig, macd_hist = _macd(close)
    df["macd"], df["macd_signal"], df["macd_hist"] = macd_line, macd_sig, macd_hist
    df["bb_mid"] = close.rolling(20).mean()
    bb_std = close.rolling(20).std()
    df["bb_upper"] = df["bb_mid"] + 2 * bb_std
    df["bb_lower"] = df["bb_mid"] - 2 * bb_std
    df["atr14"] = _atr(df, 14)
    df["stoch_k"], df["stoch_d"] = _stochastic(df)
    df["adx"], df["plus_di"], df["minus_di"] = _adx(df)
    (df["tenkan"], df["kijun"], df["senkou_a"], df["senkou_b"],
     df["cloud_top"], df["cloud_bottom"]) = _ichimoku(df)

    last = df.iloc[-1]
    price = float(last["close"])
    res, sup = _swing_levels(df, 20)
    rsi = float(last["rsi14"])
    atr = float(last["atr14"])
    stoch_k, stoch_d = float(last["stoch_k"]), float(last["stoch_d"])
    adx = float(last["adx"])
    plus_di, minus_di = float(last["plus_di"]), float(last["minus_di"])
    fib = _fib_levels(df)
    pivots = _daily_pivots(YAHOO_SYMBOL[symbol], now)
    pattern = _candle_pattern(df)
    session = _session()
    try:
        dxy = get_dxy()
        # DXY basi (akhir pekan/delay) tidak boleh ikut skor.
        if dxy and dxy.get("timestamp"):
            dxy_age = ((_utc_ts(now or datetime.now(timezone.utc))
                        - _utc_ts(dxy["timestamp"])).total_seconds() / 60)
            if dxy_age > 60 or dxy_age < -5:
                dxy = None
    except Exception:
        dxy = None

    h1_pts, h1_reason, h1_ema = _h1_bias(symbol, now)

    # --- skor /10 ---
    pts, reasons = 0, []

    def add(p: int, text: str):
        nonlocal pts
        pts += p
        reasons.append(text)

    add(h1_pts, h1_reason)
    # 2. EMA stack M15
    if last["ema9"] > last["ema21"] > last["ema50"]:
        add(1, "EMA M15 9>21>50: uptrend")
    elif last["ema9"] < last["ema21"] < last["ema50"]:
        add(-1, "EMA M15 9<21<50: downtrend")
    else:
        add(0, "EMA M15 campur: no trend jelas")
    # 3. RSI
    if 45 <= rsi <= 70:
        add(1, f"RSI {rsi:.0f}: momentum naik sehat")
    elif 30 <= rsi < 45:
        add(-1, f"RSI {rsi:.0f}: momentum turun")
    elif rsi > 70:
        add(0, f"RSI {rsi:.0f}: overbought, jangan kejar")
    else:
        add(0, f"RSI {rsi:.0f}: oversold, tunggu konfirmasi")
    # 4. MACD (nol = netral, bukan bearish)
    if float(last["macd_hist"]) > 0:
        add(1, "MACD hist > 0: bullish")
    elif float(last["macd_hist"]) < 0:
        add(-1, "MACD hist < 0: bearish")
    else:
        add(0, "MACD hist = 0: netral")
    # 5. Stochastic
    if stoch_k > stoch_d and stoch_k < 80:
        add(1, f"Stoch %K {stoch_k:.0f} > %D {stoch_d:.0f}: naik")
    elif stoch_k < stoch_d and stoch_k > 20:
        add(-1, f"Stoch %K {stoch_k:.0f} < %D {stoch_d:.0f}: turun")
    elif stoch_k >= 80:
        add(0, f"Stoch %K {stoch_k:.0f}: overbought")
    elif stoch_k <= 20:
        add(0, f"Stoch %K {stoch_k:.0f}: oversold")
    else:
        add(0, f"Stoch %K {stoch_k:.0f} / %D {stoch_d:.0f}: datar")
    # 6. ADX
    if adx > 25 and plus_di > minus_di:
        add(1, f"ADX {adx:.0f} (>25): trend naik kuat")
    elif adx > 25 and minus_di > plus_di:
        add(-1, f"ADX {adx:.0f} (>25): trend turun kuat")
    else:
        add(0, f"ADX {adx:.0f} (<25): market sideways, trend lemah")
    # 7. Ichimoku
    cloud_top, cloud_bottom = float(last["cloud_top"]), float(last["cloud_bottom"])
    if price > cloud_top and float(last["tenkan"]) > float(last["kijun"]):
        add(1, "Ichimoku: harga di atas cloud, Tenkan>Kijun")
    elif price < cloud_bottom and float(last["tenkan"]) < float(last["kijun"]):
        add(-1, "Ichimoku: harga di bawah cloud, Tenkan<Kijun")
    else:
        add(0, "Ichimoku: harga di dalam/di dekat cloud")
    # 8. Bollinger
    bb_mid, bb_up, bb_lo = float(last["bb_mid"]), float(last["bb_upper"]), float(last["bb_lower"])
    if bb_mid < price < bb_up:
        add(1, "Harga di atas BB tengah (di bawah upper)")
    elif bb_lo < price < bb_mid:
        add(-1, "Harga di bawah BB tengah (di atas lower)")
    else:
        add(0, "Harga di luar band Bollinger: overextended")
    # 9. Pivot harian
    if pivots:
        if price > pivots["p"]:
            add(1, f"Harga di atas pivot harian {pivots['p']:.{2 if symbol in ('USD/JPY', 'XAU/USD') else 4}f}")
        else:
            add(-1, f"Harga di bawah pivot harian {pivots['p']:.{2 if symbol in ('USD/JPY', 'XAU/USD') else 4}f}")
    else:
        add(0, "Pivot harian tidak tersedia")
    # 10. DXY
    dxy_pts, dxy_reason = _dxy_points(symbol, dxy)
    add(dxy_pts, dxy_reason)

    score = int(pts)
    # Gerbang kualitas: skor tinggi saja tidak cukup. Komponen skor
    # banyak yang berkorelasi (EMA/Ichimoku/BB/pivot sama-sama membaca
    # arah), jadi setup wajib lolos cek independen di bawah.
    threshold = LONG_MIN if session["active"] else LONG_MIN + 1
    candidate = "LONG" if score >= threshold else (
        "SHORT" if score <= -threshold else "WAIT")
    blocked: list[str] = []
    if freshness["status"] != "LIVE":
        blocked.append(
            f"DATA BASI: candle tutup terakhir {freshness['age_minutes']} menit lalu "
            f"(batas {freshness['max_age_minutes']} menit) — bukan sinyal live")
    if candidate == "LONG" and h1_pts != 1:
        blocked.append("Bias H1 belum searah naik")
    if candidate == "SHORT" and h1_pts != -1:
        blocked.append("Bias H1 belum searah turun")
    if candidate != "WAIT" and adx < 20:
        blocked.append(f"ADX {adx:.0f} < 20: tren terlalu lemah/sideways")
    # Jenuh = RSI dan Stochastic sama-sama ekstrem. Satu indikator saja
    # bisa lama jenuh di tren kuat dan tidak cukup untuk memveto.
    if candidate == "LONG" and rsi > 70 and stoch_k >= 80:
        blocked.append("Momentum jenuh beli (RSI+Stochastic) — jangan kejar harga")
    if candidate == "SHORT" and rsi < 30 and stoch_k <= 20:
        blocked.append("Momentum jenuh jual (RSI+Stochastic) — jangan kejar harga")
    if candidate != "WAIT" and atr > 0 and abs(price - float(last["ema21"])) > 1.2 * atr:
        blocked.append("Harga overextended >1,2 ATR dari EMA21 — tunggu pullback")
    if candidate == "LONG" and pattern in ("bearish_engulfing", "bearish_pin"):
        blocked.append("Pola candle tutup berlawanan arah LONG")
    if candidate == "SHORT" and pattern in ("bullish_engulfing", "bullish_pin"):
        blocked.append("Pola candle tutup berlawanan arah SHORT")
    # Ruang target: TP tidak boleh langsung menabrak swing terdekat.
    tp_dist, _sl_dist = _tp_sl_distances(symbol, atr)
    tp_room_needed = tp_dist * (1.0 if symbol == "XAU/USD" else PIP[symbol]) * 0.5
    if candidate == "LONG" and res - price < tp_room_needed:
        blocked.append("Resistance terdekat terlalu dekat — ruang TP sempit")
    if candidate == "SHORT" and price - sup < tp_room_needed:
        blocked.append("Support terdekat terlalu dekat — ruang TP sempit")
    if candidate == "WAIT" and abs(score) >= LONG_MIN and not session["active"]:
        blocked.append(f"Sesi {session['name']} sepi: ambang skor naik ke {threshold}")
    verdict = candidate if candidate != "WAIT" and not blocked else "WAIT"
    veto = ""
    if score >= LONG_MIN and h1_pts < 0:
        veto = "VETO: skor LONG tapi bias H1 turun — jangan lawan trend besar."
    elif score <= SHORT_MIN and h1_pts > 0:
        veto = "VETO: skor SHORT tapi bias H1 naik — jangan lawan trend besar."
    if veto:
        reasons.append(veto)
    for b in blocked:
        reasons.append(f"WAIT: {b}.")

    if pattern != "none":
        reasons.append(f"Pola candle: {pattern.replace('_', ' ')}")

    return {
        "symbol": symbol, "timeframe": timeframe, "engine": "forex-ta-v2",
        "price": price, "timestamp": str(last["ts"]), "candles": len(df),
        "ema9": float(last["ema9"]), "ema21": float(last["ema21"]),
        "ema50": float(last["ema50"]),
        "h1_bias": h1_pts, "h1_ema": h1_ema,
        "rsi14": round(rsi, 2),
        "macd": round(float(last["macd"]), 6),
        "macd_signal": round(float(last["macd_signal"]), 6),
        "macd_hist": round(float(last["macd_hist"]), 6),
        "bb_mid": bb_mid, "bb_upper": bb_up, "bb_lower": bb_lo,
        "atr14": atr,
        "stoch_k": round(stoch_k, 1), "stoch_d": round(stoch_d, 1),
        "adx": round(adx, 1), "plus_di": round(plus_di, 1), "minus_di": round(minus_di, 1),
        "tenkan": float(last["tenkan"]), "kijun": float(last["kijun"]),
        "cloud_top": cloud_top, "cloud_bottom": cloud_bottom,
        "pivots": pivots, "fib": fib, "pattern": pattern,
        "session": session, "dxy": dxy,
        "resistance": res, "support": sup,
        "score": score, "score_max": SCORE_MAX,
        "verdict": verdict, "veto": veto, "reasons": reasons,
        "data_status": freshness["status"],
        "data_age_minutes": freshness["age_minutes"],
        "candle_close": freshness["candle_close"],
        "blocked_reasons": blocked,
        "score_threshold": threshold,
    }


def build_forex_plan_v2(ta: dict) -> ForexPlanV2:
    """TP/SL dari hasil analisa v2. Hanya LONG/SHORT yang dapat entry."""
    symbol, price = ta["symbol"], ta["price"]
    tp_dist, sl_dist = _tp_sl_distances(symbol, ta["atr14"])
    # XAU distances sudah dalam dolar (bukan pip), jadi unit = 1.0.
    # PIP['XAU/USD'] = 0.01 akan membuat TP/SL 100x terlalu rapat.
    unit = 1.0 if symbol == "XAU/USD" else PIP[symbol]
    if ta["verdict"] == "LONG":
        entry = price
        tp, sl = price + tp_dist * unit, price - sl_dist * unit
    elif ta["verdict"] == "SHORT":
        entry = price
        tp, sl = price - tp_dist * unit, price + sl_dist * unit
    else:
        entry = price
        tp = sl = price
    rr = (abs(tp - entry) / abs(entry - sl)) if ta["verdict"] != "WAIT" and entry != sl else 0.0
    return ForexPlanV2(
        symbol=symbol, timeframe=ta["timeframe"], verdict=ta["verdict"],
        entry=round(entry, 5), tp=round(tp, 5), sl=round(sl, 5),
        tp_dist=round(tp_dist, 2), sl_dist=round(sl_dist, 2),
        rr=round(rr, 2), reasons=ta["reasons"],
    )


def format_forex_v2(ta: dict, plan: ForexPlanV2) -> str:
    """Teks analisa forex engine v2 untuk Telegram."""
    emoji = {"LONG": "🟢 LONG", "SHORT": "🔴 SHORT", "WAIT": "⏸️ WAIT"}.get(plan.verdict, plan.verdict)
    dec = 2 if ta["symbol"] in ("USD/JPY", "XAU/USD") else 4
    unit_label = "$" if ta["symbol"] == "XAU/USD" else "pips"
    dxy = ta.get("dxy") or {}
    piv = ta.get("pivots") or {}
    fib = ta.get("fib") or {}
    lines = [
        f"💱 *{ta['symbol']}* ({ta['timeframe']}) — {ta['price']:,.{dec}f}  [TA Engine v2]",
        f"Bias H1: {'🔼 naik' if ta['h1_bias'] > 0 else ('🔽 turun' if ta['h1_bias'] < 0 else '➖ netral')} | "
        f"Sesi: {ta['session']['name']}",
        f"Data: {ta.get('data_status', 'BASI')} · candle tutup {ta.get('candle_close') or '—'} "
        f"({ta.get('data_age_minutes')} menit lalu)",
        f"EMA9 {ta['ema9']:,.{dec}f} / EMA21 {ta['ema21']:,.{dec}f} / EMA50 {ta['ema50']:,.{dec}f}",
        f"RSI 14: {ta['rsi14']} | MACD hist: {ta['macd_hist']} | ATR: {ta['atr14']:.{dec}f}",
        f"Stoch %K {ta['stoch_k']} / %D {ta['stoch_d']} | ADX {ta['adx']} (+DI {ta['plus_di']} / -DI {ta['minus_di']})",
        f"Ichimoku: Tenkan {ta['tenkan']:,.{dec}f} / Kijun {ta['kijun']:,.{dec}f} / Cloud {ta['cloud_bottom']:,.{dec}f}–{ta['cloud_top']:,.{dec}f}",
    ]
    if piv:
        lines.append(f"Pivot: P {piv['p']:,.{dec}f} | R1 {piv['r1']:,.{dec}f} | S1 {piv['s1']:,.{dec}f}")
    if fib:
        lines.append(f"Fib 38.2%: {fib['382']:,.{dec}f} | 50%: {fib['500']:,.{dec}f} | 61.8%: {fib['618']:,.{dec}f}")
    lines.append(f"Support: {ta['support']:,.{dec}f} | Resistance: {ta['resistance']:,.{dec}f}")
    if dxy:
        lines.append(f"DXY: {dxy['value']:.2f} ({dxy['chg_pct']:+.2f}%)")
    lines += [
        f"Score TA: *{ta['score']}/{ta['score_max']}* (ambang ±{ta.get('score_threshold', 7)} + gerbang kualitas; skor bukan probabilitas menang)",
        "",
        f"Verdict: *{emoji}*",
    ]
    for r in ta["reasons"]:
        lines.append(f"• {r}")
    if plan.verdict != "WAIT":
        lines += [
            "",
            f"Entry: {plan.entry:,.{dec}f}",
            f"TP: {plan.tp:,.{dec}f} (+{plan.tp_dist} {unit_label}) | "
            f"SL: {plan.sl:,.{dec}f} (-{plan.sl_dist} {unit_label}) | RR 1:{plan.rr}",
        ]
    else:
        lines += ["", "Tidak ada setup yang memenuhi syarat — jangan paksa entry."]
    lines += ["",
              "📝 SIGNAL FOREX REAL-TIME — eksekusi manual di broker lu, bot tidak eksekusi.",
              "⚠️ Sinyal bukan jaminan profit. Jangan pakai uang panas."]
    return "\n".join(lines)


def analyse_symbol_forex_v2(symbol: str, timeframe: str = "15m") -> tuple[str, dict, ForexPlanV2]:
    """Satu pintu analisa forex v2: (teks, ta, plan)."""
    ta = analyse_forex_v2(symbol, timeframe)
    plan = build_forex_plan_v2(ta)
    return format_forex_v2(ta, plan), ta, plan
