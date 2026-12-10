"""Autopilot PAPER-ONLY untuk trading bot Telegram.

Aturan (sesuai keputusan user, modal $10, Binance SPOT):
- HANYA paper trading. Tidak ada order uang asli di sini.
  Live tetap terkunci di execution.is_live_enabled() dan tidak
  pernah dipanggil dari file ini.
- Modal $10, dipakai penuh per trade (spot, min notional ~$10).
  TP 0.7% (+$0.07), SL 0.5% (-$0.05), RR ~1:1.5.
- Max 3 trade/hari, max 1 posisi terbuka, max rugi harian 2% ($0.20).
  Kalau batas kena, autopilot berhenti buka posisi hari itu.
- Spot TIDAK BISA short: autopilot hanya ambil LONG. Sinyal SHORT
  dilewati (dicatat di log). Tombol manual ✅ di Telegram tetap boleh
  mencatat paper SHORT sebagai simulasi saja.
- Scan tiap 15 menit (paralel, 5 pair), monitor posisi tiap 60 detik.
- State di autopilot_state.json (enabled default OFF, chat_id, posisi
  terbuka, counter harian). Counter reset tiap 00:00 WIB (hari user),
  BUKAN UTC — reset UTC jam 07:00 WIB pernah menghapus rugi pagi itu
  dari counter (6 Des 2026: 2x SL SOL 05:35+06:02 WIB total -$0,27,
  lalu autopilot buka posisi baru 07:19 WIB karena counter ke-reset).

Dipakai dua cara:
  1. Dari poll_bot.py: run_loop(notify) di thread terpisah.
     notify(text, buttons=None) dikirim dari poll_bot (tg.call).
  2. Dari CLI: python autopilot.py --once [--dry-run] | --monitor-once | --status
     --dry-run hanya scan + laporkan, tidak buka posisi / kirim pesan.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from dataclasses import replace as dc_replace

sys.path.insert(0, os.path.dirname(__file__))

import requests
import yaml

from execution import _load_paper, _save_paper, record_paper_trade
from fundamental import check as fundamental_check
from signal import build_plan
from ta import analyse

BASE = os.path.dirname(__file__)
STATE_PATH = os.path.join(BASE, "autopilot_state.json")
VISION = "https://data-api.binance.vision/api/v3"
API_BINANCE = "https://api.binance.com/api/v3"

_LOCK = threading.Lock()

# Hari trading dihitung WIB (UTC+7, tanpa DST), bukan UTC.
WIB = timezone(timedelta(hours=7))

# Exit SL bisa lewat dari harga SL karena monitor cek tiap 60 dtk
# (6 Des 2026: risk tercatat $0,1117/$0,1123, rugi nyata
# $0,1379/$0,1306). Cadangan risiko trade baru dikali buffer ini
# saat dicek terhadap batas rugi harian.
SLIPPAGE_BUFFER = 1.25


# ---------------------------------------------------------------- state

def default_state() -> dict:
    return {
        "enabled": False,
        "chat_id": 5549247124,  # dari log poller: chat user yang /start
        "open_position": None,
        "trades_today": 0,
        "day": datetime.now(WIB).strftime("%Y-%m-%d"),
        "daily_pnl_usd": 0.0,
        "last_scan_utc": None,
        "last_scan_summary": None,
    }


def load_state() -> dict:
    with _LOCK:
        try:
            with open(STATE_PATH) as f:
                st = json.load(f)
            base = default_state()
            base.update(st)
            return base
        except Exception:
            return default_state()


def save_state(st: dict) -> None:
    with _LOCK:
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f, indent=2)
        os.replace(tmp, STATE_PATH)


def load_config() -> dict:
    with open(os.path.join(BASE, "config.yaml")) as f:
        return yaml.safe_load(f)


def _today() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d")


def reset_if_new_day(st: dict) -> dict:
    if st.get("day") != _today():
        st["day"] = _today()
        st["trades_today"] = 0
        st["daily_pnl_usd"] = 0.0
    return st


def max_daily_loss_usd(config: dict) -> float:
    ap = (config.get("autopilot") or {})
    pct = ap.get("max_daily_loss_pct", 0.02)
    return round(config.get("capital_usd", 10.0) * pct, 2)


def daily_loss_guard_blocks(st: dict, config: dict,
                            new_risk_usd: float = 0.0) -> bool:
    """True kalau posisi baru tidak boleh dibuka karena batas rugi harian.

    Bukan cuma PnL terealisasi yang dicek: risiko trade baru (x buffer
    slippage) ikut dicadangkan. Tanpa ini, PnL -$0,14 masih lolos lalu
    trade berikutnya yang SL menembus batas -$0,20 (kejadian 6 Des 2026).
    """
    worst = st.get("daily_pnl_usd", 0.0) - new_risk_usd * SLIPPAGE_BUFFER
    return worst < -max_daily_loss_usd(config)


# ---------------------------------------------------------------- analysis

def analyse_raw(symbol: str, timeframe: str, config: dict):
    """(ta, plan, fund) mentah. Plan sudah disesuaikan ke ukuran spot $10."""
    symbol = symbol.upper()
    if "/" not in symbol:
        symbol += "/USDT"
    ta = analyse(symbol, timeframe)
    plan = build_plan(
        ta,
        capital_usd=config.get("capital_usd", 10.0),
        risk_per_trade=config.get("risk_per_trade", 0.01),
        tp_pct=config.get("tp_pct", 0.007),
        sl_pct=config.get("sl_pct", 0.005),
    )
    fund = fundamental_check(symbol, plan.verdict)
    if fund["block"] and plan.verdict != "WAIT":
        plan.verdict = "WAIT"
    # Spot sizing: pakai penuh modal $10 per trade (bukan qty berbasis
    # risiko ala futures yang notionalnya bisa > modal). Qty = modal/entry.
    if plan.verdict != "WAIT" and config.get("market_type", "spot") == "spot":
        qty_spot = config.get("capital_usd", 10.0) / plan.entry
        risk_spot = qty_spot * abs(plan.entry - plan.sl)
        plan = dc_replace(plan, qty=round(qty_spot, 6),
                          risk_usd=round(risk_spot, 4))
    return ta, plan, fund


def scan_all(config: dict, timeframe: str | None = None):
    """Scan 5 pair paralel. Return list dict {symbol, ta, plan, fund}."""
    tf = timeframe or config.get("default_timeframe", "15m")

    def _one(sym):
        try:
            ta, plan, fund = analyse_raw(sym, tf, config)
            return {"symbol": sym, "ta": ta, "plan": plan, "fund": fund,
                    "error": None}
        except Exception as e:  # noqa: BLE001 - satu pair gagal, lainnya jalan
            return {"symbol": sym, "ta": None, "plan": None, "fund": None,
                    "error": str(e)}

    with ThreadPoolExecutor(max_workers=5) as ex:
        return list(ex.map(_one, config["pairs"]))


def get_price(symbol: str) -> float:
    """Harga terakhir via Binance Vision REST (publik, tanpa key)."""
    sym = symbol.replace("/", "")
    for base in (VISION, API_BINANCE):
        try:
            r = requests.get(f"{base}/ticker/price",
                             params={"symbol": sym}, timeout=10)
            r.raise_for_status()
            return float(r.json()["price"])
        except Exception:
            continue
    raise RuntimeError(f"Gagal ambil harga {symbol}")


# ---------------------------------------------------------------- positions

def _update_trade(time_utc: str, updates: dict) -> None:
    trades = _load_paper()
    for t in trades:
        if t.get("time_utc") == time_utc:
            t.update(updates)
            break
    _save_paper(trades)


def open_paper_position(plan, config: dict, st: dict, source: str,
                        notify=None) -> dict | None:
    """Buka posisi paper (dipakai autopilot & tombol ✅). Return posisi atau None."""
    st = reset_if_new_day(st)
    if st.get("open_position"):
        return None
    if st.get("trades_today", 0) >= config.get("max_trades_per_day", 3):
        return None
    if daily_loss_guard_blocks(st, config, plan.risk_usd):
        return None
    rec = record_paper_trade(plan, config, note=f"paper — {source}, no real money")
    pos = {
        "symbol": plan.symbol, "verdict": plan.verdict,
        "entry": plan.entry, "tp": plan.tp, "sl": plan.sl,
        "qty": plan.qty, "risk_usd": plan.risk_usd,
        "opened_utc": rec["time_utc"], "trade_time_utc": rec["time_utc"],
        "source": source,
    }
    _update_trade(rec["time_utc"], {"status": "open", "source": source,
                                     "result": None, "pnl_usd": 0.0})
    st["open_position"] = pos
    st["trades_today"] = st.get("trades_today", 0) + 1
    save_state(st)
    return pos


def close_paper_position(st: dict, exit_price: float, result: str,
                         notify=None) -> dict | None:
    """Tutup posisi paper terbuka. Return dict hasil atau None."""
    pos = st.get("open_position")
    if not pos:
        return None
    qty = pos["qty"]
    if pos["verdict"] == "LONG":
        pnl = (exit_price - pos["entry"]) * qty
    else:
        pnl = (pos["entry"] - exit_price) * qty
    pnl = round(pnl, 4)
    st = reset_if_new_day(st)
    st["daily_pnl_usd"] = round(st.get("daily_pnl_usd", 0.0) + pnl, 4)
    st["open_position"] = None
    _update_trade(pos["trade_time_utc"], {
        "status": "closed", "result": result,
        "exit_price": round(exit_price, 6), "pnl_usd": pnl,
        "closed_utc": datetime.now(timezone.utc).isoformat(),
    })
    save_state(st)
    out = {"symbol": pos["symbol"], "verdict": pos["verdict"],
           "entry": pos["entry"], "exit_price": round(exit_price, 6),
           "pnl_usd": pnl, "result": result}
    return out


def check_position(price: float, pos: dict) -> str | None:
    """'tp_hit' / 'sl_hit' / None berdasarkan harga saat ini."""
    if pos["verdict"] == "LONG":
        if price >= pos["tp"]:
            return "tp_hit"
        if price <= pos["sl"]:
            return "sl_hit"
    else:  # SHORT (hanya dari tombol manual, simulasi)
        if price <= pos["tp"]:
            return "tp_hit"
        if price >= pos["sl"]:
            return "sl_hit"
    return None


def monitor_once(st: dict, notify=None) -> dict | None:
    """Cek 1x posisi terbuka terhadap harga live. Return hasil close atau None."""
    pos = st.get("open_position")
    if not pos:
        return None
    try:
        price = get_price(pos["symbol"])
    except Exception as e:  # noqa: BLE001 - harga gagal dibaca, coba lagi nanti
        print(f"[autopilot] harga {pos['symbol']} gagal: {e}", flush=True)
        return None
    hit = check_position(price, pos)
    if not hit:
        return None
    out = close_paper_position(st, price, hit, notify=notify)
    if out and notify:
        emoji = "✅" if hit == "tp_hit" else "🛑"
        verb = "kena TP" if hit == "tp_hit" else "kena SL"
        notify(f"{emoji} Posisi {out['symbol']} {out['verdict']} {verb}!\n"
               f"Entry ${out['entry']:,.4f} → keluar ${out['exit_price']:,.4f}\n"
               f"Hasil sinyal tercatat: ${out['pnl_usd']:+.4f} (sinyal saja, eksekusi modal menyusul)")
    return out


# ---------------------------------------------------------------- scan cycle

def scan_once(config: dict, st: dict, dry_run: bool = False,
              notify=None) -> dict:
    """Satu siklus scan. Kalau auto ON dan kondisi lolos, buka posisi LONG.

    Return ringkasan: {results, opened, skipped_reasons}.
    """
    st = reset_if_new_day(st)
    results = scan_all(config)
    opened = None
    skipped = []
    summary_lines = []
    for r in results:
        if r["error"]:
            summary_lines.append(f"{r['symbol']}: gagal ({r['error']})")
            continue
        plan = r["plan"]
        summary_lines.append(
            f"{r['symbol']}: {plan.verdict} score {r['ta']['score']}/5 "
            f"RSI {r['ta']['rsi14']} harga ${r['ta']['price']:,.4f}")
        if plan.verdict == "WAIT":
            continue
        if plan.verdict == "SHORT":
            skipped.append(f"{r['symbol']}: SHORT dilewati (spot tidak bisa short)")
            continue
        if r["fund"]["block"]:
            skipped.append(f"{r['symbol']}: BLOCK fundamental "
                           f"({'; '.join(r['fund']['block_reasons'])})")
            continue
        # LONG yang lolos — hanya diambil kalau auto ON dan bukan dry-run
        if dry_run:
            skipped.append(f"{r['symbol']}: LONG (dry-run, tidak dibuka)")
            continue
        if not st.get("enabled"):
            skipped.append(f"{r['symbol']}: LONG tapi auto OFF")
            continue
        if st.get("open_position"):
            skipped.append(f"{r['symbol']}: sudah ada posisi terbuka")
            continue
        if st.get("trades_today", 0) >= config.get("max_trades_per_day", 3):
            skipped.append(f"{r['symbol']}: limit {config.get('max_trades_per_day', 3)} trade/hari kena")
            continue
        if daily_loss_guard_blocks(st, config, plan.risk_usd):
            skipped.append(f"{r['symbol']}: stop rugi harian kena / risiko "
                           f"trade baru menembus batas "
                           f"(PnL hari ini ${st['daily_pnl_usd']:+.2f}, "
                           f"risiko ${plan.risk_usd:.2f})")
            continue
        pos = open_paper_position(plan, config, st, source="auto", notify=notify)
        if pos:
            opened = pos
            if notify:
                notify(
                    f"🤖 Signal Crypto Real-time: LONG {pos['symbol']}\n"
                    f"Entry ${pos['entry']:,.4f} | TP ${pos['tp']:,.4f} (+{plan.tp_pct}%) | "
                    f"SL ${pos['sl']:,.4f} (-{plan.sl_pct}%)\n"
                    f"Qty {pos['qty']} | untung max ~${pos['qty'] * (pos['tp'] - pos['entry']):+.4f} | "
                    f"rugi max ~${pos['qty'] * (pos['entry'] - pos['sl']):+.4f}\n"
                    f"Trade ke-{st['trades_today']} hari ini (max 3).",
                    buttons=[[{"text": "🔒 Tutup posisi", "callback_data": "close:pos"},
                              {"text": "⏸️ Auto OFF", "callback_data": "auto:off"}]],
                )
            break  # max 1 posisi: ambil sinyal pertama yang lolos saja
    st["last_scan_utc"] = datetime.now(timezone.utc).isoformat()
    st["last_scan_summary"] = summary_lines
    save_state(st)
    return {"results": results, "opened": opened, "skipped": skipped,
            "summary": summary_lines}


def run_loop(notify) -> None:
    """Loop autopilot di thread poller: monitor tiap 60 dtk, scan tiap 15 mnt."""
    from datetime import timedelta
    config = load_config()
    interval = ((config.get("autopilot") or {}).get("scan_interval_minutes", 15))
    st = load_state()
    print(f"[autopilot] loop jalan, auto={'ON' if st.get('enabled') else 'OFF'}, "
          f"scan tiap {interval} mnt", flush=True)
    next_scan = None
    if st.get("enabled"):
        next_scan = datetime.now(timezone.utc)  # scan langsung saat start
    while True:
        try:
            st = load_state()
            st = reset_if_new_day(st)
            save_state(st)
            monitor_once(st, notify=notify)
            st = load_state()
            if st.get("enabled"):
                now = datetime.now(timezone.utc)
                if next_scan is None:
                    next_scan = now
                if now >= next_scan:
                    print("[autopilot] scan 15 menit…", flush=True)
                    scan_once(load_config(), st, notify=notify)
                    next_scan = now + timedelta(minutes=interval)
            else:
                next_scan = None
        except Exception:  # noqa: BLE001 - loop jangan mati karena 1 error
            import traceback
            traceback.print_exc()
        time.sleep(60)


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description="Autopilot paper-only (tanpa uang asli)")
    ap.add_argument("--once", action="store_true", help="satu kali scan")
    ap.add_argument("--dry-run", action="store_true", help="scan saja, jangan buka posisi")
    ap.add_argument("--monitor-once", action="store_true", help="cek posisi 1x")
    ap.add_argument("--status", action="store_true", help="tampilkan state autopilot")
    args = ap.parse_args()
    config = load_config()
    st = load_state()
    if args.status:
        print(json.dumps(st, indent=2, ensure_ascii=False))
        print(f"Modal ${config.get('capital_usd')} | paper={config.get('paper_trading')} | "
              f"max rugi harian ${max_daily_loss_usd(config):.2f}")
        return
    if args.monitor_once:
        out = monitor_once(st)
        print(json.dumps({"closed": out}, indent=2, default=str))
        return
    if args.once:
        res = scan_once(config, st, dry_run=args.dry_run)
        for line in res["summary"]:
            print(" -", line)
        for s in res["skipped"]:
            print(" ~", s)
        print("Dibuka:", json.dumps(res["opened"], indent=2, default=str))
        return
    ap.print_help()


if __name__ == "__main__":
    main()
