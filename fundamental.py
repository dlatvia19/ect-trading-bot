"""Fundamental filter — semua publik, tanpa API key.
Sumber:
- Binance Futures public: funding rate + open interest
  (fapi.binance.com; kalau 451 di VM ini, fallback ke vision
  tidak ada endpoint futures, jadi return neutral + catat).
- Fear & Greed: https://api.alternative.me/fng/
- Berita: CoinGecko / CryptoCompare public (tanpa key).

Return: bias -2..+2 dan BLOCK flag.
BLOCK jika funding ekstrem (>0.1% / <-0.1%) atau
Fear & Greed ekstrem berlawanan arah sinyal.
Semua kegagalan network -> netral, JANGAN crash.
"""
from __future__ import annotations

import requests

FUNDING_EXTREME = 0.001  # 0.1%


def _get(url, params=None, timeout=10):
    r = requests.get(url, params=params, timeout=timeout)
    r.raise_for_status()
    return r.json()


def funding_rate(symbol: str):
    try:
        data = _get("https://fapi.binance.com/fapi/v1/premiumIndex",
                    params={"symbol": symbol.replace("/", "")})
        return float(data.get("lastFundingRate", 0) or 0), None
    except Exception as e:
        return None, f"funding tidak terbaca ({type(e).__name__})"


def open_interest(symbol: str):
    try:
        data = _get("https://fapi.binance.com/fapi/v1/openInterest",
                    params={"symbol": symbol.replace("/", "")})
        return float(data.get("openInterest", 0) or 0), None
    except Exception as e:
        return None, f"OI tidak terbaca ({type(e).__name__})"


def fear_greed():
    try:
        data = _get("https://api.alternative.me/fng/?limit=1")
        v = data["data"][0]
        return int(v["value"]), v["value_classification"], None
    except Exception as e:
        return None, None, f"fear/greed tidak terbaca ({type(e).__name__})"


def top_news(limit: int = 5):
    """Headline crypto terbaru (CoinGecko status updates / CryptoCompare)."""
    headlines = []
    try:
        data = _get("https://min-api.cryptocompare.com/data/v2/news/?lang=EN")
        for item in (data.get("Data") or [])[:limit]:
            headlines.append(item.get("title", ""))
        if headlines:
            return headlines, None
    except Exception:
        pass
    try:
        data = _get("https://api.coingecko.com/api/v3/status_updates",
                    params={"per_page": limit})
        for item in (data.get("status_updates") or [])[:limit]:
            headlines.append(item.get("description", "")[:120])
        if headlines:
            return headlines, None
    except Exception as e:
        return [], f"berita tidak terbaca ({type(e).__name__})"
    return [], "berita tidak terbaca"


def check(symbol: str, ta_verdict: str = "WAIT") -> dict:
    """Bias -2..+2, BLOCK flag, dan semua detail mentah."""
    bias, blocks, notes = 0, [], []

    funding, err = funding_rate(symbol)
    if funding is None:
        notes.append(err or "funding tidak terbaca")
    else:
        if funding > FUNDING_EXTREME:
            bias -= 1
            blocks.append(f"Funding {funding*100:.3f}% > 0.1%: long sudah terlalu ramai")
        elif funding < -FUNDING_EXTREME:
            bias += 1
            blocks.append(f"Funding {funding*100:.3f}% < -0.1%: short sudah terlalu ramai")

    oi, err_oi = open_interest(symbol)
    if err_oi:
        notes.append(err_oi)

    fg_value, fg_label, err_fg = fear_greed()
    if fg_value is None:
        notes.append(err_fg or "fear/greed tidak terbaca")
    else:
        if fg_value >= 75:
            bias -= 1
            if ta_verdict == "LONG":
                blocks.append(f"Fear & Greed {fg_value} ({fg_label}): pasar rakus, jangan kejar LONG")
        elif fg_value <= 25:
            bias += 1
            if ta_verdict == "SHORT":
                blocks.append(f"Fear & Greed {fg_value} ({fg_label}): pasar panik, jangan kejar SHORT")

    headlines, err_news = top_news(5)
    if err_news:
        notes.append(err_news)

    bias = max(-2, min(2, bias))
    return {
        "symbol": symbol,
        "bias": bias,
        "block": bool(blocks),
        "block_reasons": blocks,
        "funding_rate": funding,
        "open_interest": oi,
        "fear_greed_value": fg_value,
        "fear_greed_label": fg_label,
        "headlines": headlines,
        "notes": notes,
    }
