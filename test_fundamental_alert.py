"""Unit test Alert Fundamental — logika kejutan/arahan + dry-run pipeline.

Jalankan:  python3 test_fundamental_alert.py
Tes logika murni tanpa network; dua tes live memakai data nyata
(FF XML minggu ini + FRED API) dan di-SKIP bila network gagal.

Contoh dari brief (harus lolos):
- NFP actual 150K vs fc 92K -> USD KUAT -> SELL EUR/USD, BUY USD/JPY.
- Claims actual 250K vs fc 220K -> USD LEMAH -> BUY EUR/USD, SELL USD/JPY.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fundamental_alert as fa

PASSED = []
FAILED = []


def check(name, cond, extra=""):
    if cond:
        PASSED.append(name)
        print(f"  ok: {name}")
    else:
        FAILED.append(name)
        print(f"  GAGAL: {name} {extra}")


def ev(title, forecast, previous="-", release_wib=None):
    return {"title": title, "forecast": forecast, "previous": previous,
            "release_wib": release_wib}


# --- 1. parse_number -------------------------------------------------------
print("[1] parse_number")
check("92K -> 92", fa.parse_number("92K") == 92.0)
check("220K -> 220", fa.parse_number("220K") == 220.0)
check("3.0% -> 3.0", fa.parse_number("3.0%") == 3.0)
check("-0.2% -> -0.2", fa.parse_number("-0.2%") == -0.2)
check("0.3% -> 0.3", fa.parse_number("0.3%") == 0.3)
check("4.1% -> 4.1", fa.parse_number("4.1%") == 4.1)
check("1,234 -> 1234", fa.parse_number("1,234") == 1234.0)
check("kosong -> None", fa.parse_number("") is None)
check("None -> None", fa.parse_number(None) is None)

# --- 2. parse_ff_datetime: XML UTC -> WIB ----------------------------------
print("[2] parse_ff_datetime (XML = UTC, bukan ET)")
nfp = fa.parse_ff_datetime("12-04-2026", "1:30pm")
check("NFP 1:30pm UTC = 20:30 WIB 4 Des",
      nfp is not None and (nfp.hour, nfp.minute) == (20, 30)
      and (nfp.day, nfp.month) == (4, 12), str(nfp))
adp = fa.parse_ff_datetime("12-02-2026", "1:15pm")
check("ADP 1:15pm UTC = 20:15 WIB 2 Des",
      adp is not None and (adp.hour, adp.minute) == (20, 15), str(adp))
ism = fa.parse_ff_datetime("12-01-2026", "3:00pm")
check("ISM 3:00pm UTC = 22:00 WIB 1 Des",
      ism is not None and (ism.hour, ism.minute) == (22, 0), str(ism))
check("All Day -> None", fa.parse_ff_datetime("12-04-2026", "All Day") is None)
check("jam kosong -> None", fa.parse_ff_datetime("12-04-2026", "") is None)

# --- 3. Konversi actual dari level FRED ------------------------------------
print("[3] _actual_from_observations")
payems = [("2026-10-01", 159293.0), ("2026-09-01", 159128.0)]
a, d = fa._actual_from_observations(fa.EVENT_MAP["Non-Farm Employment Change"], payems)
check("PAYEMS Oct-Sep = 165K (cocok dgn prev FF 165K)", a == 165.0 and d == "2026-10-01", f"{a} {d}")
adp_obs = [("2026-11-01", 133028000.0), ("2026-10-01", 132952000.0)]
a, d = fa._actual_from_observations(fa.EVENT_MAP["ADP Non-Farm Employment Change"], adp_obs)
check("ADP Nov-Okt = 76K", a == 76.0 and d == "2026-11-01", f"{a} {d}")
a, d = fa._actual_from_observations(fa.EVENT_MAP["Unemployment Rate"],
                                   [("2026-10-01", 4.1), ("2026-09-01", 4.2)])
check("UNRATE direct 4.1", a == 4.1 and d == "2026-10-01", f"{a} {d}")
a, d = fa._actual_from_observations(fa.EVENT_MAP["Unemployment Claims"],
                                   [("2026-11-21", 189000.0), ("2026-11-14", 202000.0)])
check("ICSA 189000 -> 189K", a == 189.0 and d == "2026-11-21", f"{a} {d}")
cpi_obs = [("2026-10-01", 337.476), ("2026-09-01", 336.298)]
a, _ = fa._actual_from_observations(fa.EVENT_MAP["CPI m/m"], cpi_obs)
check("CPI MoM ~0.35%", abs(a - 0.3503) < 0.01, str(a))
yoy_obs = [("2026-10-01", 337.476)] + [("2026-09-01", 336.298)] * 11 + [("2025-10-01", 328.0)]
a, _ = fa._actual_from_observations(fa.EVENT_MAP["CPI y/y"], yoy_obs)
check("CPI YoY ~2.89%", abs(a - 2.889) < 0.01, str(a))
gdp_obs = [("2026-07-01", 33056.203), ("2026-04-01", 32000.0)]
a, _ = fa._actual_from_observations(fa.EVENT_MAP["Advance GDP q/q"], gdp_obs)
check("GDP QoQ ann ~13.9%", abs(a - 13.89) < 0.1, str(a))
a, _ = fa._actual_from_observations(fa.EVENT_MAP["CPI y/y"], cpi_obs)
check("YoY data kurang -> (None, None)", a is None, str(a))
check("ISM tidak ada di EVENT_MAP (NAPM dihapus FRED)",
      "ISM Manufacturing PMI" not in fa.EVENT_MAP)

# --- 4. Kejutan + arah (contoh brief) ---------------------------------------
print("[4] evaluate_with_actual — contoh brief")
r = fa.evaluate_with_actual(ev("Non-Farm Employment Change", "92K", "165K"), 150.0)
check("NFP 150 vs 92 -> alert", r is not None and r["alert"] is True)
check("NFP surprise +58K", r["surprise"] == 58.0, str(r.get("surprise")))
check("NFP USD KUAT", r["usd_bias"] == "KUAT")
sigs = {s["symbol"]: s["direction"] for s in r["signals"]}
check("NFP -> SELL EUR/USD", sigs.get("EUR/USD") == "SELL", str(sigs))
check("NFP -> SELL GBP/USD", sigs.get("GBP/USD") == "SELL")
check("NFP -> BUY USD/JPY", sigs.get("USD/JPY") == "BUY")
check("NFP -> SELL XAU/USD", sigs.get("XAU/USD") == "SELL")
check("NFP history source fundamental", r["history"]["source"] == "fundamental")
check("NFP history symbol USD", r["history"]["symbol"] == "USD")
check("NFP history direction BUY (USD kuat)", r["history"]["direction"] == "BUY")

r = fa.evaluate_with_actual(ev("Unemployment Claims", "220K", "189K"), 250.0)
check("Claims 250 vs 220 -> alert", r is not None and r["alert"] is True)
check("Claims surprise +30K", r["surprise"] == 30.0, str(r.get("surprise")))
check("Claims USD LEMAH (klaim naik = USD lemah)", r["usd_bias"] == "LEMAH")
sigs = {s["symbol"]: s["direction"] for s in r["signals"]}
check("Claims -> BUY EUR/USD", sigs.get("EUR/USD") == "BUY", str(sigs))
check("Claims -> BUY GBP/USD", sigs.get("GBP/USD") == "BUY")
check("Claims -> SELL USD/JPY", sigs.get("USD/JPY") == "SELL")
check("Claims -> BUY XAU/USD", sigs.get("XAU/USD") == "BUY")
check("Claims history direction SELL (USD lemah)", r["history"]["direction"] == "SELL")

r = fa.evaluate_with_actual(ev("Unemployment Rate", "4.1%", "4.1%"), 4.3)
check("UNRATE 4.3 vs 4.1 -> LEMAH", r["usd_bias"] == "LEMAH" and r["alert"] is True)
r = fa.evaluate_with_actual(ev("Unemployment Rate", "4.1%", "4.1%"), 3.9)
check("UNRATE 3.9 vs 4.1 -> KUAT", r["usd_bias"] == "KUAT" and r["alert"] is True)

# --- 5. Ambang --------------------------------------------------------------
print("[5] ambang minimal")
r = fa.evaluate_with_actual(ev("Non-Farm Employment Change", "92K"), 112.0)
check("NFP +20K < 30 -> tidak alert", r["alert"] is False and r["reason"] == "di bawah ambang")
r = fa.evaluate_with_actual(ev("CPI y/y", "3.0%"), 3.1)
check("CPI +0.1pp < 0.2 -> tidak alert", r["alert"] is False)
r = fa.evaluate_with_actual(ev("CPI y/y", "3.0%"), 3.3)
check("CPI +0.3pp >= 0.2 -> alert", r["alert"] is True)
r = fa.evaluate_with_actual(ev("Unemployment Rate", "4.1%"), 4.1)
check("UNRATE sama persis -> tidak alert", r["alert"] is False)
r = fa.evaluate_with_actual(ev("Non-Farm Employment Change", ""), 150.0)
check("tanpa forecast -> tidak alert", r["alert"] is False and r["reason"] == "tanpa forecast")
check("event tak dikenal -> None",
      fa.evaluate_with_actual(ev("ISM Manufacturing PMI", "55.0"), 56.0) is None)

# --- 6. Format pesan ---------------------------------------------------------
print("[6] format_alert_text")
r = fa.evaluate_with_actual(ev("Non-Farm Employment Change", "92K", "165K"), 150.0)
t = r["text"]
check("header ALERT FUNDAMENTAL", "⚡ ALERT FUNDAMENTAL — Non-Farm Employment Change" in t)
check("Actual/Forecast/Previous", "Actual: 150K" in t and "Forecast: 92K" in t and "Previous: 165K" in t)
check("kejutan + arah", "Kejutan: +58K — USD KUAT" in t)
check("4 sinyal pair", all(x in t for x in
      ["EUR/USD 🔴 SELL", "GBP/USD 🔴 SELL", "USD/JPY 🟢 BUY", "XAU/USD 🔴 SELL"]))
check("peringatan volatil + paper + bukan jaminan profit",
      "volatil, spread melebar" in t and "Sinyal paper" in t and "bukan jaminan profit" in t)
check("tidak ada klaim TP/SL", "TP:" not in t and "SL:" not in t)

# --- 7. Dry-run live: ADP nyata (FF XML + FRED) — TANPA kirim ---------------
print("[7] dry-run live ADP (data nyata, TIDAK kirim Telegram)")
try:
    events = fa.fetch_ff_calendar()
    adp_ev = next(e for e in events if e["title"] == "ADP Non-Farm Employment Change")
    check("ADP ada di XML minggu ini", True)
    check("ADP fc 80K prev 86K", adp_ev["forecast"] == "80K" and adp_ev["previous"] == "86K",
          f"{adp_ev['forecast']}/{adp_ev['previous']}")
    key = fa.read_fred_api_key()
    check("kunci FRED terbaca (panjang 32, nilai TIDAK ditampilkan)", len(key) == 32)
    res = fa.evaluate_event(adp_ev, key)
    check("ADP live: actual 76K dari FRED",
          res is not None and res.get("actual") == 76.0, str(res and res.get("actual")))
    check("ADP live: surprise -4K", res is not None and res.get("surprise") == -4.0,
          str(res and res.get("surprise")))
    check("ADP live: di bawah ambang 30K -> tidak alert",
          res is not None and res.get("alert") is False and res.get("reason") == "di bawah ambang",
          str(res and res.get("reason")))
    check("ADP live: obs_date Nov 2026", res is not None and res.get("obs_date") == "2026-11-01",
          str(res and res.get("obs_date")))
except Exception as e:
    print(f"  SKIP (live gagal): {e!r}")

# --- 8. Claims hari ini: FRED belum update ----------------------------------
print("[8] live: claims 3 Des — FRED belum update (data basi ditolak)")
try:
    events = fa.fetch_ff_calendar()
    cl_ev = next(e for e in events if e["title"] == "Unemployment Claims")
    key = fa.read_fred_api_key()
    res = fa.evaluate_event(cl_ev, key)
    check("Claims live: FRED belum update -> tidak alert",
          res is not None and res.get("alert") is False and res.get("reason") == "FRED belum update",
          str(res and res.get("reason")))
except Exception as e:
    print(f"  SKIP (live gagal): {e!r}")

# --- 9. Tanpa kunci -> skip aman ---------------------------------------------
print("[9] tanpa FRED_API_KEY -> skip, tidak crash")
_orig = fa.read_fred_api_key
fa.read_fred_api_key = lambda: ""
try:
    out = fa.check_and_alert(lambda t: (_ for _ in ()).throw(AssertionError("tidak boleh kirim")),
                             lambda p: (_ for _ in ()).throw(AssertionError("tidak boleh push")))
    check("check_and_alert skipped no_key", out.get("skipped") == "no_key", str(out))
finally:
    fa.read_fred_api_key = _orig

# --- 10. FF XML minggu ini: NFP Jumat ----------------------------------------
print("[10] FF XML minggu ini")
try:
    events = fa.fetch_ff_calendar()
    check("107 event di XML", len(events) == 107, str(len(events)))
    nfp_ev = next(e for e in events if e["title"] == "Non-Farm Employment Change")
    check("NFP fc 92K prev 165K", nfp_ev["forecast"] == "92K" and nfp_ev["previous"] == "165K")
    check("NFP rilis 20:30 WIB 4 Des",
          nfp_ev["release_wib"] is not None and (nfp_ev["release_wib"].hour, nfp_ev["release_wib"].minute) == (20, 30),
          str(nfp_ev["release_wib"]))
    check("tidak ada field actual di XML (0 kemunculan)",
          all("actual" not in e for e in events))
except Exception as e:
    print(f"  SKIP (live gagal): {e!r}")

print()
print(f"HASIL: {len(PASSED)} lolos, {len(FAILED)} gagal")
if FAILED:
    print("GAGAL:", ", ".join(FAILED))
    sys.exit(1)
print("SEMUA TES LOLOS")
