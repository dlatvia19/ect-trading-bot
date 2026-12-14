"""Data forex — Yahoo Finance chart API v8 (publik, tanpa API key).

Sumber dipilih 2026-11-23 setelah dites dari VM ini:
- Yahoo Finance v8: HTTP 200 untuk EURUSD=X, GBPUSD=X, USDJPY=X,
  GC=F (emas, XAUUSD=X tidak ada — 404), DX-Y.NYB (DXY).
- Alternatif yang TIDAK dipakai: Dukascopy/TwelveData/Alpha Vantage
  butuh key/akun (tidak diminta ke user, tidak dibuat).

Catatan:
- Forex tutup akhir pekan: candle terakhir bisa null semua — baris
  null dibuang, harga terakhir = close non-null terakhir.
- Volume Yahoo untuk FX sering 0/tidak bermakna — forex_signal.py
  tidak memakai komponen volume dalam skor (lihat di sana).
- XAU/USD memakai GC=F (gold futures COMEX) sebagai proxy emas.
  Selisih vs spot XAU/USD biasanya kecil untuk sinyal 15m.
"""
from __future__ import annotations

import pandas as pd
import requests

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart"
HEADERS = {"User-Agent": "Mozilla/5.0"}

# pair kanonis -> ticker Yahoo
YAHOO_SYMBOL = {
    "EUR/USD": "EURUSD=X",
    "GBP/USD": "GBPUSD=X",
    "USD/JPY": "USDJPY=X",
    "XAU/USD": "GC=F",
}
FOREX_PAIRS = list(YAHOO_SYMBOL.keys())
DXY_SYMBOL = "DX-Y.NYB"


def _fetch_yahoo(ticker: str, range_: str = "5d", interval: str = "15m") -> pd.DataFrame:
    r = requests.get(
        f"{YAHOO}/{ticker}",
        params={"range": range_, "interval": interval},
        headers=HEADERS, timeout=15,
    )
    r.raise_for_status()
    result = r.json()["chart"]["result"]
    if not result:
        raise RuntimeError(f"Yahoo tidak mengembalikan data untuk {ticker}")
    res = result[0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame({
        "ts": pd.to_datetime(ts, unit="s", utc=True),
        "open": q.get("open"), "high": q.get("high"),
        "low": q.get("low"), "close": q.get("close"),
        "volume": q.get("volume"),
    })
    # Buang candle kosong (akhir pekan / candle berjalan yang belum terisi).
    df = df.dropna(subset=["open", "high", "low", "close"])
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)
    return df.astype({"open": float, "high": float, "low": float,
                      "close": float, "volume": float})


_TF_RANGE = {
    "1m": ("1m", "1d"), "5m": ("5m", "5d"), "15m": ("15m", "5d"),
    "30m": ("30m", "1mo"), "1h": ("60m", "1mo"), "4h": ("60m", "3mo"),
    "1d": ("1d", "1y"), "1wk": ("1wk", "5y"),
}


def fetch_forex_ohlcv(symbol: str, timeframe: str = "15m", limit: int = 100,
                      min_bars: int = 60) -> pd.DataFrame:
    """Candle forex Yahoo. 4h di-resample dari 60m (Yahoo tidak punya
    interval 4h). Return None kalau gagal / bar kurang dari min_bars."""
    symbol = symbol.upper()
    ticker = YAHOO_SYMBOL.get(symbol)
    if not ticker:
        raise ValueError(f"Pair forex tidak dikenal: {symbol}")
    interval, range_ = _TF_RANGE.get(timeframe, ("15m", "5d"))
    try:
        df = _fetch_yahoo(ticker, range_=range_, interval=interval)
    except Exception:
        return None
    if timeframe == "4h" and df is not None and not df.empty:
        df = df.set_index("ts").resample("4h").agg(
            {"open": "first", "high": "max", "low": "min",
             "close": "last", "volume": "sum"}).dropna().reset_index()
    if df is None or len(df) < min_bars:
        return None
    return df.tail(limit).reset_index(drop=True)


def get_price(symbol: str) -> float | None:
    """Harga terakhir 1 pair forex, atau None kalau gagal."""
    try:
        df = fetch_forex_ohlcv(symbol, limit=5)
    except Exception:
        return None
    if df is None or df.empty:
        return None
    return float(df.iloc[-1]["close"])


def get_dxy() -> dict | None:
    """DXY (indeks dolar) terakhir + perubahan vs ~20 candle lalu.
    Dipakai sebagai konteks arah dolar saja; None kalau gagal."""
    try:
        df = _fetch_yahoo(DXY_SYMBOL, range_="5d", interval="15m")
    except Exception:
        return None
    if df is None or len(df) < 25:
        return None
    last = float(df.iloc[-1]["close"])
    prev = float(df.iloc[-21]["close"])
    return {"value": last, "chg_pct": round((last - prev) / prev * 100, 2),
            "timestamp": str(df.iloc[-1]["ts"])}
