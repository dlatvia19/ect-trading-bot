"""Penilaian VIP SCALPING forex + crypto di atas mesin existing.

Alur prompt: bias H4/H1 + premium/discount -> kill zone -> SNR/liquidity
-> CRT sweep+close-back -> OTE+OB/FVG -> orderflow -> skor 0-100 ->
filter keamanan -> format VIP + JSON ketat + jurnal (termasuk NO_TRADE).

Kejujuran data:
- Forex spot (feed yang sama dengan website): tick volume ada, spread
  bid/ask asli tersedia via fetch_quote.
- Crypto Binance Vision: CVD dari taker-buy volume klines asli.
  Funding/OI dari fapi bila terbaca; gagal = NEED DATA parsial.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

import pandas as pd

import scalping as sc
from forex_data import fetch_forex_ohlcv
from forex_ta_engine import closed_candles as fx_closed
from ta import _atr, _ema, closed_candles as cx_closed, fetch_ohlcv

BALANCE_DEFAULT = 1000.0  # contoh hitung lot; member sesuaikan modalnya


def _bias(df) -> int:
    """EMA 9/21/50 stack candle tutup -> +1/-1/0."""
    if df is None or len(df) < 55:
        return 0
    c = df["close"]
    e9, e21, e50 = (float(_ema(c, n).iloc[-1]) for n in (9, 21, 50))
    if e9 > e21 > e50:
        return 1
    if e9 < e21 < e50:
        return -1
    return 0


def _assess(symbol: str, direction: int, df_m5, df_m15, df_h1, df_h4,
            orderflow_frac, orderflow_note: str, spread_frac,
            spread_note: str, news_clear: bool | None,
            is_crypto: bool, now: datetime) -> dict:
    """Inti penilaian bersama forex/crypto. df_* candle tutup."""
    price = float(df_m5.iloc[-1]["close"])
    atr_series = _atr(df_m5, 14)
    atr = float(atr_series.iloc[-1])
    atr_avg = float(atr_series.tail(50).mean()) if len(atr_series) >= 20 else None
    regime = sc.atr_regime(atr, atr_avg)
    kz = sc.kill_zone(now)

    h4_bias, h1_bias = _bias(df_h4), _bias(df_h1)
    bias_aligned = h4_bias == direction and h1_bias == direction
    bias_frac = 1.0 if bias_aligned else (0.5 if direction in (h4_bias, h1_bias) else 0.0)

    # Premium/discount dari swing H4 (atau H1 bila H4 kurang).
    htf = df_h4 if df_h4 is not None and len(df_h4) >= 20 else df_h1
    pd_zone = sc.premium_discount(price, float(htf["high"].tail(50).max()),
                                  float(htf["low"].tail(50).min()))
    pd_ok = (direction > 0 and pd_zone["zone"] == "discount") or \
            (direction < 0 and pd_zone["zone"] == "premium")

    crt = sc.detect_crt(df_m15, direction)
    ote = sc.ote_zone(df_m5, direction)
    fvg = sc.detect_fvg(df_m5, direction)
    ob = sc.detect_order_block(df_m5, direction)
    ote_frac = 1.0 if (ote["in_zone"] and (fvg["valid"] or ob["valid"])) else \
        (0.5 if ote["in_zone"] or fvg["valid"] or ob["valid"] else 0.0)

    # SNR: PDH/PDL aproksimasi dari H1 24 bar + swing M15 + round number.
    levels = [float(df_h1["high"].tail(24).max()), float(df_h1["low"].tail(24).min()),
              float(df_m15["high"].tail(20).max()), float(df_m15["low"].tail(20).min())]
    if crt.get("midpoint"):
        levels.append(crt["midpoint"])
    snr = sc.snr_zones(price, levels, atr)

    # Level trade: SL struktural di balik sweep/swing + buffer ATR.
    swing = float(df_m5["low"].tail(10).min()) if direction > 0 \
        else float(df_m5["high"].tail(10).max())
    sl = swing - direction * 0.25 * atr
    risk = abs(price - sl)
    tps = [price + direction * risk * m for m in (1.0, 1.5, 2.0)]
    rr_ok = risk > 0 and risk <= 1.5 * atr  # SL >1,5 ATR = terlalu lebar

    parts = {
        "bias": bias_frac if pd_ok else bias_frac * 0.5,
        "sweep_crt": 1.0 if crt["valid"] else 0.0,
        "ote_ob_fvg": ote_frac,
        "snr": 1.0 if snr["strong"] else (0.5 if (snr["distance_atr"] or 99) <= 1 else 0.0),
        "orderflow": orderflow_frac,
        "kill_zone": 1.0 if (kz["active"] or is_crypto) else 0.0,
        "spread_vol": spread_frac,
        "rr": 1.0 if rr_ok else 0.0,
        "news_clear": None if news_clear is None else (1.0 if news_clear else 0.0),
    }
    scored = sc.score_confluence(parts)
    score = scored["score"]

    # --- filter keamanan (blokir walau skor tinggi) ---
    blocks = []
    if not bias_aligned:
        blocks.append("Bias H4/H1 belum searah penuh (counter-trend tanpa CHoCH+displacement)")
    if not pd_ok:
        blocks.append(f"Harga di zona {pd_zone['zone']} ({pd_zone['pct']}%) — BUY hanya discount, SELL hanya premium")
    if regime["regime"] == "compression" and not crt["valid"]:
        blocks.append("Compression tanpa sweep = tidak ada trade")
    if regime["regime"] == "expansion_extreme":
        blocks.append(f"ATR {regime['ratio']}x normal — volatilitas ekstrem")
    if not rr_ok:
        blocks.append("SL struktural >1,5 ATR M5 — setup terlalu lebar untuk scalp")
    if news_clear is False:
        blocks.append("News high-impact dekat — signal diblokir")
    if not is_crypto and not kz["active"]:
        blocks.append("Di luar kill zone London/NY — default NO TRADE")
    if kz["first_15m"] and not is_crypto:
        blocks.append("15 menit pertama open sesi — tunggu sweep selesai")
    if is_crypto and sc.funding_settlement_near(now):
        blocks.append("Dekat funding settlement — hindari ±5 menit")

    ks = sc.kill_switch_active()
    if ks["active"]:
        blocks.append(ks["reason"])
    stale = sc.candle_stale(df_m5, now)
    if stale["stale"]:
        blocks.append(f"Data basi/tidak valid ({stale.get('reason') or 'stale'}): "
                      f"candle M5 terakhir umur {stale['age_minutes']} menit — NO TRADE")
    records = sc.journal_read()
    cb = sc.circuit_breaker(records, now)
    if cb["blocked"]:
        blocks.append(cb["reason"])
    counts = sc.signal_counts(records, now)
    if counts["today"] >= sc.MODES["scalping"]["max_per_day"]:
        blocks.append("Maksimal signal hari ini tercapai")
    if counts["active"] >= 2:
        blocks.append("Sudah 2 signal aktif bersamaan")
    direction_str = "BUY" if direction > 0 else "SELL"
    if sc.correlation_conflict(symbol, direction_str, records, now):
        blocks.append("Korelasi berlebih: signal aktif searah di grup yang sama")

    classification = sc.classify(score, "scalping")
    if blocks and classification == "SIGNAL":
        classification = "WATCHLIST" if score >= 75 else "NO_TRADE"

    confluence = []
    if bias_aligned:
        confluence.append("Bias H4/H1 searah")
    if pd_ok:
        confluence.append(f"Zona {pd_zone['zone']}")
    if crt["valid"]:
        confluence.append(crt["reason"])
    if ote["in_zone"]:
        confluence.append("Harga di OTE 0.62-0.79")
    if fvg["valid"]:
        confluence.append(fvg["reason"])
    if ob["valid"]:
        confluence.append(ob["reason"])
    if snr["strong"]:
        confluence.append("Di zona SNR kunci")

    result = {
        "symbol": symbol, "mode": "scalping", "direction": direction_str,
        "score": score, "classification": classification,
        "score_detail": scored["detail"], "need_data": scored["need_data"],
        "price": price, "atr_m5": atr, "regime": regime,
        "kill_zone": kz, "premium_discount": pd_zone,
        "crt": crt, "ote": ote, "fvg": fvg, "order_block": ob, "snr": snr,
        "entry_zone": [round(price - 0.1 * atr, 8), round(price + 0.1 * atr, 8)],
        "stop_loss": round(sl, 8),
        "take_profits": [round(t, 8) for t in tps],
        "rr": 2.0 if risk > 0 else 0.0,
        "blocks": blocks, "confluence": confluence,
        "orderflow_note": orderflow_note, "spread_note": spread_note,
        "bias_note": f"H4 {'naik' if h4_bias > 0 else 'turun' if h4_bias < 0 else 'netral'} / "
                     f"H1 {'naik' if h1_bias > 0 else 'turun' if h1_bias < 0 else 'netral'}",
    }
    if classification == "SIGNAL":
        lot = sc.lot_size(symbol, BALANCE_DEFAULT, sc.MODES["scalping"]["risk_pct"], price, sl)
        sig = sc.build_signal_json(
            "scalping", symbol, direction_str, score,
            result["entry_zone"], result["stop_loss"], result["take_profits"],
            result["rr"], sc.MODES["scalping"]["risk_pct"], lot, confluence,
            orderflow_note,
            "MSS/CHoCH + displacement M1/M5 pasca sweep, close searah",
            "Candle M5 tutup menembus SL struktural / struktur berbalik",
            result["bias_note"], regime["regime"],
            kz["name"] if not is_crypto else "Crypto 24 jam",
            spread_note, scored["need_data"], now)
        check = sc.validate_signal_json(sig)
        result["signal_json"] = sig
        result["validation"] = check
        if not check["ok"]:
            result["classification"] = "NO_TRADE"
            result["blocks"] = blocks + [f"Validasi gagal: {e}" for e in check["errors"]]
    result["pipeline_stage"] = sc.pipeline_stage(classification, blocks)
    result["sig_id"] = hashlib.sha1(
        f"{symbol}|{direction_str}|{now.date()}|{score}".encode()).hexdigest()[:10]
    return result


def assess_forex_scalping(symbol: str, direction: int,
                          news_clear: bool | None = None,
                          now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    df_m5 = fx_closed(fetch_forex_ohlcv(symbol, "5m", limit=200), "5m", now)
    df_m15 = fx_closed(fetch_forex_ohlcv(symbol, "15m", limit=200), "15m", now)
    df_h1 = fx_closed(fetch_forex_ohlcv(symbol, "1h", limit=200), "1h", now)
    df_h4 = fx_closed(fetch_forex_ohlcv(symbol, "4h", limit=200, min_bars=30), "4h", now)
    if df_m5 is None or len(df_m5) < 60 or df_m15 is None or df_h1 is None:
        return {"symbol": symbol, "classification": "NEED_DATA",
                "score": 0, "blocks": ["NEED DATA: candle M5/M15/H1 tidak cukup"],
                "need_data": ["ohlcv"]}
    # Orderflow forex: tick volume spot (bobot rendah, bukan volume asli).
    # Spread bid/ask asli dari quote feed yang sama dengan website.
    vol = df_m5["volume"].tail(20)
    if float(vol.sum()) > 0:
        spike = float(vol.iloc[-1]) > float(vol.mean()) * 1.5
        of_frac, of_note = (0.5 if spike else 0.25), \
            "Tick volume " + ("spike saat candle tutup terakhir" if spike else "normal") + " (bobot rendah)"
    else:
        of_frac, of_note = None, "NEED DATA: tick volume forex tidak tersedia di feed"
    from forex_data import fetch_quote
    q = fetch_quote(symbol)
    atr_m5 = float(_atr(df_m5, 14).iloc[-1]) if len(df_m5) >= 15 else 0.0
    if q and atr_m5 > 0:
        spread_frac = 1.0 if q["spread"] <= 0.15 * atr_m5 else 0.0
        spread_note = f"Spread live {q['spread']:.5g} vs ATR M5 {atr_m5:.5g}"
    else:
        spread_frac, spread_note = None, "NEED DATA: spread live tidak terbaca"
    return _assess(symbol, direction, df_m5, df_m15, df_h1, df_h4,
                   of_frac, of_note, spread_frac, spread_note,
                   news_clear, False, now)


def _crypto_cvd(symbol: str, direction: int) -> tuple:
    """CVD dari taker-buy volume klines Binance Vision (data asli)."""
    try:
        import requests
        r = requests.get("https://data-api.binance.vision/api/v3/klines",
                         params={"symbol": symbol.replace("/", ""),
                                 "interval": "5m", "limit": 30}, timeout=15)
        r.raise_for_status()
        rows = r.json()[:-1]  # buang candle berjalan
        delta = [2 * float(x[9]) - float(x[5]) for x in rows]  # 2*takerBuy - total
        recent, prior = sum(delta[-6:]), sum(delta[-18:-6])
        aligned = (recent > 0) == (direction > 0)
        reversal = (prior < 0 < recent) if direction > 0 else (prior > 0 > recent)
        frac = 1.0 if (aligned and reversal) else (0.6 if aligned else 0.0)
        return frac, f"CVD 30m {'searah' if aligned else 'berlawanan'}" + \
               (" + delta berbalik pasca sweep" if reversal else "")
    except Exception:
        return None, "NEED DATA: CVD tidak terbaca"


def _crypto_funding_oi(symbol: str) -> str:
    try:
        from fundamental import funding_rate, open_interest
        fr, _ = funding_rate(symbol)
        oi, _ = open_interest(symbol)
        if fr is None and oi is None:
            return "funding/OI NEED DATA"
        return f"funding {fr} · OI {oi}"
    except Exception:
        return "funding/OI NEED DATA"


def assess_crypto_scalping(symbol: str, direction: int,
                           news_clear: bool | None = None,
                           now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    df_m5 = fetch_ohlcv(symbol, "5m", 200)
    df_m15 = fetch_ohlcv(symbol, "15m", 200)
    df_h1 = fetch_ohlcv(symbol, "1h", 200)
    df_h4 = fetch_ohlcv(symbol, "4h", 200)
    if len(df_m5) < 60:
        return {"symbol": symbol, "classification": "NEED_DATA", "score": 0,
                "blocks": ["NEED DATA: candle M5 tidak cukup"], "need_data": ["ohlcv"]}
    cvd_frac, cvd_note = _crypto_cvd(symbol, direction)
    of_note = cvd_note + " · " + _crypto_funding_oi(symbol)
    # Spread crypto spot tidak diambil (bukan orderbook live) -> parsial:
    # volatilitas sehat dinilai dari regime, spread tetap NEED DATA.
    return _assess(symbol, direction, df_m5, df_m15, df_h1, df_h4,
                   cvd_frac, of_note, None,
                   "NEED DATA: spread live tidak diambil — cek orderbook sebelum entry",
                   news_clear, True, now)


def assess_and_journal(symbol: str, direction: int, is_crypto: bool,
                       news_clear: bool | None = None,
                       now: datetime | None = None) -> dict:
    """Nilai + jurnal selalu (SIGNAL/WATCHLIST/NO_TRADE/NEED_DATA)."""
    fn = assess_crypto_scalping if is_crypto else assess_forex_scalping
    result = fn(symbol, direction, news_clear=news_clear, now=now)
    sc.journal_append({
        "symbol": symbol, "mode": "scalping",
        "direction": result.get("direction"),
        "score": result.get("score"),
        "classification": result.get("classification"),
        "blocks": result.get("blocks", []),
        "need_data": result.get("need_data", []),
        "sig_id": result.get("sig_id"),
        "pipeline_stage": result.get("pipeline_stage"),
        "signal_json": result.get("signal_json"),
        "entry_zone": result.get("entry_zone"),
        "stop_loss": result.get("stop_loss"),
        "take_profits": result.get("take_profits"),
        "price": result.get("price"),
    })
    return result
