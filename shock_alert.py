"""Alert SHOCK — guncangan harga besar (crypto + emas) + konteks berita.

Kenapa ada: agen-agen kita melihat harga tiap 5 detik, tapi TIDAK TAHU
kenapa harga bergerak besar — dan tidak ada alert khusus saat pasar
terguncang. Contoh pemicu: BTC jatuh di bawah $54.000 pada 3 Des 2026
(-9,6% / 24 jam, terendah intraday $52.200) karena peringatan NSA soal
kriptografi pasca-kuantum + ekspektasi kenaikan suku bunga The Fed +
arus keluar ETF $6,2 miliar di November + $500 jt long terlikuidasi.
Sistem TA sudah membaca RSI oversold dan tetap WAIT (benar — jangan
menangkap pisau jatuh), tapi tidak ada yang memberitahu member ADA
guncangan dan APA konteksnya.

Cara kerja:
- Harga: Binance Vision publik (data-api.binance.vision) untuk 5 pair
  crypto watchlist; Yahoo Finance (GC=F, via forex_data.py yang sudah
  ada) untuk XAU/USD. TIDAK ADA fetcher baru yang dikarang.
- Pemicu: gerakan 1 jam >= 4% ATAU gerakan 24 jam >= 8% (dua arah).
  Jendela yang dilaporkan = yang pergerakannya paling besar.
- Dedup/cooldown: maks 1 alert per simbol per arah per 6 jam, KECUALI
  gerakan meluas lagi >= 3% dari gerakan saat alert terakhir — maka
  SATU follow-up diizinkan. Setelah itu diam sampai cooldown habis.
  State di shock_state.json (file state, TIDAK PERNAH di-commit).
- Konteks berita: headline dari feed RSS yang SAMA dengan /api/news
  website (CoinDesk + Google News, via rss2json — tanpa key). Headline
  HANYA konteks — penyebab TIDAK PERNAH dikarang; bila tidak ada
  headline yang cocok, alert menyatakan penyebab belum diketahui.
- TA: tiap simbol yang terpicu dibacakan TA-nya (crypto: ta.analyse
  15m; XAU: forex_ta_engine v2). Bila TA gagal dibaca, alert jujur
  menulis "TA: belum tersedia" — skor TIDAK PERNAH dikarang.

ATURAN KEJUJURAN (non-negotiable):
- Alert shock BUKAN sinyal entry dan BUKAN jaminan profit — tertulis
  di setiap pesan.
- Shock TIDAK PERNAH memicu trade — entry tetap mengikuti aturan TA.
- Harga/headline/penyebab TIDAK PERNAH dikarang.

Dipanggil alerts.scan_and_alert tiap 15 menit. Best-effort: TIDAK PERNAH
raise — semua kegagalan network/API ditangkap dan dicatat.
"""

from __future__ import annotations

import json
import os
import re
import traceback
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = os.path.expanduser("~/workspace/trading-bot")
STATE_FILE = os.path.join(BASE, "shock_state.json")
WIB = timezone(timedelta(hours=7))
SITE_URL = "https://www.enigmacircletrade.web.id"

CRYPTO_SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "BNB/USDT"]
XAU_SYMBOL = "XAU/USD"
ALL_SYMBOLS = CRYPTO_SYMBOLS + [XAU_SYMBOL]

# Ambang pemicu (persen, nilai absolut, dua arah).
MOVE_1H_PCT = 4.0
MOVE_24H_PCT = 8.0
# Cooldown per simbol per arah + aturan follow-up.
COOLDOWN_HOURS = 6
EXTENSION_PCT = 3.0

VISION = "https://data-api.binance.vision/api/v3"
RSS2JSON = "https://api.rss2json.com/v1/api.json"

# Feed RSS yang SAMA dengan /api/news website (lihat app/api/news/route.ts).
NEWS_FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Google News · Bitcoin",
     "https://news.google.com/rss/search?q=bitcoin&hl=en-US&gl=US&ceid=US:en"),
    ("Google News · Forex & Emas",
     "https://news.google.com/rss/search?q=forex%20gold%20dollar&hl=en-US&gl=US&ceid=US:en"),
]

# Kata kunci pencocokan headline — per simbol + generik (pasar).
_GENERIC_KEYWORDS = [
    "etf", "fed", "rate", "liquidat", "crash", "surge", "record",
    "quantum", "nsa", "crash", "plunge", "rally", "selloff", "sell-off",
]
_SYMBOL_KEYWORDS = {
    "BTC/USDT": ["bitcoin", "btc"],
    "ETH/USDT": ["ethereum", "eth"],
    "SOL/USDT": ["solana", "sol"],
    "XRP/USDT": ["xrp", "ripple"],
    "BNB/USDT": ["bnb", "binance"],
    "XAU/USD": ["gold", "emas", "xau", "dollar"],
}


# ---------------------------------------------------------------------------
# Harga
# ---------------------------------------------------------------------------

def _get_json(url: str, timeout: int = 15):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def fetch_crypto_moves(symbol: str):
    """Gerakan 1 jam + 24 jam satu pair crypto dari Binance Vision.
    24 jam dari endpoint ticker/24hr (openPrice = harga 24 jam lalu);
    1 jam dari close candle 1h terakhir yang sudah tutup.
    Return dict atau None bila gagal."""
    try:
        ccxt_symbol = symbol.replace("/", "")
        ticker = _get_json(f"{VISION}/ticker/24hr?symbol={ccxt_symbol}")
        last = float(ticker["lastPrice"])
        price_24h = float(ticker["openPrice"])
        klines = _get_json(
            f"{VISION}/klines?symbol={ccxt_symbol}&interval=1h&limit=2")
        if not isinstance(klines, list) or len(klines) < 2:
            return None
        price_1h = float(klines[-2][4])  # close candle 1h yang sudah tutup
        if price_1h <= 0 or price_24h <= 0:
            return None
        return {
            "price": last,
            "move_1h": (last / price_1h - 1.0) * 100.0,
            "move_24h": (last / price_24h - 1.0) * 100.0,
            "price_1h_ago": price_1h,
            "price_24h_ago": price_24h,
        }
    except Exception as e:  # noqa: BLE001
        print(f"[shock] harga {symbol} gagal: {e}", flush=True)
        return None


def fetch_xau_moves():
    """Gerakan 1 jam + 24 jam XAU/USD dari Yahoo GC=F (proxy emas yang
    sama dengan forex_data.py). Return dict atau None bila gagal."""
    try:
        from forex_data import fetch_forex_ohlcv
        df = fetch_forex_ohlcv(XAU_SYMBOL, "1h", limit=30)
        if df is None or len(df) < 26:
            return None
        closes = [float(c) for c in df["close"].tolist()]
        last = closes[-1]
        price_1h = closes[-2]
        price_24h = closes[-25]
        if price_1h <= 0 or price_24h <= 0:
            return None
        return {
            "price": last,
            "move_1h": (last / price_1h - 1.0) * 100.0,
            "move_24h": (last / price_24h - 1.0) * 100.0,
            "price_1h_ago": price_1h,
            "price_24h_ago": price_24h,
        }
    except Exception as e:  # noqa: BLE001
        print(f"[shock] harga {XAU_SYMBOL} gagal: {e}", flush=True)
        return None


def fetch_moves(symbol: str):
    if symbol == XAU_SYMBOL:
        return fetch_xau_moves()
    return fetch_crypto_moves(symbol)


# ---------------------------------------------------------------------------
# TA (bacaan jujur — None bila gagal, skor tidak pernah dikarang)
# ---------------------------------------------------------------------------

def ta_read(symbol: str):
    """{'verdict': 'LONG'|'SHORT'|'WAIT', 'score': int|None,
    'rsi': float|None} atau None bila TA tidak bisa dibaca."""
    try:
        if symbol == XAU_SYMBOL:
            from forex_ta_engine import analyse_symbol_forex_v2
            _txt, ta, _plan = analyse_symbol_forex_v2(symbol, "15m")
            return {
                "verdict": str(ta.get("verdict") or "WAIT"),
                "score": ta.get("score"),
                "rsi": ta.get("rsi14"),
            }
        from ta import analyse
        r = analyse(symbol, "15m")
        return {
            "verdict": str(r.get("verdict") or "WAIT"),
            "score": r.get("score"),
            "rsi": r.get("rsi14"),
        }
    except Exception as e:  # noqa: BLE001
        print(f"[shock] TA {symbol} gagal: {e}", flush=True)
        return None


# ---------------------------------------------------------------------------
# Berita (konteks saja — tidak pernah mengarang penyebab)
# ---------------------------------------------------------------------------

def fetch_headlines():
    """Semua headline terbaru dari feed RSS website (via rss2json).
    Return list {title, link, source, pubDate} terbaru dulu; [] bila
    semua feed gagal."""
    items = []
    for source, rss in NEWS_FEEDS:
        try:
            q = urllib.parse.urlencode({"rss_url": rss})
            payload = _get_json(f"{RSS2JSON}?{q}", timeout=10)
            if payload.get("status") != "ok":
                continue
            for it in payload.get("items", []) or []:
                title = it.get("title")
                link = it.get("link")
                if not isinstance(title, str) or not isinstance(link, str):
                    continue
                items.append({
                    "title": title.strip(),
                    "link": link.strip(),
                    "source": source,
                    "pubDate": it.get("pubDate") or "",
                })
        except Exception as e:  # noqa: BLE001
            print(f"[shock] feed {source} gagal: {e}", flush=True)
    # Terbaru dulu; yang tanpa tanggal tetap di akhir (urutan feed).
    def _ts(it):
        try:
            return datetime.strptime(it["pubDate"][:25],
                                     "%a, %d %b %Y %H:%M:%S").timestamp()
        except Exception:
            return 0.0
    items.sort(key=_ts, reverse=True)
    seen = set()
    out = []
    for it in items:
        if it["link"] in seen:
            continue
        seen.add(it["link"])
        out.append(it)
    return out


def match_headlines(items, symbol: str, limit: int = 2):
    """Headline yang judulnya mengandung kata kunci simbol / pasar.
    Maks `limit`, terbaru dulu. [] bila tidak ada yang cocok — pemanggil
    harus menulis penyebab belum diketahui, BUKAN menebak."""
    keywords = list(_SYMBOL_KEYWORDS.get(symbol, [])) + _GENERIC_KEYWORDS
    matched = []
    for it in items or []:
        title = (it.get("title") or "").lower()
        if any(k in title for k in keywords):
            matched.append({
                "title": it["title"],
                "source": it.get("source") or "",
                "link": it.get("link") or "",
            })
        if len(matched) >= limit:
            break
    return matched


# ---------------------------------------------------------------------------
# Logika pemicu + dedup (murni, tanpa network — dipakai unit test)
# ---------------------------------------------------------------------------

def evaluate_moves(symbol: str, moves: dict, ta=None, headlines=None):
    """Gerakan harga -> dict hasil (alert True/False + pesan + payload
    riwayat) atau None bila moves kosong. Jendela yang dilaporkan adalah
    yang pergerakannya paling besar di antara yang melewati ambang."""
    if not moves:
        return None
    cands = []
    if abs(moves["move_1h"]) >= MOVE_1H_PCT:
        cands.append(("1h", moves["move_1h"]))
    if abs(moves["move_24h"]) >= MOVE_24H_PCT:
        cands.append(("24h", moves["move_24h"]))
    if not cands:
        return {
            "alert": False, "reason": "di bawah ambang", "symbol": symbol,
            "move_1h": moves["move_1h"], "move_24h": moves["move_24h"],
        }
    window, move = max(cands, key=lambda c: abs(c[1]))
    direction = "DOWN" if move < 0 else "UP"
    return _build_result(symbol, moves, window, move, direction, ta,
                         headlines or [])


def should_alert(entry, direction: str, move_pct: float, now=None):
    """Aturan cooldown (murni): entry = state alert terakhir simbol itu
    (atau None). Return (boleh_alert, alasan).
    - Belum pernah -> boleh.
    - Arah berbalik -> boleh (guncangan baru).
    - Cooldown 6 jam habis -> boleh.
    - Dalam cooldown + gerakan meluas >= 3% + belum ada follow-up -> boleh
      (SATU follow-up). Setelah itu diam sampai cooldown habis."""
    now = now or datetime.now(timezone.utc)
    if not entry:
        return True, "baru"
    if entry.get("direction") != direction:
        return True, "arah berbalik"
    try:
        alerted_at = datetime.fromisoformat(entry["alerted_at"])
    except Exception:
        return True, "state rusak"
    if (now - alerted_at) >= timedelta(hours=COOLDOWN_HOURS):
        return True, "cooldown habis"
    prev_move = entry.get("move_pct")
    if (entry.get("followups", 0) == 0 and isinstance(prev_move, (int, float))
            and abs(move_pct) >= abs(prev_move) + EXTENSION_PCT):
        return True, "lanjutan +3%"
    return False, "cooldown"


# ---------------------------------------------------------------------------
# Format pesan + payload riwayat
# ---------------------------------------------------------------------------

def _fmt_price(symbol: str, v: float) -> str:
    if symbol == "XRP/USDT":
        return f"${v:,.4f}"
    return f"${v:,.2f}"


def _fmt_move(v: float) -> str:
    return f"{v:+.1f}%"


def _build_result(symbol, moves, window, move, direction, ta, headlines):
    dir_word = "TURUN" if direction == "DOWN" else "NAIK"
    price_before = (moves["price_1h_ago"] if window == "1h"
                    else moves["price_24h_ago"])
    ta_verdict = (ta or {}).get("verdict") if ta else None
    rsi = (ta or {}).get("rsi") if ta else None
    score = (ta or {}).get("score") if ta else None
    result = {
        "alert": True,
        "symbol": symbol,
        "window": window,
        "move": move,
        "direction": direction,
        "dir_word": dir_word,
        "price": moves["price"],
        "price_before": price_before,
        "move_1h": moves["move_1h"],
        "move_24h": moves["move_24h"],
        "moves": moves,
        "ta_verdict": ta_verdict,
        "rsi": rsi,
        "score": score,
        "headlines": headlines,
        "cause_known": len(headlines) > 0,
    }
    result["text"] = format_alert_text(result)
    result["history"] = {
        "source": "shock",
        "symbol": symbol,
        "direction": "SELL" if direction == "DOWN" else "BUY",
        "score": score,
        "entry": None,
        "tp": None,
        "sl": None,
        "rr": None,
        "note": (f"Guncangan {dir_word} {_fmt_move(move)} ({window}) — "
                 "BUKAN sinyal entry, bukan jaminan profit. "
                 "Shock tidak memicu trade; entry tetap mengikuti aturan TA."),
        "shock": {
            "movePct1h": round(moves["move_1h"], 2),
            "movePct24h": round(moves["move_24h"], 2),
            "window": window,
            "direction": direction,
            "price": moves["price"],
            "priceBefore": price_before,
            "rsi": rsi,
            "taVerdict": ta_verdict,
            "headlines": headlines,
            "causeKnown": len(headlines) > 0,
        },
    }
    return result


def format_alert_text(r: dict) -> str:
    """Satu pesan lengkap, dikirim sekali — TIDAK PERNAH diedit sesudahnya.
    Gaya sama seperti alert fundamental: judul + angka + konteks, lalu
    peringatan jujur. TIDAK ADA TP/SL — ini bukan sinyal entry."""
    lines = [
        f"🚨 ALERT SHOCK — {r['symbol']} {r['dir_word']} "
        f"{_fmt_move(r['move'])} ({r['window']})",
        f"Harga: {_fmt_price(r['symbol'], r['price'])} "
        f"({_fmt_price(r['symbol'], r['price_before'])} "
        f"{r['window']} lalu)",
        f"Gerakan 1 jam: {_fmt_move(r['move_1h'])}  ·  "
        f"24 jam: {_fmt_move(r['move_24h'])}",
    ]
    if r.get("ta_verdict"):
        ta_line = f"TA: {r['ta_verdict']}"
        if r.get("rsi") is not None:
            ta_line += f" · RSI {r['rsi']:.0f}"
        if r.get("score") is not None:
            ta_line += f" · skor {r['score']}/5"
        ta_line += " — jangan kejar harga"
        lines.append(ta_line)
    else:
        lines.append("TA: belum tersedia saat ini — WAIT")
    lines.append("")
    if r.get("headlines"):
        lines.append("Konteks berita:")
        for h in r["headlines"]:
            lines.append(f"• {h['title']} — {h['source']}")
    else:
        lines.append("Konteks berita: belum ada headline yang cocok — "
                     "penyebab guncangan belum diketahui.")
    lines += [
        "",
        "⚠️ Ini BUKAN sinyal entry dan BUKAN jaminan profit. "
        "Shock tidak memicu trade — entry tetap mengikuti aturan TA. "
        f"Riwayat: {SITE_URL}/alerts",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# State (dedup + cooldown)
# ---------------------------------------------------------------------------

def _load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _save_json_atomic(path, data):
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def load_shock_state():
    st = _load_json(STATE_FILE, {})
    if not isinstance(st, dict):
        return {}
    st.setdefault("alerted", {})
    return st


def save_shock_state(st):
    try:
        _save_json_atomic(STATE_FILE, st)
    except Exception:
        traceback.print_exc()


# ---------------------------------------------------------------------------
# Entry point dari alerts.scan_and_alert (tiap 15 menit)
# ---------------------------------------------------------------------------

def check_and_alert(send_all, push_history, now=None):
    """Cek 5 crypto + XAU: gerakan 1 jam >= 4% atau 24 jam >= 8% ->
    alert sekali (cooldown 6 jam per simbol per arah, +1 follow-up bila
    gerakan meluas >= 3%). Headline diambil HANYA bila ada yang terpicu.
    Best-effort: TIDAK PERNAH raise. Return ringkasan untuk log."""
    try:
        now_utc = now or datetime.now(timezone.utc)
        state = load_shock_state()
        triggered = []
        for sym in ALL_SYMBOLS:
            try:
                moves = fetch_moves(sym)
            except Exception as e:  # noqa: BLE001
                print(f"[shock] {sym} fetch gagal: {e}", flush=True)
                continue
            if not moves:
                continue
            result = evaluate_moves(sym, moves)
            if not result or not result.get("alert"):
                if result:
                    print(f"[shock] {sym}: {result.get('reason')} "
                          f"(1h {moves['move_1h']:+.1f}% / "
                          f"24h {moves['move_24h']:+.1f}%)", flush=True)
                continue
            entry = state["alerted"].get(sym) or {}
            ok, reason = should_alert(entry, result["direction"],
                                      result["move"], now_utc)
            if not ok:
                print(f"[shock] {sym} {result['dir_word']} "
                      f"{result['move']:+.1f}%: {reason}", flush=True)
                continue
            triggered.append((sym, result, reason))
        if not triggered:
            return {"sent": []}
        # Berita hanya diambil bila ada yang terpicu (hemat request).
        try:
            items = fetch_headlines()
        except Exception:
            items = []
        sent = []
        for sym, result, reason in triggered:
            ta = ta_read(sym)
            headlines = match_headlines(items, sym)
            result = _build_result(sym, result["moves"], result["window"],
                                   result["move"], result["direction"],
                                   ta, headlines)
            entry = state["alerted"].get(sym) or {}
            is_followup = reason == "lanjutan +3%"
            try:
                send_all(result["text"])
            except Exception:
                traceback.print_exc()
                continue
            state["alerted"][sym] = {
                "direction": result["direction"],
                "move_pct": result["move"],
                "window": result["window"],
                "alerted_at": now_utc.isoformat(),
                "followups": (entry.get("followups", 0) + 1
                              if is_followup else 0),
            }
            save_shock_state(state)
            sent.append(sym)
            print(f"[shock] {sym} {result['dir_word']} "
                  f"{result['move']:+.1f}% ({result['window']}) -> "
                  f"alert terkirim ({reason})", flush=True)
            try:
                push_history(result["history"])
            except Exception:
                traceback.print_exc()
        return {"sent": sent}
    except Exception:
        traceback.print_exc()
        return {"skipped": "error"}
