"""Signal logic — scalping tipis-tipis, LONG/SHORT/WAIT.

Aturan (harus terpenuhi semua untuk entry):
- LONG:  EMA9>EMA21>EMA50, RSI 45-70, MACD hist > 0,
         harga di atas BB tengah. SHORT = kebalikannya.
- Selain itu = WAIT. Tidak ada sinyal paksa.
- TP tipis 0.5-1.0% (default 0.7%), SL 0.5% atau 1x ATR
  (ambil yang lebih lebar supaya tidak kesenggol noise),
  target RR ~1:1.5.
- Position size: risiko 1% modal per trade.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TradePlan:
    symbol: str
    timeframe: str
    verdict: str          # LONG | SHORT | WAIT
    entry: float
    tp: float
    sl: float
    tp_pct: float
    sl_pct: float
    rr: float
    qty: float            # jumlah koin untuk risiko yang diminta
    risk_usd: float
    capital_usd: float
    reasons: list


def build_plan(ta: dict, capital_usd: float = 1000.0, risk_per_trade: float = 0.01,
               tp_pct: float = 0.007, sl_pct: float = 0.005) -> TradePlan:
    price = ta["price"]
    atr = ta["atr14"]
    score = ta["score"]

    # SL: yang lebih lebar antara sl_pct dan 1x ATR (hindari stop-hunt noise).
    sl_dist_pct = max(sl_pct, atr / price)
    tp_dist_pct = max(tp_pct, sl_dist_pct * 1.5)  # jaga RR >= 1:1.5
    # TP scalping dibatasi 0.5-1.0% + penyesuaian ATR; jangan terlalu jauh.
    tp_dist_pct = min(tp_dist_pct, 0.012)

    long_ok = (
        ta["ema9"] > ta["ema21"] > ta["ema50"]
        and 45 <= ta["rsi14"] <= 70
        and ta["macd_hist"] > 0
        and price > ta["bb_mid"]
        and score >= 3
    )
    short_ok = (
        ta["ema9"] < ta["ema21"] < ta["ema50"]
        and 30 <= ta["rsi14"] <= 55
        and ta["macd_hist"] < 0
        and price < ta["bb_mid"]
        and score <= -3
    )

    if long_ok:
        verdict = "LONG"
        entry, tp = price, price * (1 + tp_dist_pct)
        sl = price * (1 - sl_dist_pct)
    elif short_ok:
        verdict = "SHORT"
        entry, tp = price, price * (1 - tp_dist_pct)
        sl = price * (1 + sl_dist_pct)
    else:
        verdict = "WAIT"
        entry, tp, sl = price, price, price

    risk_usd = capital_usd * risk_per_trade
    sl_distance_usd = abs(entry - sl)
    qty = (risk_usd / sl_distance_usd) if sl_distance_usd > 0 and verdict != "WAIT" else 0.0
    rr = (abs(tp - entry) / sl_distance_usd) if sl_distance_usd > 0 and verdict != "WAIT" else 0.0

    return TradePlan(
        symbol=ta["symbol"], timeframe=ta["timeframe"], verdict=verdict,
        entry=round(entry, 6), tp=round(tp, 6), sl=round(sl, 6),
        tp_pct=round(tp_dist_pct * 100, 3), sl_pct=round(sl_dist_pct * 100, 3),
        rr=round(rr, 2), qty=round(qty, 6), risk_usd=round(risk_usd, 2),
        capital_usd=capital_usd, reasons=ta["reasons"],
    )


def plan_to_dict(p: TradePlan) -> dict:
    return {
        "symbol": p.symbol, "timeframe": p.timeframe, "verdict": p.verdict,
        "entry": p.entry, "tp": p.tp, "sl": p.sl,
        "tp_pct": p.tp_pct, "sl_pct": p.sl_pct, "rr": p.rr,
        "qty": p.qty, "risk_usd": p.risk_usd, "capital_usd": p.capital_usd,
        "reasons": p.reasons,
    }
