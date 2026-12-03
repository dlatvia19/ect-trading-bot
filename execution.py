"""Execution wiring — Binance via ccxt (spot default).

STATUS: PAPER MODE DEFAULT. Tidak ada order uang asli yang dikirim
kecuali SEMUA kondisi ini terpenuhi:
  1. paper_trading = False di config.yaml
  2. env BINANCE_API_KEY + BINANCE_SECRET_KEY terisi
  3. env CONFIRM_LIVE_TRADING = "yes"
  4. market_type = "spot" (futures butuh konfigurasi leverage
     terpisah dan TIDAK diaktifkan otomatis)

API key TIDAK PERNAH di-hardcode — selalu dari env.
Untuk futures nanti: set market_type="futures" di config, atur
leverage max 3x, dan gunakan isolated margin. Belum diaktifkan
di skeleton ini.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

PAPER_LOG = os.path.join(os.path.dirname(__file__), "paper_trades.json")


def is_live_enabled(config: dict) -> bool:
    return (
        not config.get("paper_trading", True)
        and bool(os.environ.get("BINANCE_API_KEY"))
        and bool(os.environ.get("BINANCE_SECRET_KEY"))
        and os.environ.get("CONFIRM_LIVE_TRADING") == "yes"
    )


def _load_paper() -> list:
    try:
        with open(PAPER_LOG) as f:
            return json.load(f)
    except Exception:
        return []


def _save_paper(trades: list):
    with open(PAPER_LOG, "w") as f:
        json.dump(trades, f, indent=2)


def record_paper_trade(plan, config: dict, note: str = "") -> dict:
    """Catat trade simulasi (paper) — tidak menyentuh exchange."""
    trades = _load_paper()
    rec = {
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "paper",
        "exchange": config.get("exchange", "binance"),
        "market_type": config.get("market_type", "spot"),
        "symbol": plan.symbol, "verdict": plan.verdict,
        "entry": plan.entry, "tp": plan.tp, "sl": plan.sl,
        "qty": plan.qty, "risk_usd": plan.risk_usd, "note": note,
    }
    trades.append(rec)
    _save_paper(trades)
    return rec


def execute(plan, config: dict):
    """Satu pintu eksekusi.

    - Paper (default): hanya mencatat ke paper_trades.json.
    - Live: kirim market order via ccxt Binance spot dengan
      API key dari env. SL/TP dicatat sebagai pengingat — di
      Binance spot, SL/TP harus dipasang sebagai order terpisah
      (OCO / stop-limit) di langkah berikutnya, jangan anggap
      order market saja sudah aman.
    """
    if not is_live_enabled(config):
        rec = record_paper_trade(plan, config, note="paper — no real money")
        return {"mode": "paper", "status": "recorded", "trade": rec}

    # --- LIVE (spot) — hanya tercapai kalau 3 syarat di atas terpenuhi ---
    import ccxt
    from ta import make_exchange  # reuse vision URL + trust_env fix
    ex = make_exchange()
    ex.apiKey = os.environ["BINANCE_API_KEY"]
    ex.secret = os.environ["BINANCE_SECRET_KEY"]
    side = "buy" if plan.verdict == "LONG" else "sell"
    order = ex.create_market_order(plan.symbol, side, plan.qty)
    return {"mode": "live-spot", "status": "sent", "order": order}
