"""TA engine — Binance (spot) public data via ccxt, fallback REST ke binance.vision.

Kenapa ada fallback & pre-seed market:
- api.binance.com -> HTTP 451 di VM ini (restricted location).
  data-api.binance.vision -> 200, jadi itu URL publik utama.
- ccxt Binance secara default trust_env=False (bypass egress proxy)
  dan load_markets() memanggil fapi (futures) -> 451 juga.
  Solusinya: session.trust_env=True + set_markets() untuk 5 pair
  watchlist saja, jadi load_markets tidak pernah dipanggil.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import ccxt
import numpy as np
import pandas as pd
import requests

VISION = "https://data-api.binance.vision/api/v3"
API_BINANCE = "https://api.binance.com/api/v3"
WATCHLIST = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "BNB/USDT"]


def make_exchange():
    ex = ccxt.binance({
        "urls": {"api": {
            "public": VISION,
            "private": VISION,
            "v1": "https://data-api.binance.vision/api/v1",
        }},
        "options": {"defaultType": "spot"},
        "enableRateLimit": True,
    })
    # Wajib di VM ini: pakai egress proxy dari env (HTTPS_PROXY).
    ex.session.trust_env = True
    # Pre-seed 5 market saja — hindari load_markets() -> fapi 451.
    markets = {}
    for sym in WATCHLIST:
        base, quote = sym.split("/")
        markets[sym] = {
            "id": base + quote, "symbol": sym, "base": base, "quote": quote,
            "baseId": base, "quoteId": quote, "active": True, "spot": True,
            "type": "spot", "precision": {"amount": 8, "price": 8},
            "limits": {"amount": {"min": 0.00001}},
        }
    ex.set_markets(markets)
    return ex


def _fetch_ohlcv_rest(symbol: str, timeframe: str, limit: int = 200) -> pd.DataFrame:
    """Fallback langsung ke Binance Vision REST (requests, pakai proxy env)."""
    ccxt_symbol = symbol.replace("/", "")
    for base in (VISION, API_BINANCE):
        try:
            r = requests.get(
                f"{base}/klines",
                params={"symbol": ccxt_symbol, "interval": timeframe, "limit": limit},
                timeout=15,
            )
            r.raise_for_status()
            rows = r.json()
            df = pd.DataFrame(rows, columns=[
                "ts", "open", "high", "low", "close", "volume",
                "close_ts", "quote_vol", "trades", "taker_buy_base",
                "taker_buy_quote", "ignore",
            ])
            df = df[["ts", "open", "high", "low", "close", "volume"]].astype(float)
            df["ts"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
            return df
        except Exception:
            continue
    raise RuntimeError(f"Gagal ambil OHLCV {symbol} {timeframe} dari semua endpoint Binance")


TF_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30,
              "1h": 60, "2h": 120, "4h": 240, "1d": 1440}


def closed_candles(df: pd.DataFrame, timeframe: str,
                   now: datetime | None = None) -> pd.DataFrame:
    """Hanya candle tutup — candle berjalan tidak boleh ikut skor
    (anti-repaint: verdict tidak berubah di tengah candle yang sama)."""
    if df is None or df.empty:
        return df
    now_ts = pd.Timestamp(now or datetime.now(timezone.utc))
    if now_ts.tzinfo is None:
        now_ts = now_ts.tz_localize("UTC")
    out = df.copy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    minutes = TF_MINUTES.get(timeframe, 15)
    out = out[out["ts"] + pd.Timedelta(minutes=minutes) <= now_ts]
    return out.reset_index(drop=True)


def fetch_ohlcv(symbol: str, timeframe: str = "15m", limit: int = 200) -> pd.DataFrame:
    """Ambil OHLCV via ccxt dulu, fallback REST kalau ccxt gagal.
    Hasil selalu candle yang sudah tutup saja."""
    try:
        ex = make_exchange()
        raw = ex.fetch_ohlcv(symbol, timeframe, limit=limit)
        df = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "volume"])
        df["ts"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
        df = df.astype({"open": float, "high": float, "low": float, "close": float, "volume": float})
    except Exception:
        df = _fetch_ohlcv_rest(symbol, timeframe, limit)
    return closed_candles(df, timeframe)


def _ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    gain = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def _macd(close: pd.Series):
    ema12 = _ema(close, 12)
    ema26 = _ema(close, 26)
    line = ema12 - ema26
    sig = line.ewm(span=9, adjust=False).mean()
    return line, sig, line - sig


def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - df["close"].shift()).abs(),
        (df["low"] - df["close"].shift()).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def _swing_levels(df: pd.DataFrame, window: int = 20):
    recent = df.tail(window)
    return float(recent["high"].max()), float(recent["low"].min())


def analyse(symbol: str, timeframe: str = "15m", limit: int = 200) -> dict:
    """Hitung semua indikator + confluence score -5..+5.

    Score: +1 per sinyal bullish, -1 per sinyal bearish:
      EMA stack, RSI, MACD histogram, harga vs Bollinger tengah, volume.
    """
    df = fetch_ohlcv(symbol, timeframe, limit)
    if len(df) < 60:
        raise ValueError(f"Data kurang: {len(df)} candle untuk {symbol} {timeframe}")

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
    df["vol_sma20"] = df["volume"].rolling(20).mean()

    last = df.iloc[-1]
    price = float(last["close"])
    res, sup = _swing_levels(df, 20)

    reasons, score = [], 0

    # 1. EMA stack
    if last["ema9"] > last["ema21"] > last["ema50"]:
        score += 1; reasons.append("EMA 9>21>50: uptrend")
    elif last["ema9"] < last["ema21"] < last["ema50"]:
        score -= 1; reasons.append("EMA 9<21<50: downtrend")
    else:
        reasons.append("EMA campur: no trend jelas")

    # 2. RSI
    rsi = float(last["rsi14"])
    if 45 <= rsi <= 70:
        score += 1; reasons.append(f"RSI {rsi:.0f}: momentum naik sehat")
    elif 30 <= rsi < 45:
        score -= 1; reasons.append(f"RSI {rsi:.0f}: momentum turun")
    elif rsi > 70:
        reasons.append(f"RSI {rsi:.0f}: overbought, jangan kejar")
    else:
        reasons.append(f"RSI {rsi:.0f}: oversold, tunggu konfirmasi")

    # 3. MACD histogram
    if float(last["macd_hist"]) > 0:
        score += 1; reasons.append("MACD hist > 0: bullish")
    else:
        score -= 1; reasons.append("MACD hist < 0: bearish")

    # 4. Harga vs Bollinger tengah
    if price > float(last["bb_mid"]):
        score += 1; reasons.append("Harga di atas BB tengah")
    else:
        score -= 1; reasons.append("Harga di bawah BB tengah")

    # 5. Volume
    if float(last["volume"]) > float(last["vol_sma20"]):
        score += 1; reasons.append("Volume di atas rata-rata 20")
    else:
        score -= 1; reasons.append("Volume di bawah rata-rata 20")

    if score >= 3:
        verdict = "LONG"
    elif score <= -3:
        verdict = "SHORT"
    else:
        verdict = "WAIT"

    return {
        "symbol": symbol, "timeframe": timeframe,
        "price": price, "timestamp": str(last["ts"]),
        "candles": len(df),
        "ema9": float(last["ema9"]), "ema21": float(last["ema21"]),
        "ema50": float(last["ema50"]),
        "rsi14": round(rsi, 2),
        "macd": round(float(last["macd"]), 6),
        "macd_signal": round(float(last["macd_signal"]), 6),
        "macd_hist": round(float(last["macd_hist"]), 6),
        "bb_mid": float(last["bb_mid"]), "bb_upper": float(last["bb_upper"]),
        "bb_lower": float(last["bb_lower"]),
        "atr14": float(last["atr14"]),
        "atr_pct": round(float(last["atr14"]) / price * 100, 3),
        "volume": float(last["volume"]), "vol_sma20": float(last["vol_sma20"]),
        "resistance": res, "support": sup,
        "score": int(score), "verdict": verdict, "reasons": reasons,
    }
