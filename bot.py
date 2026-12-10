"""Telegram bot — python-telegram-bot v20+ (async).

Commands:
  /start   — sapaan + daftar perintah
  /analisa <SYMBOL> [TF]  — contoh: /analisa BTC/USDT 15m
  /sinyal  — scan 5 pair watchlist di TF default (15m)
  /paper   — 5 paper trade terakhir
  /status  — mode paper/live, exchange, watchlist

Token HANYA dari env TELEGRAM_BOT_TOKEN.
Kalau token tidak ada, file ini tetap bisa di-import dan
CLI (main.py) tetap jalan — bot.py tidak meledak.
"""
from __future__ import annotations

import os

import yaml

try:
    from telegram import Update
    from telegram.ext import Application, CommandHandler, ContextTypes
    _TG_AVAILABLE = True
except Exception:
    _TG_AVAILABLE = False

from fundamental import check as fundamental_check
from signal import build_plan, plan_to_dict
from ta import analyse

BASE = os.path.dirname(__file__)


def load_config() -> dict:
    with open(os.path.join(BASE, "config.yaml")) as f:
        return yaml.safe_load(f)


def format_analysis(ta: dict, plan, fund: dict) -> str:
    verdict_emoji = {"LONG": "🟢 LONG", "SHORT": "🔴 SHORT", "WAIT": "⏸️ WAIT"}.get(plan.verdict, plan.verdict)
    lines = [
        f"📊 *{ta['symbol']}* ({ta['timeframe']}) — ${ta['price']:,.4f}",
        f"Trend: EMA9 {ta['ema9']:,.2f} / EMA21 {ta['ema21']:,.2f} / EMA50 {ta['ema50']:,.2f}",
        f"RSI 14: {ta['rsi14']} | MACD hist: {ta['macd_hist']} | ATR: {ta['atr14']:.4f} ({ta['atr_pct']}%)",
        f"Support: ${ta['support']:,.4f} | Resistance: ${ta['resistance']:,.4f}",
        f"Score TA: {ta['score']}/5",
        "",
        f"Fundamental bias: {fund['bias']:+d}/2" + ("  ⛔ BLOCK" if fund["block"] else ""),
    ]
    if fund.get("funding_rate") is not None:
        lines.append(f"Funding: {fund['funding_rate']*100:.4f}%")
    if fund.get("fear_greed_value") is not None:
        lines.append(f"Fear & Greed: {fund['fear_greed_value']} ({fund['fear_greed_label']})")
    for b in fund.get("block_reasons", []):
        lines.append(f"⛔ {b}")
    lines += ["", f"Verdict: *{verdict_emoji}*"]
    for r in ta["reasons"]:
        lines.append(f"• {r}")
    if plan.verdict != "WAIT":
        lines += [
            "",
            f"Entry: ${plan.entry:,.4f}",
            f"TP: ${plan.tp:,.4f} (+{plan.tp_pct}%) | SL: ${plan.sl:,.4f} (-{plan.sl_pct}%) | RR 1:{plan.rr}",
            f"Qty (risiko ${plan.risk_usd} dari modal ${plan.capital_usd:,.0f}): {plan.qty}",
        ]
    else:
        lines.append("")
        lines.append("Tidak ada setup yang memenuhi syarat — jangan paksa entry.")
    lines.append("")
    lines.append("⚠️ Sinyal bukan jaminan profit. Signal Real-time, eksekusi modal menyusul.")
    return "\n".join(lines)


def analyse_symbol(symbol: str, timeframe: str, config: dict) -> str:
    symbol = symbol.upper()
    if "/" not in symbol:
        symbol = symbol + "/USDT"
    ta = analyse(symbol, timeframe)
    plan = build_plan(
        ta,
        capital_usd=config.get("capital_usd", 1000.0),
        risk_per_trade=config.get("risk_per_trade", 0.01),
        tp_pct=config.get("tp_pct", 0.007),
        sl_pct=config.get("sl_pct", 0.005),
    )
    fund = fundamental_check(symbol, plan.verdict)
    if fund["block"] and plan.verdict != "WAIT":
        plan.verdict = "WAIT"
    return format_analysis(ta, plan, fund)


# --- Telegram handlers (hanya aktif kalau token + lib tersedia) ---

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Halo bro 👋 Bot analisa crypto (Signal Crypto — Harga & Analisa Real-time).\n\n"
        "/analisa BTC/USDT 15m — analisa 1 pair\n"
        "/sinyal — scan 5 pair watchlist\n"
        "/paper — hasil sinyal tercatat terakhir\n"
        "/status — mode & config\n\n"
        "⚠️ Sinyal bukan jaminan profit. Jangan pakai uang panas."
    )


async def cmd_analisa(update: Update, context: ContextTypes.DEFAULT_TYPE):
    config = load_config()
    args = context.args or []
    if not args:
        await update.message.reply_text("Pakai: /analisa BTC/USDT 15m")
        return
    symbol, tf = args[0], (args[1] if len(args) > 1 else config.get("default_timeframe", "15m"))
    await update.message.reply_text(f"⏳ Analisa {symbol.upper()} {tf}…")
    try:
        text = analyse_symbol(symbol, tf, config)
    except Exception as e:
        text = f"Gagal analisa {symbol}: {e}"
    await update.message.reply_text(text, parse_mode="Markdown")


async def cmd_sinyal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    config = load_config()
    tf = config.get("default_timeframe", "15m")
    await update.message.reply_text(f"⏳ Scan {len(config['pairs'])} pair @ {tf}…")
    out = []
    for symbol in config["pairs"]:
        try:
            out.append(analyse_symbol(symbol, tf, config))
        except Exception as e:
            out.append(f"📊 {symbol}: gagal ({e})")
    await update.message.reply_text("\n\n---\n\n".join(out), parse_mode="Markdown")


async def cmd_paper(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import json
    path = os.path.join(BASE, "paper_trades.json")
    try:
        with open(path) as f:
            trades = json.load(f)
    except Exception:
        trades = []
    if not trades:
        await update.message.reply_text("Belum ada hasil sinyal tercatat. Jalankan /analisa dulu.")
        return
    lines = [f"{t.get('time_utc','')[:19]} | {t['symbol']} {t['verdict']} @ ${t['entry']} TP ${t['tp']} SL ${t['sl']}"
             for t in trades[-5:]]
    await update.message.reply_text("📒 Hasil sinyal tercatat terakhir:\n" + "\n".join(lines))


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    config = load_config()
    await update.message.reply_text(
        f"Exchange: {config.get('exchange')} ({config.get('market_type')})\n"
        f"Mode: {'Signal Real-time (eksekusi modal menyusul)' if config.get('paper_trading', True) else 'LIVE — hati-hati!'}\n"
        f"Watchlist: {', '.join(config['pairs'])}\n"
        f"TF default: {config.get('default_timeframe')} | Modal: ${config.get('capital_usd'):,.0f} "
        f"| Risiko/trade: {config.get('risk_per_trade', 0.01)*100:.0f}% | Max {config.get('max_trades_per_day')}/hari"
    )


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        print("TELEGRAM_BOT_TOKEN tidak diset — bot Telegram tidak jalan, tapi CLI (main.py) tetap bisa dipakai.")
        return
    if not _TG_AVAILABLE:
        print("python-telegram-bot belum terinstall — jalankan: .venv/bin/pip install -r requirements.txt")
        return
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("analisa", cmd_analisa))
    app.add_handler(CommandHandler("sinyal", cmd_sinyal))
    app.add_handler(CommandHandler("paper", cmd_paper))
    app.add_handler(CommandHandler("status", cmd_status))
    print("Bot Telegram jalan (polling)… Ctrl+C untuk berhenti.")
    app.run_polling()


if __name__ == "__main__":
    main()
