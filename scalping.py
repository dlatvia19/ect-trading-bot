"""Mesin skor konfluensi VIP E.C.T — mode SCALPING saja.

Sumber aturan: prompt Senior Scalping Analyst dari user (2026-12-15).
Mode swing dibatalkan user, tidak diimplementasikan. Prinsip jujur:
- Skor 0-100 dari komponen berbobot tetap. >=85 SIGNAL A+,
  75-84 WATCHLIST, <75 NO TRADE.
- Data yang tidak tersedia TIDAK dikarang: komponennya 0 dan dicatat
  di need_data (mis. spread forex Yahoo tidak ada -> NEED DATA).
- Hanya candle tutup yang dinilai (pemanggil wajib menyaring).
- NO TRADE adalah keputusan valid dan ikut dijurnal.
- Skor bukan probabilitas menang, bukan jaminan profit.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
JOURNAL_FILE = os.path.join(BASE, "signal_journal.jsonl")

WIB = ZoneInfo("Asia/Jakarta")
LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")

# Parameter strategi: SATU sumber di config/strategy.yaml (master spec
# Bagian 5.2). Fallback di bawah hanya bila file hilang/rusak.
_DEFAULT_WEIGHTS = {
    "bias": 15, "sweep_crt": 20, "ote_ob_fvg": 15, "snr": 10,
    "orderflow": 15, "kill_zone": 10, "spread_vol": 5, "rr": 5,
    "news_clear": 5,
}
_DEFAULT_MODES = {
    "scalping": {
        "label": "VIP SCALP", "signal_min": 85, "watch_min": 75,
        "rr_min": 1.5, "risk_pct": 0.5, "expiry_minutes": 15,
        "time_stop_minutes": 20, "max_per_session": 3, "max_per_day": 6,
        "bias_tfs": "H1/H4",
    },
}
_DEFAULT_CORRELATION = [
    {"EUR/USD", "GBP/USD"},
    {"BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT"},
]
PIPELINE_STAGES = ["SCAN", "SETUP", "WAIT", "ENTRY", "MANAGE", "EXIT"]
STALE_CANDLE_MAX_MINUTES = 20


def _load_strategy_config() -> dict:
    path = os.path.join(BASE, "config", "strategy.yaml")
    try:
        import yaml
        with open(path) as f:
            cfg = yaml.safe_load(f) or {}
        weights = {k: float(v) for k, v in cfg["weights"].items()}
        assert abs(sum(weights.values()) - 100) < 0.01
        modes = cfg["modes"]
        corr = [set(g) for g in cfg.get("correlation_groups", [])]
        return {"weights": weights, "modes": modes,
                "correlation": corr or _DEFAULT_CORRELATION,
                "pipeline": cfg.get("pipeline_stages") or PIPELINE_STAGES,
                "stale_max": int(cfg.get("stale_candle_max_minutes", 20))}
    except Exception:
        return {"weights": _DEFAULT_WEIGHTS, "modes": _DEFAULT_MODES,
                "correlation": _DEFAULT_CORRELATION,
                "pipeline": PIPELINE_STAGES, "stale_max": 20}


_CFG = _load_strategy_config()
WEIGHTS = _CFG["weights"]
MODES = _CFG["modes"]
CORRELATION_GROUPS = _CFG["correlation"]
PIPELINE_STAGES = _CFG["pipeline"]
STALE_CANDLE_MAX_MINUTES = _CFG["stale_max"]
KILL_SWITCH_FILE = os.path.join(BASE, "signal_kill_switch.json")


def kill_switch_active() -> dict:
    """Kill switch signal: file {"active": true, "reason": "..."}.
    Aktif = semua penilaian NO_TRADE (fail-safe, master spec Bagian 1)."""
    try:
        with open(KILL_SWITCH_FILE) as f:
            data = json.load(f)
        return {"active": bool(data.get("active")),
                "reason": str(data.get("reason") or "Kill switch signal aktif")}
    except Exception:
        return {"active": False, "reason": ""}


def pipeline_stage(classification: str, blocks: list | None = None,
                   outcome: str | None = None) -> str:
    """Pipeline SCAN > SETUP > WAIT > ENTRY > MANAGE > EXIT."""
    if outcome in ("win", "loss"):
        return "EXIT"
    if classification == "SIGNAL":
        return "ENTRY"
    if classification == "WATCHLIST":
        return "WAIT"
    if classification == "NEED_DATA":
        return "SCAN"
    return "SETUP" if blocks else "SCAN"


def candle_stale(df, now: datetime | None = None,
                 max_minutes: int | None = None) -> dict:
    """Fail-safe data basi: candle tutup terakhir terlalu tua."""
    now = now or datetime.now(timezone.utc)
    limit = max_minutes or STALE_CANDLE_MAX_MINUTES
    try:
        ts = df.iloc[-1]["ts"]
        import pandas as pd
        ts = pd.Timestamp(ts)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        age = (now - ts.to_pydatetime()).total_seconds() / 60
        return {"stale": age > limit + 5, "age_minutes": round(age, 1)}
    except Exception:
        return {"stale": False, "age_minutes": None}


# ------------------------------------------------------------------ sesi
def kill_zone(now: datetime | None = None) -> dict:
    """Kill zone London/NY DST-aware via zona lokal bursa.

    London open window 08:00-11:00 Europe/London, New York 08:00-11:00
    America/New_York. zoneinfo menangani DST otomatis (WIB ikut geser).
    Crypto tidak terikat kill zone (volume 24 jam) — pemanggil yang
    memutuskan bobotnya."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    lon = now.astimezone(LONDON)
    ny = now.astimezone(NEW_YORK)
    lon_h = lon.hour + lon.minute / 60
    ny_h = ny.hour + ny.minute / 60
    in_lon = 8 <= lon_h < 11
    in_ny = 8 <= ny_h < 11
    if in_lon and in_ny:
        name = "Overlap London+New York"
    elif in_lon:
        name = "London open"
    elif in_ny:
        name = "New York open"
    else:
        name = "Di luar kill zone"
    return {
        "active": bool(in_lon or in_ny), "name": name,
        "london_local": lon.strftime("%H:%M %Z"),
        "new_york_local": ny.strftime("%H:%M %Z"),
        "wib": now.astimezone(WIB).strftime("%H:%M WIB"),
        # 15 menit pertama open sesi: tunggu sweep selesai.
        "first_15m": bool((in_lon and lon_h < 8.25) or (in_ny and ny_h < 8.25)),
    }


def funding_settlement_near(now: datetime | None = None, window_min: int = 5) -> bool:
    """Crypto: hindari ±5 menit funding settlement 00/08/16 UTC."""
    now = now or datetime.now(timezone.utc)
    mins = now.hour * 60 + now.minute
    return any(abs(mins - s) <= window_min or abs(mins - s) >= 1440 - window_min
               for s in (0, 480, 960))


# ------------------------------------------------------------------ struktur
def premium_discount(price: float, swing_high: float, swing_low: float) -> dict:
    """Posisi harga di range swing HTF: <50% discount, >50% premium."""
    span = swing_high - swing_low
    if span <= 0:
        return {"zone": "unknown", "pct": None, "equilibrium": None}
    pct = (price - swing_low) / span * 100
    zone = "discount" if pct < 40 else ("premium" if pct > 60 else "equilibrium")
    return {"zone": zone, "pct": round(pct, 1),
            "equilibrium": round((swing_high + swing_low) / 2, 8)}


def atr_regime(atr_now: float, atr_avg50: float | None) -> dict:
    """Regime volatilitas: ATR M5 vs rata-rata ATR 50."""
    if not atr_avg50 or atr_avg50 <= 0:
        return {"regime": "unknown", "ratio": None}
    ratio = atr_now / atr_avg50
    if ratio < 0.6:
        regime = "compression"
    elif ratio > 2.0:
        regime = "expansion_extreme"
    elif ratio > 1.3:
        regime = "expansion"
    elif ratio >= 0.85:
        regime = "trending"
    else:
        regime = "range"
    return {"regime": regime, "ratio": round(ratio, 2)}


def detect_crt(df, direction: int) -> dict:
    """CRT: candle referensi (kedua terakhir), candle terakhir sweep
    High/Low referensi lalu CLOSE kembali di dalam range.

    direction +1 (BUY): sweep low referensi, close di atas low itu.
    direction -1 (SELL): sweep high referensi, close di bawah high itu.
    df: candle tutup, kolom open/high/low/close."""
    if df is None or len(df) < 3:
        return {"valid": False, "reason": "data kurang"}
    ref, cur = df.iloc[-2], df.iloc[-1]
    ref_hi, ref_lo = float(ref["high"]), float(ref["low"])
    cur_hi, cur_lo, cur_close = float(cur["high"]), float(cur["low"]), float(cur["close"])
    mid = (ref_hi + ref_lo) / 2
    if direction > 0 and cur_lo < ref_lo and cur_close > ref_lo:
        return {"valid": True, "side": "sweep_low", "ref_high": ref_hi,
                "ref_low": ref_lo, "midpoint": mid,
                "reason": "Sweep low referensi + close kembali di dalam range (CRT BUY)"}
    if direction < 0 and cur_hi > ref_hi and cur_close < ref_hi:
        return {"valid": True, "side": "sweep_high", "ref_high": ref_hi,
                "ref_low": ref_lo, "midpoint": mid,
                "reason": "Sweep high referensi + close kembali di dalam range (CRT SELL)"}
    return {"valid": False, "ref_high": ref_hi, "ref_low": ref_lo,
            "midpoint": mid, "reason": "Tidak ada sweep+close-back CRT di candle tutup terakhir"}


def detect_fvg(df, direction: int, lookback: int = 10) -> dict:
    """Fair Value Gap 3-candle searah direction dalam lookback terakhir."""
    if df is None or len(df) < 3:
        return {"valid": False}
    tail = df.tail(lookback).reset_index(drop=True)
    for i in range(len(tail) - 2, 0, -1):
        a, c = tail.iloc[i - 1], tail.iloc[i + 1]
        if direction > 0 and float(a["high"]) < float(c["low"]):
            return {"valid": True, "zone": [float(a["high"]), float(c["low"])],
                    "reason": "FVG bullish M5/M15"}
        if direction < 0 and float(a["low"]) > float(c["high"]):
            return {"valid": True, "zone": [float(c["high"]), float(a["low"])],
                    "reason": "FVG bearish M5/M15"}
    return {"valid": False}


def detect_order_block(df, direction: int, lookback: int = 15) -> dict:
    """Order block sederhana: candle berlawanan terakhir sebelum
    displacement searah (body > 1,2x rata-rata body lookback)."""
    if df is None or len(df) < 5:
        return {"valid": False}
    tail = df.tail(lookback).reset_index(drop=True)
    bodies = (tail["close"] - tail["open"]).abs()
    avg = float(bodies.mean()) or 0
    for i in range(len(tail) - 1, 0, -1):
        body = float(tail.iloc[i]["close"] - tail.iloc[i]["open"])
        prev_body = float(tail.iloc[i - 1]["close"] - tail.iloc[i - 1]["open"])
        if avg and abs(body) > 1.2 * avg and (body > 0) == (direction > 0) \
                and (prev_body > 0) != (direction > 0):
            ob = tail.iloc[i - 1]
            return {"valid": True,
                    "zone": [float(ob["low"]), float(ob["high"])],
                    "reason": "Order block sebelum displacement"}
    return {"valid": False}


def ote_zone(df, direction: int, lookback: int = 30) -> dict:
    """Zona OTE Fib 0.62-0.79 dari impulse leg terakhir (swing
    low->high untuk BUY, high->low untuk SELL) + harga di dalamnya?"""
    if df is None or len(df) < 10:
        return {"valid": False, "in_zone": False}
    tail = df.tail(lookback)
    hi, lo = float(tail["high"].max()), float(tail["low"].min())
    span = hi - lo
    if span <= 0:
        return {"valid": False, "in_zone": False}
    price = float(df.iloc[-1]["close"])
    if direction > 0:  # retracement turun dari high
        z_hi, z_lo = hi - 0.62 * span, hi - 0.79 * span
    else:
        z_lo, z_hi = lo + 0.62 * span, lo + 0.79 * span
    return {"valid": True, "zone": [round(z_lo, 8), round(z_hi, 8)],
            "sweet_spot": round((z_lo + z_hi) / 2, 8),
            "in_zone": bool(z_lo <= price <= z_hi),
            "swing_high": hi, "swing_low": lo}


def snr_zones(price: float, levels: list, atr: float) -> dict:
    """Level SNR terdekat sebagai ZONA (tebal 0,25 ATR). Kuat bila
    harga berada di dalam zona salah satu level kunci."""
    clean = [float(x) for x in levels if x]
    if not clean or atr <= 0:
        return {"strong": False, "nearest": None, "zones": []}
    zones = [{"level": lv, "zone": [lv - 0.25 * atr, lv + 0.25 * atr]}
             for lv in clean]
    nearest = min(zones, key=lambda z: abs(z["level"] - price))
    in_zone = nearest["zone"][0] <= price <= nearest["zone"][1]
    return {"strong": bool(in_zone), "nearest": nearest["level"],
            "distance_atr": round(abs(nearest["level"] - price) / atr, 2),
            "zones": zones}


# ------------------------------------------------------------------ skor
def score_confluence(parts: dict) -> dict:
    """parts: nama komponen -> fraksi 0..1 dari bobotnya (atau None =
    data tidak tersedia -> 0 + NEED DATA). Return skor 0-100 + rincian."""
    detail, need_data, total = {}, [], 0.0
    for name, weight in WEIGHTS.items():
        frac = parts.get(name)
        if frac is None:
            need_data.append(name)
            detail[name] = {"points": 0, "max": weight, "status": "NEED DATA"}
            continue
        frac = max(0.0, min(1.0, float(frac)))
        pts = round(weight * frac, 1)
        total += pts
        detail[name] = {"points": pts, "max": weight,
                        "status": "ok" if frac > 0 else "tidak terpenuhi"}
    return {"score": int(round(total)), "detail": detail, "need_data": need_data}


def classify(score: int, mode: str = "scalping") -> str:
    cfg = MODES[mode]
    if score >= cfg["signal_min"]:
        return "SIGNAL"
    if score >= cfg["watch_min"]:
        return "WATCHLIST"
    return "NO_TRADE"


# ------------------------------------------------------------------ risiko
def validate_levels(direction: str, entry: float, sl: float,
                    tps: list, mode: str = "scalping") -> dict:
    """Validasi kode sebelum kirim: sisi SL/TP benar, RR TP akhir
    >= minimum mode, jarak masuk akal. Return {ok, errors, rr}."""
    errors = []
    if direction not in ("BUY", "SELL"):
        errors.append(f"direction tidak valid: {direction}")
    if entry <= 0 or sl <= 0 or not tps or any(t <= 0 for t in tps):
        errors.append("entry/SL/TP harus > 0")
    risk = abs(entry - sl)
    if risk <= 0:
        errors.append("jarak SL nol")
    if direction == "BUY":
        if sl >= entry:
            errors.append("BUY tapi SL di atas/sama entry")
        if any(t <= entry for t in tps):
            errors.append("BUY tapi ada TP di bawah/sama entry")
    if direction == "SELL":
        if sl <= entry:
            errors.append("SELL tapi SL di bawah/sama entry")
        if any(t >= entry for t in tps):
            errors.append("SELL tapi ada TP di atas/sama entry")
    rr = abs(tps[-1] - entry) / risk if risk > 0 and tps else 0.0
    if rr < MODES[mode]["rr_min"]:
        errors.append(f"RR 1:{rr:.2f} < minimum 1:{MODES[mode]['rr_min']} mode {mode}")
    return {"ok": not errors, "errors": errors, "rr": round(rr, 2),
            "risk_distance": risk}


def lot_size(symbol: str, balance: float, risk_pct: float,
             entry: float, sl: float) -> dict:
    """Hitung lot/size dari risiko %. Forex majors: 1 lot = 100k unit,
    nilai pip per lot ~ $10 (USD quote) / USDJPY disesuaikan harga.
    XAU: 1 lot = 100 oz. Crypto: size koin = risiko$ / jarak SL."""
    risk_usd = balance * risk_pct / 100
    dist = abs(entry - sl)
    if dist <= 0 or balance <= 0:
        return {"ok": False, "reason": "balance/jarak SL tidak valid"}
    sym = symbol.upper()
    if "/" in sym and sym.endswith("USDT"):
        qty = risk_usd / dist
        return {"ok": True, "size": round(qty, 6), "unit": sym.split("/")[0],
                "risk_usd": round(risk_usd, 2)}
    if sym == "XAU/USD":
        lot = risk_usd / (dist * 100)  # $1 gerak x 100 oz per lot
    elif sym == "USD/JPY":
        pip_value_per_lot = 1000 / entry  # 0,01 x 100k JPY -> USD
        lot = risk_usd / ((dist / 0.01) * pip_value_per_lot)
    else:  # EUR/USD, GBP/USD: pip 0,0001, $10/pip/lot
        lot = risk_usd / ((dist / 0.0001) * 10)
    return {"ok": True, "lot": round(lot, 3), "risk_usd": round(risk_usd, 2),
            "note": "lot < 0,01 = modal terlalu kecil untuk risiko ini, jangan dipaksa" if lot < 0.01 else ""}


def late_entry(price_now: float, entry: float, sl: float, direction: str) -> bool:
    """Harga sudah bergerak >0,3R searah dari entry zone = batal."""
    r = abs(entry - sl)
    if r <= 0:
        return True
    moved = (price_now - entry) if direction == "BUY" else (entry - price_now)
    return moved > 0.3 * r


# ------------------------------------------------------------------ jurnal
def journal_append(record: dict, path: str = JOURNAL_FILE) -> dict:
    """Jurnal immutable append-only + hash-chain (master spec Bagian 1):
    tiap record mengikat hash record sebelumnya, edit diam-diam ketahuan."""
    rec = dict(record)
    rec.setdefault("ts", datetime.now(timezone.utc).isoformat())
    prev_hash = ""
    try:
        with open(path) as f:
            lines = [x for x in f.readlines() if x.strip()]
        if lines:
            prev_hash = json.loads(lines[-1]).get("record_hash", "")
    except Exception:
        pass
    rec["prev_hash"] = prev_hash
    payload = json.dumps(rec, ensure_ascii=False, sort_keys=True)
    rec["record_hash"] = hashlib.sha256(
        (prev_hash + payload).encode()).hexdigest()
    try:
        with open(path, "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return rec


def journal_verify_chain(path: str = JOURNAL_FILE) -> dict:
    """Verifikasi hash-chain jurnal; record lama tanpa hash dilewati."""
    prev, checked, broken = "", 0, []
    for i, rec in enumerate(journal_read(path, limit=100000)):
        if "record_hash" not in rec:
            continue
        body = {k: v for k, v in rec.items() if k != "record_hash"}
        expect = hashlib.sha256(
            (rec.get("prev_hash", "") +
             json.dumps(body, ensure_ascii=False, sort_keys=True)).encode()
        ).hexdigest()
        checked += 1
        if expect != rec["record_hash"] or rec.get("prev_hash", "") != prev:
            broken.append(i)
        prev = rec["record_hash"]
    return {"ok": not broken, "checked": checked, "broken_at": broken}


def journal_read(path: str = JOURNAL_FILE, limit: int = 500) -> list:
    try:
        with open(path) as f:
            lines = f.readlines()[-limit:]
        return [json.loads(x) for x in lines if x.strip()]
    except Exception:
        return []


def circuit_breaker(records: list, now: datetime | None = None) -> dict:
    """2 loss beruntun = jeda 30-60 mnt; 3 loss / DD harian 2% = STOP.
    Outcome dibaca dari jurnal (field outcome: win/loss + r_multiple).
    Tanpa outcome tercatat = tidak ada blokir (jujur, bukan dikarang)."""
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(WIB).date()
    outcomes = [r for r in records if r.get("outcome") in ("win", "loss")]
    streak = 0
    for r in reversed(outcomes):
        if r["outcome"] == "loss":
            streak += 1
        else:
            break
    daily_r = sum(float(r.get("r_multiple") or 0) for r in outcomes
                  if _same_wib_day(r.get("ts"), today))
    # DD harian 2% pada risiko 0,5%/trade = -4R.
    if streak >= 3 or daily_r <= -4:
        return {"blocked": True, "reason": f"STOP hari ini: {streak} loss beruntun, R harian {daily_r:+.1f}",
                "loss_streak": streak, "daily_r": daily_r}
    if streak == 2:
        return {"blocked": True, "reason": "Jeda 30-60 menit: 2 loss beruntun",
                "loss_streak": streak, "daily_r": daily_r}
    return {"blocked": False, "reason": "", "loss_streak": streak, "daily_r": daily_r}


def _same_wib_day(ts_iso, day) -> bool:
    try:
        return datetime.fromisoformat(ts_iso).astimezone(WIB).date() == day
    except Exception:
        return False


def signal_counts(records: list, now: datetime | None = None) -> dict:
    """Jumlah SIGNAL terkirim hari ini (WIB) + sesi berjalan, dan
    simbol aktif untuk cek korelasi / maks 2 aktif."""
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(WIB).date()
    sent = [r for r in records if r.get("classification") == "SIGNAL"
            and _same_wib_day(r.get("ts"), today)]
    active = [r for r in sent if not r.get("outcome")]
    return {"today": len(sent), "active": len(active),
            "active_symbols": [r.get("symbol") for r in active]}


def correlation_conflict(symbol: str, direction: str, records: list) -> bool:
    """Signal aktif searah pada grup korelasi yang sama."""
    for r in records:
        if r.get("classification") != "SIGNAL" or r.get("outcome"):
            continue
        if r.get("direction") != direction or r.get("symbol") == symbol:
            continue
        for group in CORRELATION_GROUPS:
            if symbol in group and r.get("symbol") in group:
                return True
    return False


# ------------------------------------------------------------------ output
def build_signal_json(mode: str, symbol: str, direction: str, score: int,
                      entry_zone: list, sl: float, tps: list, rr: float,
                      risk_pct: float, lot: dict, confluence: list,
                      orderflow: str, trigger: str, invalidation: str,
                      bias: str, regime: str, session: str,
                      spread_note: str, need_data: list,
                      now: datetime | None = None) -> dict:
    """JSON ketat signal VIP (skema tetap, divalidasi sebelum kirim)."""
    cfg = MODES[mode]
    now = now or datetime.now(timezone.utc)
    valid_until = now + timedelta(minutes=cfg["expiry_minutes"])
    return {
        "schema": "ect-vip-signal/v1",
        "mode": mode,
        "pair": symbol,
        "direction": direction,
        "score": score,
        "classification": classify(score, mode),
        "bias": bias,
        "regime": regime,
        "session": session,
        "entry_zone": entry_zone,
        "stop_loss": sl,
        "take_profits": tps,
        "risk_reward": rr,
        "spread": spread_note,
        "risk_pct": risk_pct,
        "lot": lot,
        "confluence": confluence,
        "orderflow": orderflow,
        "trigger_ltf": trigger,
        "invalidation": invalidation,
        "time_stop_minutes": cfg["time_stop_minutes"],
        "valid_until_wib": valid_until.astimezone(WIB).strftime("%Y-%m-%d %H:%M WIB"),
        "need_data": need_data,
        "disclaimer": "Bukan jaminan profit. Trading berisiko tinggi.",
    }


def validate_signal_json(sig: dict) -> dict:
    """Validasi skema + level + lot sebelum kirim ke Telegram."""
    errors = []
    required = ["schema", "mode", "pair", "direction", "score",
                "classification", "entry_zone", "stop_loss",
                "take_profits", "risk_reward", "valid_until_wib"]
    for k in required:
        if k not in sig:
            errors.append(f"field hilang: {k}")
    if errors:
        return {"ok": False, "errors": errors}
    if sig["mode"] not in MODES:
        errors.append("mode tidak dikenal")
    if not (0 <= sig["score"] <= 100):
        errors.append("score di luar 0-100")
    entry = sum(sig["entry_zone"]) / len(sig["entry_zone"])
    lv = validate_levels(sig["direction"], entry, sig["stop_loss"],
                         sig["take_profits"], sig["mode"])
    errors += lv["errors"]
    if sig["classification"] == "SIGNAL" and sig["score"] < MODES[sig["mode"]]["signal_min"]:
        errors.append("SIGNAL tapi skor di bawah ambang mode")
    return {"ok": not errors, "errors": errors, "rr": lv["rr"]}


def format_vip_text(sig: dict, dec: int = 2) -> str:
    cfg = MODES[sig["mode"]]
    ez = sig["entry_zone"]
    tps = " / ".join(f"{t:,.{dec}f}" for t in sig["take_profits"])
    lot = sig.get("lot") or {}
    lot_txt = (f"{lot.get('lot')} lot" if "lot" in lot
               else f"{lot.get('size')} {lot.get('unit', '')}".strip())
    lines = [
        f"⚡ {cfg['label']} | {sig['pair']} | {sig['direction']} | Skor: {sig['score']}/100",
        f"- Bias {cfg['bias_tfs']} & Regime: {sig['bias']} · {sig['regime']}",
        f"- Sesi/Kill Zone: {sig['session']}",
        f"- Entry Zone: {ez[0]:,.{dec}f} – {ez[1]:,.{dec}f}",
        f"- Stop Loss: {sig['stop_loss']:,.{dec}f}",
        f"- TP1/TP2/TP3: {tps}",
        f"- Risk-Reward: 1:{sig['risk_reward']}",
        f"- Spread: {sig['spread']}",
        f"- Risiko disarankan: {sig['risk_pct']}% | Estimasi lot/size: {lot_txt}",
        f"- Konfluensi: {'; '.join(sig['confluence'])}",
        f"- Konfirmasi Orderflow/Data: {sig['orderflow']}",
        f"- Trigger Entry LTF: {sig['trigger_ltf']}",
        f"- Invalidasi: {sig['invalidation']}",
    ]
    if sig.get("time_stop_minutes"):
        lines.append(f"- Time Stop: {sig['time_stop_minutes']} menit tanpa gerak ke TP1 = keluar")
    lines += [
        f"- Signal Berlaku Sampai: {sig['valid_until_wib']}",
    ]
    if sig.get("need_data"):
        lines.append(f"- Data kurang (skor sudah dikurangi): {', '.join(sig['need_data'])}")
    lines.append(f"- Disclaimer: {sig['disclaimer']}")
    return "\n".join(lines)


def inline_buttons(sig_id: str) -> list:
    """Tombol inline Telegram (callback_data maks 64 byte)."""
    return [[
        {"text": "📋 Detail", "callback_data": f"sig:detail:{sig_id}"},
        {"text": "🧮 Hitung Lot", "callback_data": f"sig:lot:{sig_id}"},
    ], [
        {"text": "🔀 Skenario", "callback_data": f"sig:scenario:{sig_id}"},
        {"text": "🔄 Refresh", "callback_data": f"sig:refresh:{sig_id}"},
    ]]
