"""Alert FUNDAMENTAL — sinyal BUY/SELL dari data ekonomi Actual vs Forecast.

Cara kerja:
- Jadwal + forecast + previous: ForexFactory weekly XML
  (https://nfs.faireconomy.media/ff_calendar_thisweek.xml). XML ini
  TIDAK PUNYA field <actual> sama sekali — hanya jadwal/forecast/previous.
- Actual: FRED API (api.stlouisfed.org). Kunci dibaca dari
  ~/.config/ect/fred_api_key (mode 600, di luar semua repo git — JANGAN
  pindahkan ke dalam repo) atau dari env FRED_API_KEY bila diset.
  Nilai kunci TIDAK PERNAH ditulis ke log/chat/memory/file lain.
  Tanpa kunci: modul log sekali lalu skip diam-diam, TIDAK PERNAH crash
  poller.

FAKTA WAKTU (penting, sudah dibuktikan): jam di XML ForexFactory adalah
UTC, BUKAN ET. Buktinya dari waktu rilis yang dikenal: ADP tertulis
1:15pm (= 8:15am ET), NFP 1:30pm (= 8:30am ET), ISM 3:00pm (= 10:00am
ET). Konversi ke WIB = UTC + 7 jam. NFP 13:30 UTC = 20:30 WIB. Kalau
diperlakukan sebagai ET, semua jendela alert akan meleset 5 jam.
Halaman HTML kalender ForexFactory diblokir Cloudflare 403 — JANGAN
scraping HTML itu.

Series ID FRED sudah diverifikasi satu per satu di fred.stlouisfed.org
(2026-12-03): 9 dari 10 ada. NAPM (ISM Manufacturing PMI) DIHAPUS dari
FRED sejak Juni 2016 — event ISM TIDAK di-alert. Kebanyakan seri adalah
LEVEL (bukan perubahan) — actual dihitung dari level (lihat
_actual_from_observations). Hanya UNRATE dan ICSA yang bisa dibandingkan
langsung dengan forecast kalender.

Logika: kejutan = actual - forecast. Di bawah ambang -> tidak ada alert.
Polaritas: higher = USD KUAT (NFP, ADP, CPI, retail, GDP, earnings) vs
higher = USD LEMAH (unemployment rate, jobless claims).
USD KUAT -> SELL EUR/USD, SELL GBP/USD, BUY USD/JPY, SELL XAU/USD.
USD LEMAH -> BUY EUR/USD, BUY GBP/USD, SELL USD/JPY, BUY XAU/USD.

Dipanggil alerts.scan_and_alert tiap 15 menit. Best-effort: TIDAK PERNAH
raise — semua kegagalan network/API ditangkap dan dicatat.
"""

from __future__ import annotations

import json
import os
import re
import time
import traceback
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

BASE = os.path.expanduser("~/workspace/trading-bot")
STATE_FILE = os.path.join(BASE, "fundamental_state.json")
FRED_KEY_FILE = os.path.expanduser("~/.config/ect/fred_api_key")
FF_XML_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"
FF_FETCH_TIMEOUT = 15          # detik per percobaan ambil kalender
FF_FETCH_RETRIES = 3           # percobaan maksimum sebelum pakai cache
FF_FETCH_BACKOFF_BASE = 2.0    # jeda antar percobaan: 2 dtk, lalu 4 dtk
# Cache kalender terakhir yang berhasil diambil — dipakai bila fetch
# gagal total. Umur maksimum 24 jam; file ini runtime state, BUKAN
# data yang di-backup (masuk .gitignore).
FF_CACHE_FILE = os.path.join(BASE, "ff_calendar_cache.xml")
FF_CACHE_META_FILE = os.path.join(BASE, "ff_calendar_cache.json")
FF_CACHE_MAX_AGE_HOURS = 24
FRED_OBS_URL = "https://api.stlouisfed.org/fred/series/observations"
WIB = timezone(timedelta(hours=7))
# FRED baru mempublikasikan angka beberapa jam setelah rilis (khususnya
# data mingguan seperti claims) — jendela 12 jam memberi waktu data
# muncul tanpa meng-alert event basi. Dedup per tanggal observasi
# mencegah alert ganda walau jendela lebar.
RELEASE_WINDOW_HOURS = 12

# title persis seperti di XML ForexFactory -> konfigurasi.
# convert: cara menghitung actual (dalam satuan event) dari observasi FRED.
#   delta_thousands        : obs[0] - obs[1] (seri sudah dalam ribuan)
#   delta_thousands_div1000: (obs[0] - obs[1]) / 1000 (seri dalam orang)
#   direct                 : obs[0] (persen, langsung)
#   direct_thousands       : obs[0] / 1000 (orang -> ribuan)
#   mom_pct                : (obs[0]/obs[1] - 1) * 100
#   yoy_pct                : (obs[0]/obs[12] - 1) * 100
#   qoq_ann_pct            : ((obs[0]/obs[1]) ** 4 - 1) * 100 (level SAAR)
# threshold: ambang minimal |kejutan| supaya tidak ribut pada selisih kecil.
# higher_strong: True bila angka LEBIH TINGGI = USD KUAT.
# max_obs_age_days: umur maksimum tanggal observasi terhadap tanggal rilis
#   — menolak data basi (FRED belum update untuk rilis ini).
EVENT_MAP = {
    "Non-Farm Employment Change": {
        "series": "PAYEMS", "convert": "delta_thousands", "threshold": 30.0,
        "higher_strong": True, "unit": "K", "max_obs_age_days": 45,
    },
    "Unemployment Rate": {
        "series": "UNRATE", "convert": "direct", "threshold": 0.1,
        "higher_strong": False, "unit": "%", "max_obs_age_days": 45,
    },
    "CPI m/m": {
        "series": "CPIAUCSL", "convert": "mom_pct", "threshold": 0.2,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 45,
    },
    "CPI y/y": {
        "series": "CPIAUCSL", "convert": "yoy_pct", "threshold": 0.2,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 45,
    },
    "Core CPI m/m": {
        "series": "CPILFESL", "convert": "mom_pct", "threshold": 0.2,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 45,
    },
    "Core CPI y/y": {
        "series": "CPILFESL", "convert": "yoy_pct", "threshold": 0.2,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 45,
    },
    "Unemployment Claims": {
        "series": "ICSA", "convert": "direct_thousands", "threshold": 15.0,
        "higher_strong": False, "unit": "K", "max_obs_age_days": 10,
    },
    "ADP Non-Farm Employment Change": {
        "series": "ADPMNUSNERSA", "convert": "delta_thousands_div1000",
        "threshold": 30.0, "higher_strong": True, "unit": "K",
        "max_obs_age_days": 45,
    },
    "Retail Sales m/m": {
        "series": "RSAFS", "convert": "mom_pct", "threshold": 0.3,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 45,
    },
    "Core Retail Sales m/m": {
        "series": "RSXFS", "convert": "mom_pct", "threshold": 0.3,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 45,
    },
    "Advance GDP q/q": {
        "series": "GDP", "convert": "qoq_ann_pct", "threshold": 0.3,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 120,
    },
    "Prelim GDP q/q": {
        "series": "GDP", "convert": "qoq_ann_pct", "threshold": 0.3,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 120,
    },
    "Final GDP q/q": {
        "series": "GDP", "convert": "qoq_ann_pct", "threshold": 0.3,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 120,
    },
    "Average Hourly Earnings m/m": {
        "series": "CES0500000003", "convert": "mom_pct", "threshold": 0.1,
        "higher_strong": True, "unit": "%", "max_obs_age_days": 45,
    },
    # TIDAK ADA mapping untuk "ISM Manufacturing PMI": seri FRED NAPM
    # dihapus dari FRED sejak Juni 2016 (atas permintaan ISM). Event ISM
    # sengaja tidak di-alert — jangan ditebak serinya.
}

PAIR_SIGNALS = {
    # USD KUAT -> SELL EUR/USD, SELL GBP/USD, BUY USD/JPY, SELL XAU/USD.
    "KUAT": [("EUR/USD", "SELL"), ("GBP/USD", "SELL"),
             ("USD/JPY", "BUY"), ("XAU/USD", "SELL")],
    # USD LEMAH -> sebaliknya.
    "LEMAH": [("EUR/USD", "BUY"), ("GBP/USD", "BUY"),
              ("USD/JPY", "SELL"), ("XAU/USD", "BUY")],
}

SITE_URL = "https://ect-terminal.vercel.app"

_no_key_logged = False


# ---------------------------------------------------------------------------
# Kunci FRED
# ---------------------------------------------------------------------------

def read_fred_api_key() -> str:
    """Kunci dari ~/.config/ect/fred_api_key (primary) atau env
    FRED_API_KEY (fallback). Mengembalikan "" bila tidak ada.
    TIDAK PERNAH me-log nilai kunci."""
    try:
        with open(FRED_KEY_FILE) as f:
            key = f.read().strip()
        if key:
            return key
    except Exception:
        pass
    return os.environ.get("FRED_API_KEY", "").strip()


# ---------------------------------------------------------------------------
# ForexFactory XML (jadwal + forecast + previous, TANPA actual)
# ---------------------------------------------------------------------------

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(am|pm)$")


def parse_ff_datetime(date_str: str, time_str: str):
    """"12-04-2026" + "1:30pm" (UTC, lihat catatan di docstring modul) ->
    datetime WIB. None bila tanggal/jam tidak bisa diparse (mis. "All Day")."""
    try:
        m, d, y = (int(x) for x in date_str.strip().split("-"))
        tm = _TIME_RE.match(time_str.strip().lower())
        if not tm:
            return None
        hh, mm, ap = int(tm.group(1)), int(tm.group(2)), tm.group(3)
        if ap == "pm" and hh != 12:
            hh += 12
        if ap == "am" and hh == 12:
            hh = 0
        utc = datetime(y, m, d, hh, mm, tzinfo=timezone.utc)
        return utc.astimezone(WIB)
    except Exception:
        return None


def _save_cached_calendar(data: bytes):
    """Simpan XML mentah + waktu ambil untuk fallback. Best-effort:
    gagal menyimpan TIDAK PERNAH mengganggu scan."""
    try:
        tmp = f"{FF_CACHE_FILE}.tmp.{os.getpid()}"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, FF_CACHE_FILE)
        _save_json_atomic(
            FF_CACHE_META_FILE,
            {"fetched_at": datetime.now(timezone.utc).isoformat()})
    except Exception:
        traceback.print_exc()


def _load_cached_calendar():
    """(data_xml, umur_jam) dari cache, atau None bila tidak ada / basi
    (>24 jam) / rusak. Cache basi sengaja TIDAK dipakai: file mingguan
    ini berganti tiap minggu, dan event di luar jendela 12 jam toh
    di-skip oleh check_and_alert."""
    try:
        meta = _load_json(FF_CACHE_META_FILE, {})
        fetched_at = meta.get("fetched_at")
        if not fetched_at:
            return None
        age_h = (datetime.now(timezone.utc)
                 - datetime.fromisoformat(fetched_at)).total_seconds() / 3600.0
        if age_h < 0 or age_h > FF_CACHE_MAX_AGE_HOURS:
            return None
        with open(FF_CACHE_FILE, "rb") as f:
            data = f.read()
        if not data:
            return None
        ET.fromstring(data)  # validasi: XML harus bisa diparse
        return data, age_h
    except Exception:
        return None


def fetch_ff_calendar(url: str = FF_XML_URL) -> list:
    """Ambil XML mingguan ForexFactory, kembalikan daftar event dict.
    Tahan banting: sampai 3 percobaan dengan backoff (timeout 15 dtk
    tiap percobaan); bila semua gagal, pakai cache lokal terakhir yang
    masih segar (<24 jam) dan log pemakaiannya. Raise bila network/XML
    gagal DAN tidak ada cache segar — pemanggil yang menangkap."""
    data = None
    last_exc = None
    for attempt in range(1, FF_FETCH_RETRIES + 1):
        try:
            req = urllib.request.Request(url,
                                         headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=FF_FETCH_TIMEOUT) as r:
                data = r.read()
            break
        except Exception as e:  # noqa: BLE001
            last_exc = e
            if attempt < FF_FETCH_RETRIES:
                time.sleep(FF_FETCH_BACKOFF_BASE * attempt)
    if data is None:
        cached = _load_cached_calendar()
        if cached is None:
            raise last_exc
        data, age_h = cached
        print(f"[fundamental] kalender FF gagal ({last_exc}); "
              f"pakai cache umur {age_h:.1f} jam", flush=True)
    else:
        _save_cached_calendar(data)
    root = ET.fromstring(data)
    events = []
    for ev in root.iter("event"):
        g = lambda k: (ev.findtext(k) or "").strip()
        events.append({
            "title": g("title"),
            "country": g("country"),
            "date": g("date"),
            "time_raw": g("time"),
            "impact": g("impact"),
            "forecast": g("forecast"),
            "previous": g("previous"),
            "release_wib": parse_ff_datetime(g("date"), g("time")),
        })
    return events


# ---------------------------------------------------------------------------
# Parsing angka kalender ("92K", "3.0%", "-0.2%", "1,234")
# ---------------------------------------------------------------------------

def parse_number(s):
    """String forecast/previous kalender -> float dalam satuan event.
    "K" = ribuan (NFP/claims bekerja dalam ribuan), "%" = persen.
    None bila kosong / tidak bisa diparse."""
    if s is None:
        return None
    t = str(s).strip().replace(",", "").replace(" ", "")
    if not t:
        return None
    mult = 1.0
    if t.endswith("K"):
        t = t[:-1]
    elif t.endswith("M"):
        t = t[:-1]
        mult = 1000.0
    if t.endswith("%"):
        t = t[:-1]
    try:
        return float(t) * mult
    except Exception:
        return None


def format_value(unit: str, v: float) -> str:
    """Actual/forecast dalam satuan event -> teks tampil ("150K", "4.2%")."""
    if unit == "K":
        return f"{v:,.0f}K"
    return f"{v:.1f}%"


def format_surprise(unit: str, s: float) -> str:
    """Besar kejutan dengan tanda ("+58K", "-0.3pp")."""
    sign = "+" if s >= 0 else ""
    if unit == "K":
        return f"{sign}{s:,.0f}K"
    return f"{sign}{s:.1f}pp"


# ---------------------------------------------------------------------------
# FRED API (actual)
# ---------------------------------------------------------------------------

def fetch_fred_observations(series_id: str, api_key: str, limit: int = 16):
    """Observasi terbaru dulu: [(date "YYYY-MM-DD", value float)].
    Nilai "." (belum rilis) dilewati. Raise bila network/API gagal."""
    q = urllib.parse.urlencode({
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "limit": limit,
        "sort_order": "desc",
    })
    req = urllib.request.Request(f"{FRED_OBS_URL}?{q}",
                                 headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        payload = json.load(r)
    out = []
    for o in payload.get("observations", []):
        try:
            if o.get("value") in (None, ".", ""):
                continue
            out.append((o["date"], float(o["value"])))
        except Exception:
            continue
    return out


def _actual_from_observations(cfg: dict, obs: list):
    """Hitung actual (satuan event) + tanggal observasi dari level FRED.
    (None, None) bila data belum cukup (mis. YoY butuh 13 observasi)."""
    convert = cfg["convert"]
    try:
        if convert == "delta_thousands":
            return obs[0][1] - obs[1][1], obs[0][0]
        if convert == "delta_thousands_div1000":
            return (obs[0][1] - obs[1][1]) / 1000.0, obs[0][0]
        if convert == "direct":
            return obs[0][1], obs[0][0]
        if convert == "direct_thousands":
            return obs[0][1] / 1000.0, obs[0][0]
        if convert == "mom_pct":
            return (obs[0][1] / obs[1][1] - 1.0) * 100.0, obs[0][0]
        if convert == "yoy_pct":
            return (obs[0][1] / obs[12][1] - 1.0) * 100.0, obs[0][0]
        if convert == "qoq_ann_pct":
            return ((obs[0][1] / obs[1][1]) ** 4 - 1.0) * 100.0, obs[0][0]
    except Exception:
        return None, None
    return None, None


# ---------------------------------------------------------------------------
# Logika kejutan -> arah -> sinyal
# ---------------------------------------------------------------------------

def usd_bias(cfg: dict, surprise: float) -> str:
    """\"KUAT\" bila kejutan menguatkan USD, \"LEMAH\" bila melemahkan."""
    strong = surprise > 0 if cfg["higher_strong"] else surprise < 0
    return "KUAT" if strong else "LEMAH"


def evaluate_with_actual(event: dict, actual: float):
    """Logika murni (tanpa network): forecast event + actual contoh/nyata
    -> dict hasil (alert True/False + pesan + payload riwayat) atau None
    bila forecast tidak bisa diparse. Dipakai unit test + dry-run."""
    cfg = EVENT_MAP.get(event["title"])
    if cfg is None:
        return None
    forecast = parse_number(event.get("forecast"))
    if forecast is None:
        return {"alert": False, "reason": "tanpa forecast",
                "title": event["title"]}
    surprise = actual - forecast
    # Epsilon: kejutan persis di ambang (mis. UNRATE 4.0 vs fc 4.1 =
    # -0.09999999999999964 dalam float) harus tetap alert, bukan lolos
    # sebagai "di bawah ambang" (bug live NFP 4 Des 2026).
    if abs(surprise) < cfg["threshold"] - 1e-9:
        return {"alert": False, "reason": "di bawah ambang",
                "title": event["title"], "actual": actual,
                "forecast": forecast, "surprise": surprise}
    bias = usd_bias(cfg, surprise)
    signals = PAIR_SIGNALS[bias]
    return _build_result(event, cfg, actual, forecast, surprise, bias, signals)


def _build_result(event, cfg, actual, forecast, surprise, bias, signals,
                  obs_date=None):
    unit = cfg["unit"]
    result = {
        "alert": True,
        "title": event["title"],
        "series": cfg["series"],
        "actual": actual,
        "forecast": forecast,
        "previous_raw": event.get("previous") or "-",
        "surprise": surprise,
        "usd_bias": bias,
        "signals": [{"symbol": s, "direction": d} for s, d in signals],
        "obs_date": obs_date,
        "actual_str": format_value(unit, actual),
        "forecast_str": format_value(unit, forecast),
        "surprise_str": format_surprise(unit, surprise),
    }
    result["text"] = format_alert_text(result)
    result["history"] = {
        "source": "fundamental",
        "symbol": "USD",
        "direction": "BUY" if bias == "KUAT" else "SELL",
        "score": None,
        "entry": None,
        "tp": None,
        "sl": None,
        "rr": None,
        "note": (f"{event['title']}: Actual {result['actual_str']} vs "
                 f"Forecast {result['forecast_str']} — USD {bias}. "
                 "Reaksi berita — volatil, spread melebar."),
        "fundamental": {
            "event": event["title"],
            "actual": result["actual_str"],
            "forecast": result["forecast_str"],
            "previous": result["previous_raw"],
            "surprise": result["surprise_str"],
            "usdBias": bias,
            "signals": result["signals"],
        },
    }
    return result


def format_alert_text(r: dict) -> str:
    """Satu pesan lengkap, dikirim sekali — TIDAK PERNAH diedit sesudahnya.
    Gaya sama seperti alert forex/sniper yang ada."""
    lines = [
        f"⚡ ALERT FUNDAMENTAL — {r['title']}",
        f"Actual: {r['actual_str']}  |  Forecast: {r['forecast_str']}  |  Previous: {r['previous_raw']}",
        f"Kejutan: {r['surprise_str']} — USD {r['usd_bias']} {'🟢' if r['usd_bias'] == 'KUAT' else '🔴'}",
        "",
    ]
    for s in r["signals"]:
        emoji = "🟢 BUY" if s["direction"] == "BUY" else "🔴 SELL"
        lines.append(f"{s['symbol']} {emoji}")
    lines += [
        "",
        "⚠️ Reaksi berita — volatil, spread melebar. Sinyal paper, "
        "eksekusi manual; bukan jaminan profit. "
        f"Riwayat: {SITE_URL}/alerts",
    ]
    return "\n".join(lines)


def evaluate_event(event: dict, api_key: str):
    """Satu event kalender -> dict hasil (lihat evaluate_with_actual),
    dengan actual diambil live dari FRED. None bila event tidak
    termapping / tidak ada forecast / FRED belum update / data tidak
    cukup — semua kasus itu BUKAN error, hanya 'belum bisa di-alert'."""
    cfg = EVENT_MAP.get(event["title"])
    if cfg is None:
        return None
    if parse_number(event.get("forecast")) is None:
        return {"alert": False, "reason": "tanpa forecast",
                "title": event["title"]}
    try:
        obs = fetch_fred_observations(cfg["series"], api_key)
    except Exception as e:  # noqa: BLE001
        print(f"[fundamental] FRED {cfg['series']} gagal: {e}", flush=True)
        return {"alert": False, "reason": "fred gagal",
                "title": event["title"]}
    actual, obs_date = _actual_from_observations(cfg, obs)
    if actual is None or obs_date is None:
        return {"alert": False, "reason": "data FRED belum cukup",
                "title": event["title"]}
    # Tolak data basi: observasi terbaru harus cukup dekat dengan tanggal
    # rilis — kalau tidak, FRED belum mempublikasikan rilis ini.
    try:
        release_date = event["release_wib"].date()
        obs_d = datetime.strptime(obs_date, "%Y-%m-%d").date()
        age = (release_date - obs_d).days
        if age < 0 or age > cfg["max_obs_age_days"]:
            return {"alert": False, "reason": "FRED belum update",
                    "title": event["title"], "obs_date": obs_date}
    except Exception:
        return {"alert": False, "reason": "tanggal observasi aneh",
                "title": event["title"]}
    result = evaluate_with_actual(event, actual)
    if result is not None:
        result["obs_date"] = obs_date
    return result


# ---------------------------------------------------------------------------
# State (dedup: satu alert per event per tanggal observasi)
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


def load_fund_state():
    st = _load_json(STATE_FILE, {})
    if not isinstance(st, dict):
        return {}
    st.setdefault("alerted", {})
    return st


def save_fund_state(st):
    try:
        _save_json_atomic(STATE_FILE, st)
    except Exception:
        traceback.print_exc()


# ---------------------------------------------------------------------------
# Entry point dari alerts.scan_and_alert (tiap 15 menit)
# ---------------------------------------------------------------------------

def check_and_alert(send_all, push_history, now=None):
    """Cek event USD yang ada di EVENT_MAP dan rilisnya sudah lewat
    dalam jendela RELEASE_WINDOW_HOURS terakhir dan belum di-alert;
    ambil actual FRED, hitung kejutan, kirim alert bila melewati
    ambang. EVENT_MAP adalah allowlist-nya: level impact ForexFactory
    (High/Low/dll.) HANYA metadata, bukan gerbang — ADP dan Claims
    ditandai "Low" oleh FF tapi tetap diproses. Best-effort:
    TIDAK PERNAH raise. Return ringkasan untuk log."""
    global _no_key_logged
    try:
        api_key = read_fred_api_key()
        if not api_key:
            if not _no_key_logged:
                print("[fundamental] FRED_API_KEY belum dipasang — "
                      "alert fundamental dilewati", flush=True)
                _no_key_logged = True
            return {"skipped": "no_key"}
        try:
            events = fetch_ff_calendar()
        except Exception as e:  # noqa: BLE001
            print(f"[fundamental] kalender FF gagal: {e}", flush=True)
            return {"skipped": "ff_error"}
        now_wib = now or datetime.now(WIB)
        state = load_fund_state()
        sent = []
        for ev in events:
            if ev["country"] != "USD":
                continue
            # EVENT_MAP = allowlist. Impact FF BUKAN gerbang: ADP &
            # Claims ditandai "Low" tapi tetap harus bisa di-alert.
            if ev["title"] not in EVENT_MAP:
                continue
            rel = ev.get("release_wib")
            if rel is None:
                continue
            age_h = (now_wib - rel).total_seconds() / 3600.0
            if age_h < 0 or age_h > RELEASE_WINDOW_HOURS:
                continue
            event_key = f"{ev['title']}@{rel.strftime('%Y-%m-%d')}"
            result = evaluate_event(ev, api_key)
            if not result or not result.get("alert"):
                if result:
                    print(f"[fundamental] {ev['title']}: {result.get('reason')}",
                          flush=True)
                continue
            prev = state["alerted"].get(event_key) or {}
            if prev.get("obs_date") == result["obs_date"]:
                continue  # sudah di-alert untuk observasi ini
            try:
                send_all(result["text"])
            except Exception:
                traceback.print_exc()
                continue
            state["alerted"][event_key] = {
                "obs_date": result["obs_date"],
                "actual": result["actual"],
                "forecast": result["forecast"],
                "surprise": result["surprise"],
                "usd_bias": result["usd_bias"],
                "alerted_at": datetime.now(timezone.utc).isoformat(),
            }
            save_fund_state(state)
            sent.append(event_key)
            print(f"[fundamental] {ev['title']} {result['surprise_str']} "
                  f"USD {result['usd_bias']} -> alert terkirim", flush=True)
            try:
                push_history(result["history"])
            except Exception:
                traceback.print_exc()
        return {"sent": sent}
    except Exception:
        traceback.print_exc()
        return {"skipped": "error"}
