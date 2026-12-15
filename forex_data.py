"""Data forex — sumber quote spot yang SAMA dengan website E.C.T.

Audit 2026-12-16: bot sebelumnya memakai Yahoo (emas = futures GC=F,
selisih ~$27 dari spot XAU/USD website) sehingga harga sinyal beda
dengan Chart/Analisis. Sekarang bot memakai feed quote yang sama
dengan proxy /api/feed website: candle OHLC + quote bid/ask spot.
Nama sumber tidak ditampilkan ke member.

Catatan:
- Bar upstream urut menurun (terbaru dulu) dan bar pertama masih
  berjalan (isOpen) — pemanggil tetap menyaring candle tutup
  (closed_candles / drop_forming_bar) agar tidak repaint.
- volume = tickVolume (jumlah tick), bukan volume asli.
- Pasar tutup akhir pekan: quote marketState=closed / candle basi,
  gerbang freshness di engine yang memutuskan WAIT.
"""
from __future__ import annotations

import pandas as pd
import requests

BASE = "https://biquote.io/api"
HEADERS = {"User-Agent": "Mozilla/5.0"}

# pair kanonis -> simbol quote spot (sama dengan lib/feedProxy website)
QUOTE_SYMBOL = {
    "EUR/USD": "EURUSD",
    "GBP/USD": "GBPUSD",
    "USD/JPY": "USDJPY",
    "XAU/USD": "XAUUSD",
}
FOREX_PAIRS = list(QUOTE_SYMBOL.keys())
DXY_SYMBOL = "DXY"

_INTERVAL = {
    "1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m",
    "1h": "1h", "4h": "4h", "1d": "1d",
}


def _fetch_ohlc(symbol: str, interval: str, limit: int = 500) -> pd.DataFrame:
    r = requests.get(
        f"{BASE}/{symbol}/ohlc",
        params={"interval": interval, "limit": limit},
        headers=HEADERS, timeout=15,
    )
    r.raise_for_status()
    bars = r.json().get("bars") or []
    if not bars:
        raise RuntimeError(f"Feed tidak mengembalikan candle untuk {symbol}")
    df = pd.DataFrame({
        "ts": pd.to_datetime([b["openTime"] for b in bars], utc=True),
        "open": [b["open"] for b in bars],
        "high": [b["high"] for b in bars],
        "low": [b["low"] for b in bars],
        "close": [b["close"] for b in bars],
        "volume": [b.get("tickVolume", b.get("volume", 0)) for b in bars],
    })
    df = df.dropna(subset=["open", "high", "low", "close"])
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)
    df = df.astype({"open": float, "high": float, "low": float,
                    "close": float, "volume": float})
    return df.sort_values("ts").reset_index(drop=True)


def fetch_forex_ohlcv(symbol: str, timeframe: str = "15m", limit: int = 100,
                      min_bars: int = 60) -> pd.DataFrame:
    """Candle forex spot. Return None kalau gagal / bar kurang dari min_bars."""
    symbol = symbol.upper()
    ticker = QUOTE_SYMBOL.get(symbol)
    if not ticker:
        raise ValueError(f"Pair forex tidak dikenal: {symbol}")
    interval = _INTERVAL.get(timeframe)
    if interval is None:
        raise ValueError(f"Timeframe tidak dikenal: {timeframe}")
    try:
        df = _fetch_ohlc(ticker, interval, limit=max(limit, 500))
    except Exception:
        return None
    if df is None or len(df) < min_bars:
        return None
    return df.tail(limit).reset_index(drop=True)


def fetch_quote(symbol: str) -> dict | None:
    """Quote bid/ask/mid spot terakhir, atau None kalau gagal."""
    ticker = QUOTE_SYMBOL.get(symbol.upper(), symbol.upper())
    try:
        r = requests.get(f"{BASE}/{ticker}", headers=HEADERS, timeout=15)
        r.raise_for_status()
        j = r.json()
    except Exception:
        return None
    bid, ask = float(j.get("bid") or 0), float(j.get("ask") or 0)
    if bid <= 0 or ask < bid:
        return None
    return {
        "bid": bid, "ask": ask,
        "mid": float(j.get("mid") or (bid + ask) / 2),
        "spread": ask - bid,
        "timestamp": j.get("lastQuoteAt") or j.get("timestamp"),
        "stale": bool(j.get("stale")),
        "market_state": j.get("marketState"),
    }


def get_price(symbol: str) -> float | None:
    """Harga mid spot terakhir 1 pair forex, atau None kalau gagal."""
    q = fetch_quote(symbol)
    return q["mid"] if q else None


def get_dxy() -> dict | None:
    """DXY (indeks dolar) terakhir + perubahan vs ~20 candle lalu.
    Dipakai sebagai konteks arah dolar saja; None kalau gagal."""
    try:
        df = _fetch_ohlc(DXY_SYMBOL, "15m", limit=100)
    except Exception:
        return None
    if df is None or len(df) < 25:
        return None
    last = float(df.iloc[-1]["close"])
    prev = float(df.iloc[-21]["close"])
    return {"value": last, "chg_pct": round((last - prev) / prev * 100, 2),
            "timestamp": str(df.iloc[-1]["ts"])}
