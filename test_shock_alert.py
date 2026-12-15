"""Unit test Alert Shock — ambang, dedup/cooldown, headline, format pesan.

Jalankan:  python3 test_shock_alert.py
Tes logika murni tanpa network; dua tes live memakai data nyata
(Binance Vision + rss2json) dan di-SKIP bila network gagal.

Contoh dari brief (harus lolos):
- BTC -9,6% / 24 jam (terendah $52.200, harga $53.914) -> alert DOWN 24h.
- Gerakan 1 jam -2% dan 24 jam -5% -> tidak alert (di bawah ambang).
- Alert DOWN -8% lalu -9% dalam 6 jam -> diam (cooldown, belum +3%).
- Alert DOWN -8% lalu -11,5% dalam 6 jam -> SATU follow-up, lalu diam.
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import shock_alert as sa

PASSED = []
FAILED = []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ok: {name}")
    else:
        FAILED.append(name)
        print(f"  GAGAL: {name} {extra}")


def moves(price, m1h, m24h):
    """Gerakan contoh: harga sekarang + persen 1 jam / 24 jam."""
    return {
        "price": price,
        "move_1h": m1h,
        "move_24h": m24h,
        "price_1h_ago": price / (1 + m1h / 100.0),
        "price_24h_ago": price / (1 + m24h / 100.0),
    }


def entry(direction, move, hours_ago, followups=0):
    return {
        "direction": direction,
        "move_pct": move,
        "alerted_at": (datetime.now(timezone.utc)
                       - timedelta(hours=hours_ago)).isoformat(),
        "followups": followups,
    }


TA_WAIT = {"verdict": "WAIT", "score": -2, "rsi": 22.0}

# --- 1. Ambang pemicu --------------------------------------------------------
print("[1] evaluate_moves — ambang 1h >= 4% atau 24h >= 8%")
r = sa.evaluate_moves("BTC/USDT", moves(53914.0, -2.0, -9.6), TA_WAIT)
check("BTC -9,6% 24h -> alert", r is not None and r["alert"] is True)
check("BTC window 24h (lebih besar)", r["window"] == "24h", str(r.get("window")))
check("BTC direction DOWN", r["direction"] == "DOWN")
check("BTC dir_word TURUN", r["dir_word"] == "TURUN")
check("BTC price_before = harga 24 jam lalu",
      abs(r["price_before"] - 53914.0 / (1 - 0.096)) < 1.0, str(r.get("price_before")))

r = sa.evaluate_moves("ETH/USDT", moves(1600.0, -4.5, -6.0), TA_WAIT)
check("ETH -4,5% 1h -> alert", r["alert"] is True)
check("ETH window 1h", r["window"] == "1h")

r = sa.evaluate_moves("SOL/USDT", moves(70.0, 5.0, 9.0), TA_WAIT)
check("SOL +5% 1h +9% 24h -> alert UP", r["alert"] is True and r["direction"] == "UP")
check("SOL window 24h (9% > 5%)", r["window"] == "24h")

r = sa.evaluate_moves("BNB/USDT", moves(540.0, -2.0, -5.0), TA_WAIT)
check("BNB -2% 1h / -5% 24h -> tidak alert",
      r["alert"] is False and r["reason"] == "di bawah ambang")

r = sa.evaluate_moves("XRP/USDT", moves(0.90, 3.9, 7.9), TA_WAIT)
check("XRP 3,9% / 7,9% (tepat di bawah ambang) -> tidak alert",
      r["alert"] is False)

r = sa.evaluate_moves("BTC/USDT", moves(60000.0, 4.0, 0.0), TA_WAIT)
check("tepat 4,0% 1h -> alert (ambang inklusif)", r["alert"] is True)
r = sa.evaluate_moves("BTC/USDT", moves(60000.0, 0.0, -8.0), TA_WAIT)
check("tepat -8,0% 24h -> alert (ambang inklusif)", r["alert"] is True)
r = sa.evaluate_moves("BTC/USDT", None)
check("moves kosong -> None", r is None)

# --- 2. Dedup / cooldown -----------------------------------------------------
print("[2] should_alert — cooldown 6 jam + follow-up +3%")
ok, why = sa.should_alert(None, "DOWN", -9.6)
check("belum pernah -> boleh", ok is True and why == "baru")
ok, why = sa.should_alert(entry("DOWN", -8.0, 1), "DOWN", -9.0)
check("DOWN -8% lalu -9% (1 jam) -> diam", ok is False and why == "cooldown")
ok, why = sa.should_alert(entry("DOWN", -8.0, 1), "DOWN", -11.5)
check("DOWN -8% lalu -11,5% (1 jam) -> SATU follow-up",
      ok is True and why == "lanjutan +3%")
ok, why = sa.should_alert(entry("DOWN", -8.0, 1, followups=1), "DOWN", -14.5)
check("follow-up sudah dipakai -> diam walau -14,5%",
      ok is False and why == "cooldown")
ok, why = sa.should_alert(entry("DOWN", -8.0, 1), "DOWN", -11.0)
check("tepat -11,0% (= -8 -3) -> follow-up", ok is True)
ok, why = sa.should_alert(entry("DOWN", -8.0, 1), "DOWN", -10.9)
check("-10,9% (kurang dari +3%) -> diam", ok is False)
ok, why = sa.should_alert(entry("DOWN", -8.0, 7), "DOWN", -8.5)
check("cooldown 6 jam habis -> boleh lagi", ok is True and why == "cooldown habis")
ok, why = sa.should_alert(entry("DOWN", -8.0, 1), "UP", 5.0)
check("arah berbalik DOWN -> UP -> boleh", ok is True and why == "arah berbalik")
ok, why = sa.should_alert({"direction": "DOWN", "alerted_at": "rusak"}, "DOWN", -9.0)
check("state rusak -> boleh (tidak macet)", ok is True)

# --- 3. Headline matching ----------------------------------------------------
print("[3] match_headlines — kata kunci, maks 2, terbaru dulu")
items = [
    {"title": "Bitcoin falls below $54,000 for first time in 27 months",
     "source": "CoinDesk", "link": "https://x/1", "pubDate": ""},
    {"title": "NSA warns on post-quantum cryptography risks",
     "source": "Google News · Bitcoin", "link": "https://x/2", "pubDate": ""},
    {"title": "Local football club wins derby",
     "source": "Google News · Bitcoin", "link": "https://x/3", "pubDate": ""},
    {"title": "Gold hits record high as dollar weakens",
     "source": "Google News · Forex & Emas", "link": "https://x/4", "pubDate": ""},
    {"title": "Over $500 million in longs liquidated in 30 minutes",
     "source": "CoinDesk", "link": "https://x/5", "pubDate": ""},
]
m = sa.match_headlines(items, "BTC/USDT")
check("BTC: 2 headline cocok (maks 2)", len(m) == 2, str(len(m)))
check("BTC: headline pertama soal Bitcoin", "Bitcoin" in m[0]["title"])
check("BTC: headline bola TIDAK ikut", all("football" not in h["title"].lower() for h in m))
m = sa.match_headlines(items, "XAU/USD")
check("XAU: NSA (generik) + headline emas cocok",
      len(m) == 2 and any("Gold" in h["title"] for h in m), str(m))
m = sa.match_headlines(items, "ETH/USDT")
check("ETH: NSA + liquidated cocok (generik)",
      len(m) == 2 and any("NSA" in h["title"] for h in m), str(m))
check("tidak ada yang cocok -> []",
      sa.match_headlines([{"title": "Local football club wins derby",
                           "source": "s", "link": "l"}], "BTC/USDT") == [])
check("items kosong -> []", sa.match_headlines([], "BTC/USDT") == [])
check("items None -> []", sa.match_headlines(None, "BTC/USDT") == [])

# --- 4. Format pesan ---------------------------------------------------------
print("[4] format_alert_text — jujur, tanpa TP/SL")
r = sa.evaluate_moves("BTC/USDT", moves(53914.0, -4.2, -9.6), TA_WAIT,
                      [{"title": "Bitcoin falls below $54,000",
                        "source": "CoinDesk", "link": "https://x/1"}])
t = r["text"]
check("header ALERT SHOCK + TURUN",
      "🚨 ALERT SHOCK — BTC/USDT TURUN -9.6% (24h)" in t, t.split("\n")[0])
check("harga + harga 24 jam lalu",
      "Harga: $53,914.00" in t and "$59,639.38" in t, t.split("\n")[1])
check("gerakan 1 jam + 24 jam",
      "Gerakan 1 jam: -4.2%" in t and "24 jam: -9.6%" in t)
check("TA WAIT + RSI + skor", "TA: WAIT · RSI 22 · skor -2/5" in t)
check("headline konteks", "Bitcoin falls below $54,000 — CoinDesk" in t)
check("BUKAN sinyal entry + BUKAN jaminan profit",
      "BUKAN sinyal entry" in t and "BUKAN jaminan profit" in t)
check("tidak memicu trade", "tidak memicu trade" in t)
check("tidak ada TP/SL", "TP:" not in t and "SL:" not in t)
check("link riwayat", "https://www.enigmacircletrade.web.id/alerts" in t)

r2 = sa.evaluate_moves("ETH/USDT", moves(1600.0, -4.5, -6.0), None, [])
check("tanpa TA -> 'TA: belum tersedia'",
      "TA: belum tersedia saat ini — WAIT" in r2["text"])
check("tanpa headline -> penyebab belum diketahui",
      "penyebab guncangan belum diketahui" in r2["text"])

r3 = sa.evaluate_moves("XRP/USDT", moves(0.90, 0.0, 8.5), TA_WAIT)
check("XRP harga 4 desimal", "$0.9000" in r3["text"], r3["text"].split("\n")[1])

# --- 5. Payload riwayat ------------------------------------------------------
print("[5] history payload — source shock, tanpa entry/TP/SL")
h = r["history"]
check("history source shock", h["source"] == "shock")
check("history symbol BTC/USDT", h["symbol"] == "BTC/USDT")
check("history direction SELL (DOWN)", h["direction"] == "SELL")
check("history entry/tp/sl/rr null",
      h["entry"] is None and h["tp"] is None and h["sl"] is None and h["rr"] is None)
check("history score = skor TA", h["score"] == -2)
sh = h["shock"]
check("shock movePct1h -4,2", sh["movePct1h"] == -4.2)
check("shock movePct24h -9,6", sh["movePct24h"] == -9.6)
check("shock window 24h", sh["window"] == "24h")
check("shock direction DOWN", sh["direction"] == "DOWN")
check("shock price 53914", sh["price"] == 53914.0)
check("shock rsi 22", sh["rsi"] == 22.0)
check("shock taVerdict WAIT", sh["taVerdict"] == "WAIT")
check("shock causeKnown True", sh["causeKnown"] is True)
check("shock headlines 1 item", len(sh["headlines"]) == 1)
r_up = sa.evaluate_moves("SOL/USDT", moves(70.0, 5.0, 9.0), TA_WAIT)
check("UP -> history direction BUY", r_up["history"]["direction"] == "BUY")

# --- 6. check_and_alert dengan mock (tanpa network/Telegram) ----------------
print("[6] check_and_alert — mock fetchers + state sementara")
tmpdir = tempfile.mkdtemp()
orig_state = sa.STATE_FILE
sa.STATE_FILE = os.path.join(tmpdir, "shock_state.json")
orig_fetch = sa.fetch_moves
orig_news = sa.fetch_headlines
orig_ta = sa.ta_read
try:
    fake_moves = {
        "BTC/USDT": moves(53914.0, -4.2, -9.6),
        "ETH/USDT": moves(1600.0, -1.0, -2.0),
        "SOL/USDT": moves(70.0, 0.5, 1.0),
        "XRP/USDT": moves(0.90, 0.0, 0.5),
        "BNB/USDT": moves(540.0, -0.5, -1.0),
        "XAU/USD": moves(3690.0, 0.3, 0.8),
    }
    sa.fetch_moves = lambda sym: fake_moves.get(sym)
    sa.fetch_headlines = lambda: [
        {"title": "Bitcoin falls below $54,000", "source": "CoinDesk",
         "link": "https://x/1", "pubDate": ""}]
    sa.ta_read = lambda sym: TA_WAIT
    sent_texts = []
    pushed = []
    out = sa.check_and_alert(lambda t: sent_texts.append(t),
                             lambda p: pushed.append(p))
    check("mock: BTC terkirim", out.get("sent") == ["BTC/USDT"], str(out))
    check("mock: 1 pesan Telegram", len(sent_texts) == 1)
    check("mock: pesan berisi ALERT SHOCK",
          sent_texts and "ALERT SHOCK — BTC/USDT TURUN" in sent_texts[0])
    check("mock: 1 history push", len(pushed) == 1 and pushed[0]["source"] == "shock")
    st = sa.load_shock_state()
    check("mock: state BTC tersimpan",
          st["alerted"].get("BTC/USDT", {}).get("direction") == "DOWN")
    check("mock: state followups 0",
          st["alerted"].get("BTC/USDT", {}).get("followups") == 0)
    # Scan kedua langsung: cooldown -> diam.
    sent_texts.clear()
    out = sa.check_and_alert(lambda t: sent_texts.append(t),
                             lambda p: pushed.append(p))
    check("mock: scan ke-2 diam (cooldown)",
          out.get("sent") == [] and sent_texts == [], str(out))
    # Gerakan meluas +3%: follow-up sekali.
    fake_moves["BTC/USDT"] = moves(52000.0, -3.0, -13.0)
    out = sa.check_and_alert(lambda t: sent_texts.append(t),
                             lambda p: pushed.append(p))
    check("mock: -13% (meluas +3,4%) -> follow-up",
          out.get("sent") == ["BTC/USDT"], str(out))
    st = sa.load_shock_state()
    check("mock: state followups 1",
          st["alerted"].get("BTC/USDT", {}).get("followups") == 1)
    # Scan ketiga: follow-up sudah dipakai -> diam.
    sent_texts.clear()
    out = sa.check_and_alert(lambda t: sent_texts.append(t),
                             lambda p: pushed.append(p))
    check("mock: scan ke-3 diam (follow-up habis)", out.get("sent") == [])
    # Arah berbalik: boleh lagi.
    fake_moves["BTC/USDT"] = moves(58000.0, 4.5, -2.0)
    out = sa.check_and_alert(lambda t: sent_texts.append(t),
                             lambda p: pushed.append(p))
    check("mock: berbalik NAIK +4,5% 1h -> alert lagi",
          out.get("sent") == ["BTC/USDT"], str(out))
    check("mock: pesan NAIK",
          sent_texts and "NAIK +4.5% (1h)" in sent_texts[0])
finally:
    sa.fetch_moves = orig_fetch
    sa.fetch_headlines = orig_news
    sa.ta_read = orig_ta
    sa.STATE_FILE = orig_state

# --- 7. check_and_alert tidak pernah crash -----------------------------------
print("[7] check_and_alert — gagal fetch -> skip, tidak raise")
sa.fetch_moves = lambda sym: (_ for _ in ()).throw(RuntimeError("network down"))
try:
    out = sa.check_and_alert(lambda t: (_ for _ in ()).throw(AssertionError("tidak boleh kirim")),
                             lambda p: (_ for _ in ()).throw(AssertionError("tidak boleh push")))
    check("fetch gagal semua -> sent []", out.get("sent") == [], str(out))
finally:
    sa.fetch_moves = orig_fetch

# --- 8. Live dry-run: BTC nyata (TANPA kirim) -------------------------------
print("[8] live dry-run BTC (data nyata, TIDAK kirim Telegram)")
try:
    m = sa.fetch_crypto_moves("BTC/USDT")
    check("live: BTC moves terbaca", m is not None and m["price"] > 0, str(m))
    if m:
        print(f"      live BTC: harga ${m['price']:,.2f}  1h {m['move_1h']:+.2f}%  "
              f"24h {m['move_24h']:+.2f}%")
        r = sa.evaluate_moves("BTC/USDT", m, TA_WAIT)
        expect = abs(m["move_1h"]) >= sa.MOVE_1H_PCT or abs(m["move_24h"]) >= sa.MOVE_24H_PCT
        check("live: alert konsisten dengan ambang",
              r is not None and r["alert"] == expect,
              f"alert={r and r['alert']} expect={expect}")
        if r and r["alert"]:
            check("live: BTC masih guncang (window/direction terisi)",
                  r["window"] in ("1h", "24h") and r["direction"] in ("UP", "DOWN"))
except Exception as e:
    print(f"  SKIP (live gagal): {e!r}")

# --- 9. Live: headline nyata -------------------------------------------------
print("[9] live: headline rss2json (data nyata)")
try:
    items = sa.fetch_headlines()
    check("live: headline terbaca", isinstance(items, list) and len(items) > 0,
          f"{len(items)} item")
    if items:
        print(f"      headline terbaru: {items[0]['title'][:100]} — {items[0]['source']}")
        m = sa.match_headlines(items, "BTC/USDT")
        check("live: match BTC <= 2 item", len(m) <= 2, str(len(m)))
        check("live: match hanya judul berk kata kunci",
              all(any(k in h["title"].lower()
                      for k in ["bitcoin", "btc", "etf", "fed", "rate", "liquidat",
                                "crash", "surge", "record", "quantum", "nsa",
                                "plunge", "rally", "selloff", "sell-off", "crypto"])
                  for h in m))
except Exception as e:
    print(f"  SKIP (live gagal): {e!r}")

# --- 10. Live: XAU nyata ------------------------------------------------------
print("[10] live: XAU via Yahoo (data nyata)")
try:
    m = sa.fetch_xau_moves()
    if m is None:
        print("  SKIP (XAU tidak ada data — mungkin akhir pekan)")
    else:
        check("live: XAU moves terbaca", m["price"] > 0, str(m))
        print(f"      live XAU: harga ${m['price']:,.2f}  1h {m['move_1h']:+.2f}%  "
              f"24h {m['move_24h']:+.2f}%")
        r = sa.evaluate_moves("XAU/USD", m, TA_WAIT)
        expect = abs(m["move_1h"]) >= sa.MOVE_1H_PCT or abs(m["move_24h"]) >= sa.MOVE_24H_PCT
        check("live: XAU alert konsisten dengan ambang",
              r is not None and r["alert"] == expect)
except Exception as e:
    print(f"  SKIP (live gagal): {e!r}")

print()
print(f"HASIL: {len(PASSED)} lolos, {len(FAILED)} gagal")
if FAILED:
    print("GAGAL:", ", ".join(FAILED))
    sys.exit(1)
print("SEMUA TES LOLOS")
