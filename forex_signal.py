"""Analisa forex — sinyal PAPER ONLY, eksekusi manual oleh user.

Logika confluence SAMA dengan crypto (ta.py / signal.py):
  EMA 9/21/50, RSI 14, MACD 12/26/9, Bollinger 20/2, ATR 14.
  LONG kalau EMA stack naik + RSI 45-70 + MACD hist > 0 + harga di atas
  BB tengah + skor >= 3. SHORT kebalikannya. Selain itu WAIT.
Satu pengecualian yang didokumentasikan: komponen VOLUME tidak dipakai
(skor -4..+4, bukan -5..+5) karena tick volume FX bukan volume asli /
tidak bermakna — memakai volume palsu akan merusak skor.

TP/SL (untung tipis, jangan tamak — RR ~1:1.4):
  - Majors (EUR/USD, GBP/USD, USD/JPY): TP 10 pips, SL 7 pips.
    1 pip = 0.0001 untuk EUR/USD & GBP/USD, 0.01 untuk USD/JPY.
  - XAU/USD: TP $3.00, SL $2.00.
  - SL dilebarkan ke 1x ATR kalau ATR lebih besar (hindari noise),
    TP dijaga >= 1.5x SL supaya RR tidak rusak.
Fundamental crypto (Fear & Greed / funding) TIDAK berlaku di forex —
bias fundamental = 0 (netral). DXY hanya ditampilkan sebagai konteks.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from forex_data import fetch_forex_ohlcv, get_dxy
from ta import _atr, _ema, _macd, _rsi, _swing_levels

# pip = 1 unit terkecil yang dipakai untuk TP/SL per pair
PIP = {
    "EUR/USD": 0.0001,
    "GBP/USD": 0.0001,
    "USD/JPY": 0.01,
    "XAU/USD": 0.01,   # emas: hitungan dalam dolar, bukan pip
}
TP_PIPS = 10.0
SL_PIPS = 7.0
XAU_TP_USD = 3.00
XAU_SL_USD = 2.00


@dataclass
class ForexPlan:
    symbol: str
    timeframe: str
    verdict: str          # LONG | SHORT | WAIT
    entry: float
    tp: float
    sl: float
    tp_dist: float        # jarak TP dalam pip (atau $ untuk XAU)
    sl_dist: float
    rr: float
    reasons: list


def _tp_sl_distances(symbol: str, atr: float) -> tuple[float, float]:
    """Jarak TP/SL dalam pip ($ untuk XAU), dengan lantai 1x ATR."""
    if symbol == "XAU/USD":
        sl_dist = max(XAU_SL_USD, atr)
        tp_dist = max(XAU_TP_USD, sl_dist * 1.5)
        return tp_dist, sl_dist
    pip = PIP[symbol]
    sl_dist = max(SL_PIPS, atr / pip)
    tp_dist = max(TP_PIPS, sl_dist * 1.5)
    return tp_dist, sl_dist


def analyse_forex(symbol: str, timeframe: str = "15m") -> dict:
    """Analisa TA 1 pair forex. Return dict mirip ta.analyse() (dipakai
    formatter di bawah). Raise kalau data gagal diambil."""
    symbol = symbol.upper()
    df = fetch_forex_ohlcv(symbol, timeframe)
    if df is None:
        raise RuntimeError(f"Gagal ambil data {symbol} {timeframe} dari feed spot")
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

    last = df.iloc[-1]
    price = float(last["close"])
    res, sup = _swing_levels(df, 20)
    rsi = float(last["rsi14"])
    atr = float(last["atr14"])

    reasons, score = [], 0
    # 1. EMA stack
    if last["ema9"] > last["ema21"] > last["ema50"]:
        score += 1; reasons.append("EMA 9>21>50: uptrend")
    elif last["ema9"] < last["ema21"] < last["ema50"]:
        score -= 1; reasons.append("EMA 9<21<50: downtrend")
    else:
        reasons.append("EMA campur: no trend jelas")
    # 2. RSI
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
    # (Volume sengaja tidak dipakai — tick volume FX bukan volume asli.)

    verdict = "LONG" if score >= 3 else ("SHORT" if score <= -3 else "WAIT")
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
        "atr14": atr,
        "resistance": res, "support": sup,
        "score": int(score), "verdict": verdict, "reasons": reasons,
    }


def build_forex_plan(ta: dict) -> ForexPlan:
    """TP/SL dari hasil analisa. Hanya LONG/SHORT yang dapat entry."""
    symbol, price = ta["symbol"], ta["price"]
    tp_dist, sl_dist = _tp_sl_distances(symbol, ta["atr14"])
    unit = PIP[symbol]
    long_ok = (ta["ema9"] > ta["ema21"] > ta["ema50"]
               and 45 <= ta["rsi14"] <= 70
               and ta["macd_hist"] > 0
               and price > ta["bb_mid"]
               and ta["score"] >= 3)
    short_ok = (ta["ema9"] < ta["ema21"] < ta["ema50"]
                and 30 <= ta["rsi14"] <= 55
                and ta["macd_hist"] < 0
                and price < ta["bb_mid"]
                and ta["score"] <= -3)
    if long_ok:
        verdict, entry = "LONG", price
        tp, sl = price + tp_dist * unit, price - sl_dist * unit
    elif short_ok:
        verdict, entry = "SHORT", price
        tp, sl = price - tp_dist * unit, price + sl_dist * unit
    else:
        verdict, entry = "WAIT", price
        tp = sl = price
    rr = (abs(tp - entry) / abs(entry - sl)) if verdict != "WAIT" and entry != sl else 0.0
    return ForexPlan(
        symbol=symbol, timeframe=ta["timeframe"], verdict=verdict,
        entry=round(entry, 5), tp=round(tp, 5), sl=round(sl, 5),
        tp_dist=round(tp_dist, 2), sl_dist=round(sl_dist, 2),
        rr=round(rr, 2), reasons=ta["reasons"],
    )


def format_forex_analysis(ta: dict, plan: ForexPlan, dxy: dict | None = None) -> str:
    """Teks analisa forex untuk Telegram (format mirip bot crypto)."""
    emoji = {"LONG": "🟢 LONG", "SHORT": "🔴 SHORT", "WAIT": "⏸️ WAIT"}.get(plan.verdict, plan.verdict)
    dec = 2 if ta["symbol"] in ("USD/JPY", "XAU/USD") else 4
    unit_label = "$" if ta["symbol"] == "XAU/USD" else "pips"
    lines = [
        f"💱 *{ta['symbol']}* ({ta['timeframe']}) — {ta['price']:,.{dec}f}",
        f"Trend: EMA9 {ta['ema9']:,.{dec}f} / EMA21 {ta['ema21']:,.{dec}f} / EMA50 {ta['ema50']:,.{dec}f}",
        f"RSI 14: {ta['rsi14']} | MACD hist: {ta['macd_hist']} | ATR: {ta['atr14']:.{dec}f}",
        f"Support: {ta['support']:,.{dec}f} | Resistance: {ta['resistance']:,.{dec}f}",
        f"Score TA: {ta['score']}/4 (tanpa volume — tick volume FX bukan volume asli)",
    ]
    if dxy:
        lines.append(f"DXY: {dxy['value']:.2f} ({dxy['chg_pct']:+.2f}% vs ~5 jam lalu)")
    lines += ["", f"Verdict: *{emoji}*"]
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


def analyse_symbol_forex(symbol: str, timeframe: str = "15m") -> tuple[str, dict, ForexPlan]:
    """Satu pintu analisa forex: (teks, ta, plan). DXY diambil best-effort."""
    ta = analyse_forex(symbol, timeframe)
    plan = build_forex_plan(ta)
    try:
        dxy = get_dxy()
    except Exception:
        dxy = None
    return format_forex_analysis(ta, plan, dxy), ta, plan
