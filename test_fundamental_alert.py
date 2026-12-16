"""Unit test Alert Fundamental — logika kejutan/arahan + dry-run pipeline.

Jalankan:  python3 test_fundamental_alert.py
Tes logika murni tanpa network; tes live memakai data nyata
(FF XML minggu ini + FRED API) dan di-SKIP bila network gagal.
Bagian 11-12 memakai monkeypatch (tanpa network): event Low-impact
yang termapping tetap diproses, dan fallback cache kalender.

Contoh dari brief (harus lolos):
- NFP actual 150K vs fc 92K -> USD KUAT -> SELL EUR/USD, BUY USD/JPY.
- Claims actual 250K vs fc 220K -> USD LEMAH -> BUY EUR/USD, SELL USD/JPY.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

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
# Batas persis di ambang (bug live NFP 4 Des 2026): float 4.0-4.1 =
# -0.09999999999999964, harus tetap alert (pengangguran turun = USD KUAT).
r = fa.evaluate_with_actual(ev("Unemployment Rate", "4.1%"), 4.0)
check("UNRATE 4.0 vs 4.1 persis ambang -> alert KUAT",
      r["alert"] is True and r["usd_bias"] == "KUAT", str(r))
r = fa.evaluate_with_actual(ev("Unemployment Rate", "4.1%"), 4.2)
check("UNRATE 4.2 vs 4.1 persis ambang -> alert LEMAH",
      r["alert"] is True and r["usd_bias"] == "LEMAH", str(r))
r = fa.evaluate_with_actual(ev("CPI y/y", "3.0%"), 2.8)
check("CPI 2.8 vs 3.0 persis ambang -> alert LEMAH",
      r["alert"] is True and r["usd_bias"] == "LEMAH", str(r))
r = fa.evaluate_with_actual(ev("Non-Farm Employment Change", "92K"), 122.0)
check("NFP +30K persis ambang -> alert", r["alert"] is True, str(r))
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
check("peringatan volatil + signal real-time + bukan jaminan profit",
      "volatil, spread melebar" in t and "Signal Real-time" in t and "bukan jaminan profit" in t)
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
    check("XML minggu ini berisi puluhan event (jumlah berubah seiring minggu berjalan)",
          len(events) >= 50, str(len(events)))
    nfp_ev = next(e for e in events if e["title"] == "Non-Farm Employment Change")
    check("NFP fc 92K prev 165K", nfp_ev["forecast"] == "92K" and nfp_ev["previous"] == "165K")
    check("NFP rilis 20:30 WIB 4 Des",
          nfp_ev["release_wib"] is not None and (nfp_ev["release_wib"].hour, nfp_ev["release_wib"].minute) == (20, 30),
          str(nfp_ev["release_wib"]))
    check("tidak ada field actual di XML (0 kemunculan)",
          all("actual" not in e for e in events))
except Exception as e:
    print(f"  SKIP (live gagal): {e!r}")

# --- 11. Bug 1: event mapped ber-impact "Low" (ADP) TETAP diproses -------
print("[11] Low-impact mapped event (ADP) diproses + bisa alert (monkeypatch)")
import tempfile as _tf
_tmpd = _tf.mkdtemp(prefix="fund_test_")
_orig_fetch, _orig_fred = fa.fetch_ff_calendar, fa.fetch_fred_observations
_orig_key, _orig_state = fa.read_fred_api_key, fa.STATE_FILE
try:
    fa.STATE_FILE = os.path.join(_tmpd, "fundamental_state.json")
    fa.read_fred_api_key = lambda: "x" * 32
    now_wib = datetime.now(fa.WIB)
    rel = now_wib - timedelta(hours=1)
    adp_low = {"title": "ADP Non-Farm Employment Change", "country": "USD",
               "date": rel.strftime("%m-%d-%Y"), "time_raw": "1:15pm",
               "impact": "Low", "forecast": "80K", "previous": "86K",
               "release_wib": rel}
    fa.fetch_ff_calendar = lambda url=fa.FF_XML_URL: [adp_low]
    # actual 120K -> kejutan +40K >= ambang 30K (obs Nov, rilis hari ini)
    fa.fetch_fred_observations = lambda series, key, limit=16: [
        ("2026-11-01", 133148000.0), ("2026-10-01", 133028000.0)]
    sent_texts, pushed = [], []
    out = fa.check_and_alert(sent_texts.append, pushed.append, now=now_wib)
    exp_key = f"ADP Non-Farm Employment Change@{rel.strftime('%Y-%m-%d')}"
    check("ADP Low: alert terkirim", len(sent_texts) == 1 and out.get("sent") == [exp_key], str(out))
    check("ADP Low: teks ada kejutan +40K", sent_texts and "+40K" in sent_texts[0],
          sent_texts[0][:80] if sent_texts else "")
    check("ADP Low: push_history 1x source fundamental",
          len(pushed) == 1 and pushed[0].get("source") == "fundamental", str(pushed))
    check("ADP Low: state dedup tersimpan",
          os.path.exists(fa.STATE_FILE) and bool(fa.load_fund_state()["alerted"]))
    # scan ke-2: dedup — tidak kirim ulang untuk observasi yang sama
    sent2, pushed2 = [], []
    out2 = fa.check_and_alert(sent2.append, pushed2.append, now=now_wib)
    check("ADP Low: scan ke-2 tidak kirim ulang (dedup)",
          len(sent2) == 0 and out2.get("sent") == [], str(out2))
    # event Low yang TIDAK termapping tetap di-skip
    other_low = dict(adp_low, title="Philly Fed Manufacturing Index")
    fa.fetch_ff_calendar = lambda url=fa.FF_XML_URL: [other_low]
    sent3 = []
    out3 = fa.check_and_alert(sent3.append, lambda p: None, now=now_wib)
    check("Low tak-termapping: tetap tidak alert",
          len(sent3) == 0 and out3.get("sent") == [], str(out3))
    # regresi: event High yang termapping tetap jalan (NFP)
    nfp_high = {"title": "Non-Farm Employment Change", "country": "USD",
                "date": rel.strftime("%m-%d-%Y"), "time_raw": "1:30pm",
                "impact": "High", "forecast": "92K", "previous": "165K",
                "release_wib": rel}
    fa.fetch_ff_calendar = lambda url=fa.FF_XML_URL: [nfp_high]
    fa.fetch_fred_observations = lambda series, key, limit=16: [
        ("2026-11-01", 159458.0), ("2026-10-01", 159293.0)]
    sent4 = []
    out4 = fa.check_and_alert(sent4.append, lambda p: None, now=now_wib)
    check("NFP High: tetap alert (actual 165K vs fc 92K)",
          len(sent4) == 1, str(out4))
finally:
    fa.fetch_ff_calendar, fa.fetch_fred_observations = _orig_fetch, _orig_fred
    fa.read_fred_api_key, fa.STATE_FILE = _orig_key, _orig_state
    import shutil as _sh
    _sh.rmtree(_tmpd, ignore_errors=True)

# --- 12. Bug 2: fallback cache kalender ------------------------------------
print("[12] fallback cache kalender FF (monkeypatch)")
import requests as _requests
_tmpd2 = _tf.mkdtemp(prefix="fund_cache_")
_orig_get = _requests.get
_orig_cache, _orig_meta = fa.FF_CACHE_FILE, fa.FF_CACHE_META_FILE
_orig_sleep = fa.time.sleep
try:
    fa.FF_CACHE_FILE = os.path.join(_tmpd2, "ff_calendar_cache.xml")
    fa.FF_CACHE_META_FILE = os.path.join(_tmpd2, "ff_calendar_cache.json")
    mini_xml = ('<?xml version="1.0"?><weeklyevents>'
                '<event><title>ADP Non-Farm Employment Change</title>'
                '<country>USD</country><date>12-02-2026</date><time>1:15pm</time>'
                '<impact>Low</impact><forecast>80K</forecast><previous>86K</previous>'
                '</event></weeklyevents>')

    def _boom(url, headers=None, timeout=None):
        raise _requests.ConnectionError("timed out")

    # (a) fetch gagal total + cache segar -> pakai cache
    with open(fa.FF_CACHE_FILE, "w") as f:
        f.write(mini_xml)
    fa._save_json_atomic(fa.FF_CACHE_META_FILE,
                         {"fetched_at": datetime.now(timezone.utc).isoformat()})
    _requests.get = _boom
    fa.time.sleep = lambda s: None
    try:
        evs = fa.fetch_ff_calendar()
    finally:
        fa.time.sleep = _orig_sleep
    check("fetch gagal + cache segar -> event dari cache",
          len(evs) == 1 and evs[0]["title"] == "ADP Non-Farm Employment Change"
          and evs[0]["impact"] == "Low", str(evs))
    # (b) cache basi (>24 jam) + fetch gagal -> raise
    fa._save_json_atomic(fa.FF_CACHE_META_FILE,
                         {"fetched_at": (datetime.now(timezone.utc)
                                         - timedelta(hours=25)).isoformat()})
    fa.time.sleep = lambda s: None
    try:
        try:
            fa.fetch_ff_calendar()
            check("cache basi + fetch gagal -> raise", False, "tidak raise")
        except Exception as e:
            check("cache basi + fetch gagal -> raise", True, str(e))
    finally:
        fa.time.sleep = _orig_sleep
    # (c) fetch sukses -> cache ditulis
    class _Resp:
        def __init__(self, data):
            self.content = data
        def raise_for_status(self):
            return None

    _requests.get = lambda url, headers=None, timeout=None: _Resp(mini_xml.encode())
    os.remove(fa.FF_CACHE_FILE)
    os.remove(fa.FF_CACHE_META_FILE)
    evs = fa.fetch_ff_calendar()
    check("fetch sukses -> event dibaca", len(evs) == 1, str(evs))
    check("fetch sukses -> cache ditulis",
          os.path.exists(fa.FF_CACHE_FILE)
          and open(fa.FF_CACHE_FILE, "rb").read().decode() == mini_xml)
finally:
    _requests.get = _orig_get
    fa.FF_CACHE_FILE, fa.FF_CACHE_META_FILE = _orig_cache, _orig_meta
    import shutil as _sh2
    _sh2.rmtree(_tmpd2, ignore_errors=True)

# --- 13. Skenario pra-rilis + jaring limit -------------------------------
print("[13] skenario pra-rilis (forecast vs previous)")
_ev = {"title": "Core CPI m/m", "country": "USD", "forecast": "0.2%",
       "previous": "0.3%",
       "release_wib": datetime(2026, 12, 16, 20, 30, tzinfo=fa.WIB)}
_sc = fa.pre_release_scenario(_ev)
check("forecast<previous inflasi -> BUY emas", _sc["lean"] == "BUY", str(_sc))
check("skor dibatasi 50-58", 50 <= _sc["score"] <= 58, str(_sc))
_ev2 = dict(_ev, title="Unemployment Rate", forecast="4.4%", previous="4.2%")
check("pengangguran naik -> BUY emas (polaritas terbalik)",
      fa.pre_release_scenario(_ev2)["lean"] == "BUY")
check("tahap 15 menit", fa.pre_release_stage(
    _ev["release_wib"], _ev["release_wib"] - timedelta(minutes=10)) == "15")
check("tahap 60 menit", fa.pre_release_stage(
    _ev["release_wib"], _ev["release_wib"] - timedelta(minutes=45)) == "60")
check("sesudah rilis tidak ada tahap", fa.pre_release_stage(
    _ev["release_wib"], _ev["release_wib"] + timedelta(minutes=1)) is None)
_txt = fa.format_pre_release_text(_ev, "15", _sc)
check("teks ada jaring BUY/SELL LIMIT + bukan jaminan",
      "BUY LIMIT" in _txt and "SELL LIMIT" in _txt and "bukan jaminan" in _txt)
_sent_pre = []
_tmpd3 = _tf.mkdtemp(prefix="fund_pre_")
_orig_state3 = fa.STATE_FILE
try:
    fa.STATE_FILE = os.path.join(_tmpd3, "state.json")
    _now_pre = _ev["release_wib"] - timedelta(minutes=10)
    _out = fa.check_pre_release_alert(_sent_pre.append, now=_now_pre, events=[_ev])
    _out2 = fa.check_pre_release_alert(_sent_pre.append, now=_now_pre, events=[_ev])
    check("alert pra-rilis terkirim sekali (dedup)",
          len(_sent_pre) == 1 and len(_out["sent"]) == 1 and _out2["sent"] == [],
          f"{_out} {_out2}")
finally:
    fa.STATE_FILE = _orig_state3
    import shutil as _sh3
    _sh3.rmtree(_tmpd3, ignore_errors=True)

print()
print(f"HASIL: {len(PASSED)} lolos, {len(FAILED)} gagal")
if FAILED:
    print("GAGAL:", ", ".join(FAILED))
    sys.exit(1)
print("SEMUA TES LOLOS")
