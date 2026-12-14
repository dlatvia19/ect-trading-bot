"""Sniper panel — sinyal gaya "E.C.T SNIPER ENTRY V3" (HalfTrend PRO) untuk Telegram.

Replika panel di screenshot user, tapi dengan angka yang BENAR:
- Screenshot user punya bug: sinyal SELL tapi TP di ATAS entry dan SL di
  BAWAH entry (kebalik). Di sini arah selalu benar: BUY -> TP di atas
  entry, SL di bawah; SELL -> sebaliknya.
- Sinyal HANYA dari bar yang sudah tutup (closed bars) — tidak repaint.
  Bar yang sedang berjalan tidak pernah dipakai.
- Spread: Yahoo Finance tidak memberi spread, jadi tampil "—", bukan angka
  karangan.

Data: Yahoo Finance via forex_data._fetch_yahoo (sumber yang sama dengan
forex_ta_engine). XAU/USD memakai GC=F seperti engine forex.
Timeframe: M30, HalfTrend amplitude 2, ATR period 100.
Sinyal HANYA informasional (paper/manual) — bot TIDAK auto-trading.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from forex_data import YAHOO_SYMBOL, _fetch_yahoo

BASE = os.path.expanduser("~/workspace/trading-bot")
LOG_PATH = os.path.join(BASE, "sniper_signals.json")

AMPLITUDE = 2.0
ATR_PERIOD = 100
TIMEFRAME = "30m"
WARMUP = ATR_PERIOD + 1  # sinyal hanya dihitung setelah ATR matang
WIB = timezone(timedelta(hours=7))


# ------------------------------------------------------------------ data
def fetch_m30(symbol: str) -> pd.DataFrame | None:
    """Candle M30 dari Yahoo (1 bulan, fallback 5 hari). None kalau gagal."""
    symbol = symbol.upper()
    ticker = YAHOO_SYMBOL.get(symbol)
    if not ticker:
        raise ValueError(f"Pair forex tidak dikenal: {symbol}")
    for range_ in ("1mo", "5d"):
        try:
            df = _fetch_yahoo(ticker, range_=range_, interval="30m")
        except Exception:
            continue
        if df is not None and len(df) >= WARMUP + 20:
            return df.reset_index(drop=True)
    return None


def drop_forming_bar(df: pd.DataFrame, now: datetime | None = None) -> pd.DataFrame:
    """Buang bar terakhir kalau interval 30m-nya belum selesai.

    Bar M30 yang mulai pukul T tutup pukul T+30m. Kalau sekarang masih
    sebelum itu, bar tersebut masih berjalan -> buang, supaya sinyal
    tidak pernah berubah karena bar yang belum tutup (no repaint).
    """
    if df is None or df.empty:
        return df
    now_ts = pd.Timestamp(now or datetime.now(timezone.utc))
    if now_ts.tzinfo is None:
        now_ts = now_ts.tz_localize("UTC")
    out = df.copy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    # Yahoo kadang menambah pseudo-bar quote sesudah bar M30 yang masih
    # berjalan; membuang bar terakhir saja tidak cukup. Saring SEMUA bar
    # yang intervalnya belum selesai.
    out = out[out["ts"] + pd.Timedelta(minutes=30) <= now_ts]
    return out.reset_index(drop=True)


# -------------------------------------------------------------- HalfTrend
def halftrend(df: pd.DataFrame, amplitude: float = AMPLITUDE,
              atr_period: int = ATR_PERIOD) -> pd.DataFrame:
    """HalfTrend klasik (everget): up = high - ATR*amp, down = low + ATR*amp.

    trend 1 = up, -1 = down. Garis HalfTrend menempel: di uptrend nilainya
    max(up, garis sebelumnya); di downtrend min(down, garis sebelumnya).
    Trend berbalik kalau close menembus garis. Kolom baru: atr, ht, trend,
    flip (1 = flip ke BUY, -1 = flip ke SELL, 0 = tidak ada flip).
    """
    out = df.copy().reset_index(drop=True)
    high, low, close = out["high"], out["low"], out["close"]
    prev_close = close.shift()
    tr = pd.concat([high - low, (high - prev_close).abs(),
                    (low - prev_close).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / atr_period, adjust=False).mean()
    up = high - atr * amplitude
    down = low + atr * amplitude

    ht = np.full(len(out), np.nan)
    trend = np.ones(len(out), dtype=int)
    flip = np.zeros(len(out), dtype=int)
    ht[0] = float(up.iloc[0])
    trend[0] = 1
    for i in range(1, len(out)):
        if trend[i - 1] == 1:
            ht[i] = max(float(up.iloc[i]), ht[i - 1])
            if float(close.iloc[i]) < ht[i]:
                trend[i] = -1
                ht[i] = float(down.iloc[i])
                flip[i] = -1
            else:
                trend[i] = 1
        else:
            ht[i] = min(float(down.iloc[i]), ht[i - 1])
            if float(close.iloc[i]) > ht[i]:
                trend[i] = 1
                ht[i] = float(up.iloc[i])
                flip[i] = 1
            else:
                trend[i] = -1
    out["atr"] = atr
    out["ht"] = ht
    out["trend"] = trend
    out["flip"] = flip
    return out


def _plan_from_flip(df: pd.DataFrame, idx: int) -> dict:
    """Entry/SL/TP dari 1 bar flip. Arah selalu benar, SL minimal 1x ATR."""
    row = df.iloc[idx]
    entry = float(row["close"])
    atr = float(row["atr"])
    ht = float(row["ht"])
    direction = "BUY" if int(row["flip"]) == 1 else "SELL"
    if direction == "BUY":
        sl = min(ht, entry - atr)   # SL di bawah entry, minimal 1 ATR
        tp1, tp2, tp3 = entry + 1 * (entry - sl), entry + 2 * (entry - sl), entry + 3 * (entry - sl)
    else:
        sl = max(ht, entry + atr)   # SL di atas entry, minimal 1 ATR
        tp1, tp2, tp3 = entry - 1 * (sl - entry), entry - 2 * (sl - entry), entry - 3 * (sl - entry)
    risk = abs(entry - sl)
    return {"direction": direction, "entry": entry, "sl": sl, "risk": risk,
            "tp1": tp1, "tp2": tp2, "tp3": tp3, "atr": atr, "ht": ht,
            "index": int(idx), "time": row["ts"]}


def collect_signals(df: pd.DataFrame) -> list[dict]:
    """Semua sinyal flip (setelah warm-up) + plan entry/SL/TP masing-masing."""
    signals = []
    for i in range(WARMUP, len(df)):
        if int(df.iloc[i]["flip"]) != 0:
            signals.append(_plan_from_flip(df, i))
    return signals


def evaluate_signals(df: pd.DataFrame, signals: list[dict]) -> dict:
    """Statistik jujur dari histori, dibaca seperti tangga TP di screenshot:
    TP1/TP2/TP3 adalah milestone bersarang — sinyal yang kena TP3 dihitung
    juga kena TP1 dan TP2. Tiap sinyal dicek bar demi bar sampai flip
    berlawanan berikutnya (atau data habis): R yang ditangkap = level TP
    tertinggi yang sempat kena; kalau SL kena SEBELUM TP mana pun, -1R;
    kalau SL kena SETELAH TP1 sempat kena, R tetap di level TP itu
    (partial sudah dibank-kan). Bar yang sama kena SL dan TP -> SL menang
    (konservatif). Sinyal yang belum kena TP/SL sampai data habis =
    unresolved (0R, tidak dihitung kena TP)."""
    total = len(signals)
    tp1 = tp2 = tp3 = sl_hit = unresolved = 0
    total_r = 0.0
    for s in signals:
        idx = s["index"]
        direction = s["direction"]
        best = 0  # level TP tertinggi yang sempat kena
        outcome = 0
        for j in range(idx + 1, len(df)):
            if int(df.iloc[j]["flip"]) != 0:
                break  # flip berlawanan: sinyal lama kedaluwarsa
            hi, lo = float(df.iloc[j]["high"]), float(df.iloc[j]["low"])
            if direction == "BUY":
                if lo <= s["sl"]:
                    if best == 0:
                        outcome, sl_hit = -1, sl_hit + 1
                    else:
                        outcome = best  # TP sempat kena, R tetap di situ
                    break
                if hi >= s["tp3"]:
                    best = 3
                elif hi >= s["tp2"]:
                    best = max(best, 2)
                elif hi >= s["tp1"]:
                    best = max(best, 1)
            else:
                if hi >= s["sl"]:
                    if best == 0:
                        outcome, sl_hit = -1, sl_hit + 1
                    else:
                        outcome = best
                    break
                if lo <= s["tp3"]:
                    best = 3
                elif lo <= s["tp2"]:
                    best = max(best, 2)
                elif lo <= s["tp1"]:
                    best = max(best, 1)
        if best >= 1:
            tp1 += 1
            outcome = best
        if best >= 2:
            tp2 += 1
        if best >= 3:
            tp3 += 1
        if best == 0 and outcome == 0:
            unresolved += 1
        total_r += outcome
    return {
        "total": total, "tp1": tp1, "tp2": tp2, "tp3": tp3,
        "sl_hit": sl_hit, "unresolved": unresolved,
        "tp1_pct": round(100 * tp1 / total, 1) if total else 0.0,
        "tp2_pct": round(100 * tp2 / total, 1) if total else 0.0,
        "tp3_pct": round(100 * tp3 / total, 1) if total else 0.0,
        "total_r": round(total_r, 1),
    }


def _trend_efficiency(df: pd.DataFrame, window: int = 100) -> float:
    """% dari 100 bar terakhir yang close-nya berada di sisi trend garis
    HalfTrend (close > ht saat uptrend, close < ht saat downtrend).
    Tren bersih -> mendekati 100%; market choppy -> rendah."""
    tail = df.tail(window)
    if len(tail) == 0:
        return 0.0
    on_side = 0
    for _, r in tail.iterrows():
        if int(r["trend"]) == 1 and float(r["close"]) > float(r["ht"]):
            on_side += 1
        elif int(r["trend"]) == -1 and float(r["close"]) < float(r["ht"]):
            on_side += 1
    return round(100 * on_side / len(tail), 1)


# ------------------------------------------------------------------- panel
def build_sniper_panel(symbol: str, now: datetime | None = None) -> dict:
    """Panel sniper lengkap untuk 1 pair forex (M30, closed bars only).

    Sinyal hanya ditampilkan bila data segar, flip masih dalam masa
    berlaku 4 jam (8 bar M30), dan harga belum melewati SL/TP1.
    Sinyal tua/selesai tidak boleh tampil sebagai setup aktif."""
    symbol = symbol.upper()
    df = fetch_m30(symbol)
    if df is None or len(df) < WARMUP + 20:
        raise RuntimeError(f"Gagal ambil data M30 {symbol} dari Yahoo Finance")
    df = drop_forming_bar(df, now=now)
    if len(df) < WARMUP + 20:
        raise RuntimeError(f"Data M30 {symbol} kurang setelah buang bar berjalan")
    ht = halftrend(df)
    signals = collect_signals(ht)
    stats = evaluate_signals(ht, signals)

    last = ht.iloc[-1]
    price = float(last["close"])
    atr = float(last["atr"])
    ht_line = float(last["ht"])
    trend = "UPTREND" if int(last["trend"]) == 1 else "DOWNTREND"
    eff = _trend_efficiency(ht)
    dec = 2 if symbol in ("USD/JPY", "XAU/USD") else 4

    now_ts = pd.Timestamp(now or datetime.now(timezone.utc))
    if now_ts.tzinfo is None:
        now_ts = now_ts.tz_localize("UTC")
    last_ts = pd.Timestamp(last["ts"])
    if last_ts.tzinfo is None:
        last_ts = last_ts.tz_localize("UTC")
    candle_close = last_ts + pd.Timedelta(minutes=30)
    age_minutes = (now_ts - candle_close).total_seconds() / 60
    data_status = "LIVE" if -5 <= age_minutes <= 90 else "BASI"
    panel = {
        "symbol": symbol, "timeframe": "M30", "engine": "sniper-halftrend",
        "price": price, "dec": dec, "candles": len(ht),
        "last_bar_time": str(last["ts"]),
        "candle_close": candle_close.isoformat(),
        "data_status": data_status,
        "data_age_minutes": round(age_minutes, 1),
        "signal_status": "WAIT",
        "trend": trend, "ht_line": ht_line, "atr": atr,
        "trend_efficiency": eff, "spread": None,  # Yahoo tidak memberi spread
        "stats": stats, "signal": None,
    }
    if signals:
        s = signals[-1]
        bars_ago = len(ht) - 1 - s["index"]
        # Selesai bila TP1/SL pernah tersentuh high/low bar sesudah flip,
        # bukan hanya close terakhir — harga bisa sudah lewat TP lalu
        # memantul, sinyal lama tidak boleh tampil AKTIF lagi.
        after = ht.iloc[s["index"] + 1:]
        if s["direction"] == "BUY":
            finished = bool(len(after) and (after["low"].min() <= s["sl"]
                                            or after["high"].max() >= s["tp1"]))
        else:
            finished = bool(len(after) and (after["high"].max() >= s["sl"]
                                            or after["low"].min() <= s["tp1"]))
        if data_status != "LIVE":
            panel["signal_status"] = "DATA BASI"
        elif bars_ago > 8:
            panel["signal_status"] = "BASI"
        elif finished:
            panel["signal_status"] = "SELESAI"
        else:
            ts = pd.Timestamp(s["time"])
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            wib = ts.tz_convert(WIB)
            panel["signal_status"] = "AKTIF"
            panel["signal"] = {
                **s,
                "bars_ago": bars_ago,
                "time_wib": wib.strftime("%H:%M WIB, %d %b"),
                "time_utc": str(s["time"]),
            }
    return panel


def _f(v: float, dec: int) -> str:
    return f"{v:,.{dec}f}"


def format_sniper_text(panel: dict) -> str:
    """Panel teks gaya screenshot — dipakai sebagai caption foto & fallback."""
    dec = panel["dec"]
    st = panel["stats"]
    sig = panel["signal"]
    badge = {"BUY": "🟢 BUY", "SELL": "🔴 SELL"}.get(
        sig["direction"] if sig else "", "⏸️ WAIT")
    lines = [
        f"🎯 *E.C.T SNIPER ENTRY V3 — {panel['symbol']} | M30 | HalfTrend PRO*",
        "",
        f"📌 CURRENT SIGNAL: {badge}",
    ]
    if sig:
        d = sig["direction"]
        r = sig["risk"]
        lines += [
            f"Sinyal: {sig['bars_ago']} bars ago @ {sig['time_wib']}",
            f"Entry price: {_f(sig['entry'], dec)}",
            f"Stop loss: {_f(sig['sl'], dec)}  ({'-' if d == 'BUY' else '+'}{_f(r, dec)})",
            f"Take profit 1: {_f(sig['tp1'], dec)}  (+1R)",
            f"Take profit 2: {_f(sig['tp2'], dec)}  (+2R)",
            f"Take profit 3: {_f(sig['tp3'], dec)}  (+3R)",
        ]
    else:
        lines.append("Belum ada sinyal flip di histori yang dipindai.")
    lines += [
        "",
        f"📊 SIGNAL STATISTICS (histori {st['total']} sinyal)",
        f"Total signals: {st['total']} | Reached TP: {st['tp1']}",
        f"TP1: {st['tp1']} ({st['tp1_pct']}%) | TP2: {st['tp2']} ({st['tp2_pct']}%) | "
        f"TP3: {st['tp3']} ({st['tp3_pct']}%)",
        f"SL kena: {st['sl_hit']} | Belum selesai: {st['unresolved']}",
        f"Total R ditangkap: {st['total_r']:+.1f}R",
        "",
        "📈 MARKET",
        f"Trend: {'🔼 ' if panel['trend'] == 'UPTREND' else '🔽 '}{panel['trend']}",
        f"HalfTrend line: {_f(panel['ht_line'], dec)}",
        f"Trend efficiency: {panel['trend_efficiency']}%  "
        f"({'RANGE' if panel['trend_efficiency'] < 50 else 'TREND'})",
        f"Volatility (ATR 100): {_f(panel['atr'], dec)}",
        f"Harga terakhir: {_f(panel['price'], dec)} ({panel['candles']} candle M30, "
        f"bar terakhir tutup {panel['last_bar_time'][:16]} UTC)",
        "Spread: — (Yahoo tidak memberi spread)",
        "",
        "📝 SIGNAL REAL-TIME — informasional saja, bot tidak auto-trading.",
        "⚠️ Sinyal bukan jaminan profit. Statistik di atas dari histori, "
        "bukan janji hasil ke depan.",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------- gambar
def render_sniper_image(panel: dict, path: str) -> str:
    """Render panel gelap ala screenshot (PIL). Return path file PNG."""
    from PIL import Image, ImageDraw, ImageFont

    W, H = 720, 1600  # tinggi dipotong ke isi di akhir (crop)
    BG = (10, 17, 40)
    PANEL = (16, 26, 58)
    LINE = (38, 68, 130)
    TXT = (235, 240, 255)
    MUT = (150, 165, 200)
    GREEN = (0, 200, 120)
    RED = (255, 70, 90)
    BLUE = (70, 140, 255)

    def font(size, bold=False):
        p = ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
             else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
        return ImageFont.truetype(p, size)

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    x0, x1 = 28, W - 28
    y = 28
    dec = panel["dec"]
    st = panel["stats"]
    sig = panel["signal"]

    def section(title, yy):
        d.text((x0, yy), title, font=font(24, True), fill=TXT)
        d.line([(x0, yy + 38), (x1, yy + 38)], fill=LINE, width=3)
        return yy + 56

    def row(label, value, yy, vcolor=TXT, lsize=26, vsize=26, vbold=True):
        d.text((x0, yy), label, font=font(lsize), fill=MUT)
        tw = d.textlength(value, font=font(vsize, vbold))
        d.text((x1 - tw, yy), value, font=font(vsize, vbold), fill=vcolor)
        return yy + 44

    # Header
    d.text((x0, y), "E.C.T SNIPER ENTRY V3", font=font(34, True), fill=TXT)
    d.text((x1 - d.textlength("M30", font=font(24, True)), y + 6),
           "M30", font=font(24, True), fill=MUT)
    y += 48
    d.text((x0, y), f"{panel['symbol']}  |  HalfTrend PRO", font=font(24), fill=MUT)
    y += 52

    # Current signal
    y = section("CURRENT SIGNAL", y)
    if sig:
        badge = "BUY" if sig["direction"] == "BUY" else "SELL"
        color = GREEN if badge == "BUY" else RED
        d.rounded_rectangle([x0, y, x1, y + 64], radius=10, fill=color)
        d.text((x0 + 20, y + 12), badge, font=font(32, True), fill=(255, 255, 255))
        info = f"{sig['bars_ago']} bars ago @ {sig['time_wib'].replace(' WIB', '')}"
        tw = d.textlength(info, font=font(22))
        d.text((x1 - tw - 16, y + 18), info, font=font(22), fill=(255, 255, 255))
        y += 84
        d_ = sig["direction"]
        r = sig["risk"]
        y = row("Entry price", _f(sig["entry"], dec), y)
        y = row("Stop loss", f"{_f(sig['sl'], dec)}  ({'-' if d_ == 'BUY' else '+'}{_f(r, dec)})", y, RED)
        y = row("Take profit 1", f"{_f(sig['tp1'], dec)}  (+1R)", y, GREEN)
        y = row("Take profit 2", f"{_f(sig['tp2'], dec)}  (+2R)", y, GREEN)
        y = row("Take profit 3", f"{_f(sig['tp3'], dec)}  (+3R)", y, GREEN)
    else:
        d.text((x0, y), "WAIT — belum ada sinyal flip", font=font(28, True), fill=MUT)
        y += 56
    y += 16

    # Statistics
    y = section("SIGNAL STATISTICS", y)
    # dua kotak besar: total & reached TP
    bw = (x1 - x0 - 16) // 2
    for i, (num, lab, col) in enumerate([
            (str(st["total"]), "TOTAL SIGNALS", TXT),
            (str(st["tp1"]), "REACHED TAKE PROFIT", GREEN)]):
        bx = x0 + i * (bw + 16)
        d.rounded_rectangle([bx, y, bx + bw, y + 96], radius=10, fill=PANEL,
                            outline=LINE, width=2)
        d.text((bx + 20, y + 8), num, font=font(40, True), fill=col)
        d.text((bx + 20, y + 58), lab, font=font(20), fill=MUT)
    y += 116
    for lab, num, pct in [("Take profit 1 reached", st["tp1"], st["tp1_pct"]),
                          ("Take profit 2 reached", st["tp2"], st["tp2_pct"]),
                          ("Take profit 3 reached", st["tp3"], st["tp3_pct"])]:
        d.text((x0, y), lab, font=font(24), fill=MUT)
        val = f"{num}   {pct}%"
        tw = d.textlength(val, font=font(24, True))
        d.text((x1 - tw, y), val, font=font(24, True), fill=GREEN)
        y += 36
        frac = (pct / 100.0) if st["total"] else 0.0
        d.rounded_rectangle([x0, y, x1, y + 10], radius=5, fill=PANEL)
        if frac > 0:
            d.rounded_rectangle([x0, y, x0 + int((x1 - x0) * frac), y + 10],
                                radius=5, fill=GREEN)
        y += 26
    y = row("SL kena", str(st["sl_hit"]), y, RED)
    y = row("Belum selesai", str(st["unresolved"]), y, MUT)
    y = row("Total R ditangkap", f"{st['total_r']:+.1f}R",
            y, GREEN if st["total_r"] >= 0 else RED)
    y += 16

    # Market
    y = section("MARKET", y)
    trend_txt = panel["trend"]
    tcol = GREEN if trend_txt == "UPTREND" else RED
    y = row("Trend", trend_txt, y, tcol)
    y = row("HalfTrend line", _f(panel["ht_line"], dec), y)
    y = row("Trend efficiency",
            f"{panel['trend_efficiency']}%  "
            f"({'RANGE' if panel['trend_efficiency'] < 50 else 'TREND'})", y)
    y = row("Volatility (ATR 100)", _f(panel["atr"], dec), y)
    y = row("Harga terakhir", _f(panel["price"], dec), y)
    y = row("Spread", "—", y, MUT)
    y += 20
    d.text((x0, y), "Signal Real-time — bukan jaminan profit. No repaint: hanya",
           font=font(20), fill=MUT)
    y += 28
    d.text((x0, y), "bar yang sudah tutup yang dipakai.",
           font=font(20), fill=MUT)
    y += 28

    img = img.crop((0, 0, W, y + 24))  # potong sisa kanvas kosong
    img.save(path, "PNG")
    return path


# ------------------------------------------------------------------- log
def log_sniper_signal(panel: dict) -> dict | None:
    """Catat sinyal sniper yang dikirim ke user (append JSON)."""
    sig = panel.get("signal")
    if not sig:
        return None
    try:
        with open(LOG_PATH) as f:
            recs = json.load(f)
    except Exception:
        recs = []
    rec = {
        "time_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": "sniper-paper",
        "symbol": panel["symbol"], "timeframe": "M30",
        "direction": sig["direction"],
        "signal_time_utc": sig["time_utc"], "bars_ago": sig["bars_ago"],
        "entry": sig["entry"], "sl": sig["sl"],
        "tp1": sig["tp1"], "tp2": sig["tp2"], "tp3": sig["tp3"],
        "risk": sig["risk"], "trend": panel["trend"],
        "ht_line": panel["ht_line"], "atr": panel["atr"],
        "note": "SIGNAL REAL-TIME — informasional, bot tidak auto-trading",
    }
    recs.append(rec)
    with open(LOG_PATH, "w") as f:
        json.dump(recs, f, indent=2)
    return rec
