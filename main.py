"""CLI test — tanpa Telegram token, tanpa API key, tanpa uang asli.

Pakai:
  .venv/bin/python main.py --symbol BTC/USDT --timeframe 15m
  .venv/bin/python main.py --symbol ETH/USDT --timeframe 15m
  .venv/bin/python main.py --scan   # scan 5 pair watchlist
  .venv/bin/python main.py --symbol SOL/USDT --paper  # catat paper trade

Output: JSON lengkap + ringkasan manusia.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import yaml

sys.path.insert(0, os.path.dirname(__file__))

from bot import format_analysis, load_config
from execution import execute
from fundamental import check as fundamental_check
from signal import build_plan, plan_to_dict
from ta import analyse


def run_one(symbol: str, timeframe: str, config: dict, paper: bool = False) -> dict:
    ta = analyse(symbol, timeframe)
    plan = build_plan(
        ta,
        capital_usd=config.get("capital_usd", 1000.0),
        risk_per_trade=config.get("risk_per_trade", 0.01),
        tp_pct=config.get("tp_pct", 0.007),
        sl_pct=config.get("sl_pct", 0.005),
    )
    fund = fundamental_check(symbol, plan.verdict)
    blocked = bool(fund["block"])
    final_verdict = "WAIT" if (blocked and plan.verdict != "WAIT") else plan.verdict
    if blocked:
        plan.verdict = "WAIT"

    result = {
        "symbol": symbol, "timeframe": timeframe,
        "ta": ta, "plan": plan_to_dict(plan),
        "fundamental": fund,
        "final_verdict": final_verdict,
        "fundamental_blocked": blocked,
        "mode": "paper" if config.get("paper_trading", True) else "live-gated",
    }
    if paper and plan.verdict != "WAIT":
        result["paper_execution"] = execute(plan, config)
    return result


def main():
    ap = argparse.ArgumentParser(description="Crypto trading assistant — CLI (paper mode)")
    ap.add_argument("--symbol", default="BTC/USDT")
    ap.add_argument("--timeframe", default=None, help="default: dari config (15m)")
    ap.add_argument("--scan", action="store_true", help="scan 5 pair watchlist")
    ap.add_argument("--paper", action="store_true", help="catat paper trade kalau ada sinyal")
    ap.add_argument("--capital", type=float, default=None)
    args = ap.parse_args()

    config = load_config()
    if args.capital:
        config["capital_usd"] = args.capital
    tf = args.timeframe or config.get("default_timeframe", "15m")

    symbols = config["pairs"] if args.scan else [args.symbol]
    for symbol in symbols:
        try:
            res = run_one(symbol, tf, config, paper=args.paper)
        except Exception as e:
            print(f"❌ {symbol}: {e}")
            continue
        print(json.dumps(res, indent=2, default=str))
        print("\n--- RINGKASAN ---")
        from signal import build_plan as _bp  # noqa
        # Rebuild plan object for pretty print
        ta = res["ta"]
        plan = _bp(ta, capital_usd=config.get("capital_usd", 1000.0),
                   risk_per_trade=config.get("risk_per_trade", 0.01),
                   tp_pct=config.get("tp_pct", 0.007), sl_pct=config.get("sl_pct", 0.005))
        if res["fundamental_blocked"]:
            plan.verdict = "WAIT"
        print(format_analysis(ta, plan, res["fundamental"]))
        print("\n" + "=" * 60 + "\n")


if __name__ == "__main__":
    main()
