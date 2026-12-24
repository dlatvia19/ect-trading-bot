"""Alert BUY/SELL terjadwal + push snapshot sniper ke website (E.C.T).

Dipakai poll_bot.py (thread background tiap 15 menit) setelah restruktur
Telegram 2026-12-02: bot tidak lagi menjawab /analisa dkk — analisa hanya
di website, Telegram hanya push alert ke member aktif yang berlangganan.

- Scan forex TA engine v2 (4 pair) + sniper HalfTrend M30 (XAU/USD, EUR/USD).
- Alert HANYA bila verdict berubah dari alert terakhir, atau alert
  terakhir sudah >6 jam (cooldown) — entry yang bergeser saja TIDAK
  memicu alert baru (dedup kunci verdict saja, P0 anti-spam).
- Alert "sinyal gugur" SEKALI bila pair yang ter-alert LONG/SHORT berubah
  WAIT atau berbalik arah (state dibersihkan sesudahnya); state basi
  >12 jam dibersihkan diam-diam tanpa alert.
- Penerima: member aktif Pro/VIP dari members.json (sync 5 menit) yang
  tidak opt-out, + owner. Non-member tidak dapat apa-apa. KHUSUS VIP
  SCALPING (forex + crypto, termasuk alert gugurnya): HANYA member VIP
  aktif + owner — Pro tidak menerima level VIP.
- Snapshot sniper XAU/USD di-push ke POST /api/sniper/latest (Bearer
  SYNC_TOKEN, dibaca dari .env.production.local seperti sync_members_vercel.sh)
  di tiap scan — best-effort, gagal kirim tidak pernah melempar exception.
- Blackout pra-rilis: tiap scan, fundamental_alert.check_news_blackout
  memasang news-lock EA (POST /api/ea/news-lock) mulai <=60 menit sebelum
  event USD besar (EVENT_MAP + trio FOMC) sampai 90 menit sesudah rilis,
  supaya EA tidak entry menembus spike berita. Jalan terlepas dari ada
  subscriber atau tidak; diam, tanpa alert member.

Langganan alert: semua member aktif otomatis berlangganan; /berhenti di bot
menambahkan chat_id ke alerts_optout.json, /start menghapusnya lagi.
"""

import json
import os
import time
import traceback
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

BASE = os.path.expanduser("~/workspace/trading-bot")
STATE_FILE = os.path.join(BASE, "alerts_state.json")
OPTOUT_FILE = os.path.join(BASE, "alerts_optout.json")
SEEN_MEMBERS_FILE = os.path.join(BASE, "seen_members.json")
ENV_FILE = os.path.expanduser("~/workspace/ect-vercel/.env.production.local")
SITE_URL = "https://www.enigmacircletrade.web.id"
SNIPER_SNAPSHOT_SYMBOLS = ["XAU/USD"]  # yang di-push ke website (satu record)
SNIPER_ALERT_SYMBOLS = ["XAU/USD", "EUR/USD"]
OWNER_CHAT_ID = 5549247124
REALERT_AFTER_HOURS = 6
# Alert "sinyal gugur" hanya dikirim bila alert aslinya masih segar
# (<=12 jam, alerted_at ter-refresh tiap re-alert 6 jam). State basi
# lebih tua dari itu (mis. sinyal Jumat yang baru ketahuan mati Senin)
# dibersihkan diam-diam — member tidak di-spam soal sinyal kuno yang
# sejak awal sudah diperingatkan rapuh.
GUGUR_MAX_AGE_HOURS = 12


def _today_wib():
    return (datetime.now(timezone.utc) + timedelta(hours=7)).date()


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


def load_alert_state():
    st = _load_json(STATE_FILE, {})
    if not isinstance(st, dict):
        return {}
    st.setdefault("forex", {})
    st.setdefault("sniper", {})
    return st


def save_alert_state(st):
    try:
        _save_json_atomic(STATE_FILE, st)
    except Exception:
        traceback.print_exc()


def load_optout():
    d = _load_json(OPTOUT_FILE, {})
    ids = d.get("chat_ids") if isinstance(d, dict) else None
    return set(int(x) for x in ids) if isinstance(ids, list) else set()


def save_optout(ids):
    try:
        _save_json_atomic(OPTOUT_FILE, {"chat_ids": sorted(int(x) for x in ids)})
    except Exception:
        traceback.print_exc()


def is_subscribed(chat_id):
    try:
        return int(chat_id) not in load_optout()
    except Exception:
        return False


def subscribe(chat_id):
    ids = load_optout()
    if int(chat_id) in ids:
        ids.discard(int(chat_id))
        save_optout(ids)
        return True
    return False


def unsubscribe(chat_id):
    ids = load_optout()
    if int(chat_id) not in ids:
        ids.add(int(chat_id))
        save_optout(ids)
        return True
    return False


def _load_seen_member_ids():
    d = _load_json(SEEN_MEMBERS_FILE, {})
    ids = d.get("member_ids") if isinstance(d, dict) else None
    return set(int(x) for x in ids) if isinstance(ids, list) else set()


def check_new_members(send_text, members):
    """Umumkan member BARU ke subscriber aktif — SATU DM per member baru.

    Hanya id member aktif (Pro/VIP, tidak suspend/expired) yang belum pernah
    terlihat di seen_members.json yang diumumkan. File seen pertama kali
    dibuat DIAM-DIAM dari member yang sudah ada, supaya member lama (mis.
    owner) TIDAK pernah memicu pengumuman. Best-effort: TIDAK PERNAH raise,
    gagal kirim tidak boleh merusak alert loop."""
    try:
        active = []
        for m in members or []:
            try:
                if m.get("suspended"):
                    continue
                exp = date.fromisoformat(str(m.get("expires_at"))[:10])
                if (exp - _today_wib()).days < 0 or m.get("status") == "expired":
                    continue
                if (m.get("tier") or "").lower() not in ("pro", "vip"):
                    continue
                if m.get("id") is None:
                    continue
                active.append(m)
            except Exception:
                continue
        seen = _load_seen_member_ids()
        current_ids = sorted(int(m["id"]) for m in active)
        if not seen:
            _save_json_atomic(SEEN_MEMBERS_FILE, {"member_ids": current_ids})
            print("[members] seen_members.json dibuat, tanpa pengumuman", flush=True)
            return
        new = [m for m in active if int(m["id"]) not in seen]
        if not new:
            return
        targets = sorted(active_subscriber_ids(members))
        for m in sorted(new, key=lambda x: str(x.get("created_at") or "")):
            username = (m.get("telegram_username") or "").strip()
            if not username:
                continue
            tier = (m.get("tier") or "").upper()
            text = (f"🎉 @{username} baru bergabung sebagai {tier} "
                    "di E.C.T Circle. Selamat datang! 🤝")
            for chat_id in targets:
                try:
                    send_text(chat_id, text)
                except Exception:
                    traceback.print_exc()
            print(f"[members] join baru @{username} ({tier}) diumumkan "
                  f"-> {len(targets)} chat", flush=True)
        _save_json_atomic(SEEN_MEMBERS_FILE, {"member_ids": current_ids})
    except Exception:
        traceback.print_exc()


def active_subscriber_ids(members, tiers=("pro", "vip")):
    """Chat ID member aktif dengan tier di `tiers` (tidak suspend, tidak
    expired) + owner, dikurangi yang opt-out. Aturan kedaluwarsa sama
    seperti check_access di poller. Owner selalu termasuk (bypass),
    kecuali opt-out sendiri."""
    tiers = tuple(t.lower() for t in tiers)
    today = _today_wib()
    out = set()
    for m in members or []:
        try:
            if m.get("suspended"):
                continue
            exp = date.fromisoformat(str(m.get("expires_at"))[:10])
            if (exp - today).days < 0 or m.get("status") == "expired":
                continue
            if (m.get("tier") or "").lower() not in tiers:
                continue
            tid = m.get("telegram_id")
            if tid:
                out.add(int(tid))
        except Exception:
            continue
    out.add(OWNER_CHAT_ID)
    return out - load_optout()


def vip_subscriber_ids(members):
    """Penerima VIP SCALPING: HANYA VIP aktif + owner. Pro (termasuk
    trial Pro), expired, dan suspend tidak dapat level VIP."""
    return active_subscriber_ids(members, tiers=("vip",))


def _read_sync_token():
    """SYNC_TOKEN dari .env.production.local (file chmod 600).
    TIDAK PERNAH di-print ke stdout/log."""
    try:
        with open(ENV_FILE) as f:
            for line in f:
                line = line.strip()
                if line.startswith("SYNC_TOKEN="):
                    return line.split("=", 1)[1].strip().strip("\"'")
    except Exception:
        pass
    return ""


def _json_safe(obj):
    """Ubah panel sniper jadi JSON-safe: pandas Timestamp / numpy number
    dari build_sniper_panel() tidak bisa di-serialize json.dumps bawaan."""
    import datetime as _dt
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (_dt.datetime, _dt.date)):
        return str(obj)
    # pandas Timestamp & numpy scalar: punya .item() / bukan tipe dasar
    if obj.__class__.__module__.startswith(("pandas", "numpy")):
        try:
            return obj.item()
        except Exception:
            return str(obj)
    return obj


def push_sniper_snapshot(panel):
    """Kirim panel sniper ke POST /api/sniper/latest. Best-effort:
    return True bila 200, False bila gagal — TIDAK PERNAH raise."""
    try:
        token = _read_sync_token()
        if not token:
            print("[alerts] SYNC_TOKEN tidak ditemukan, snapshot dilewati", flush=True)
            return False
        req = urllib.request.Request(
            f"{SITE_URL}/api/sniper/latest",
            data=json.dumps(_json_safe(panel)).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200
    except Exception as e:  # noqa: BLE001
        print(f"[alerts] push snapshot gagal: {e}", flush=True)
        return False


def fetch_forex_decision(sym):
    """Keputusan Signal Forex website (satu sumber Orderflow+Data CME).
    Fail-closed: gagal baca = None, alert entry forex TIDAK dikirim."""
    return _fetch_signal_decision(sym, "/api/signal-forex")


def fetch_saham_decisions():
    """Semua keputusan Signal Saham website (anti-sweep kanonis).
    Fail-closed: gagal baca = [], alert entry saham TIDAK dikirim."""
    try:
        token = _read_sync_token()
        if not token:
            return []
        req = urllib.request.Request(
            f"{SITE_URL}/api/signal-saham",
            headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
        return data.get("rows") or []
    except Exception as e:  # noqa: BLE001
        print(f"[alerts] validasi keputusan saham gagal: {e}", flush=True)
    return []


def saham_entry_text(d):
    """Teks ENTRY KUAT saham; None bila bukan notifyEntry (fail-closed:
    hanya ENTRY KUAT >=85 semua SOP yang boleh jadi alert entry)."""
    if not d or not d.get("notifyEntry") or d.get("status") != "ENTRY_KUAT":
        return None
    if (d.get("score") or 0) < 85 or d.get("direction") != "BUY":
        return None
    rp = lambda v: "—" if v is None else f"Rp{round(v):,}".replace(",", ".")
    return (f"ENTRY KUAT BUY — {d.get('symbol')} skor {d.get('score')}/100\n"
            f"Sweep support + reclaim + displacement + semua SOP lolos. "
            f"Zona limit {rp(d.get('entryLow'))}–{rp(d.get('entryHigh'))}, "
            f"SL {rp(d.get('sl'))} di luar wick sweep + buffer, "
            f"TP1 {rp(d.get('tp1'))} partial 50% lalu BE, TP2 {rp(d.get('tp2'))}, "
            f"RR 1:{d.get('rr')}. Risiko 1 lot (100 saham) {rp(d.get('riskPerLotRp'))} "
            "sebelum fee/gap. Data tertunda ±10 menit — cek harga broker, "
            "jangan kejar bila sudah lari. Risiko tetap ada.")


def process_saham_decisions(state, decisions, now_iso, send_all):
    """Alert bertahap + ENTRY KUAT saham, dedup per dedupKey/zona dan
    satu alert entry per sektor per hari (satu risiko IHSG/sektor)."""
    sent = 0
    seen_sector_day = set()
    for d in decisions or []:
        sym = d.get("symbol") or d.get("pair")
        if not sym:
            continue
        text = saham_entry_text(d)
        if text:
            key = d.get("dedupKey") or f"saham:{sym}"
            sector_day = f"{d.get('sector')}:{str(now_iso)[:10]}"
            entries = state.setdefault("sahamEntries", {})
            if key in entries or sector_day in seen_sector_day \
                    or sector_day in entries:
                entries.setdefault(key, now_iso)
                continue
            seen_sector_day.add(sector_day)
            entries[key] = now_iso
            entries[sector_day] = now_iso
            send_all(text)
            sent += 1
            continue
        # Bertahap bukan entry: pakai teks anti-sweep bersama.
        stage = anti_sweep_stage_text(sym, d)
        if stage:
            _maybe_send_anti_sweep_stage(state, sym, d, now_iso, send_all)
    return sent


def fetch_crypto_decision(sym):
    """Keputusan Signal Crypto website (satu sumber Orderflow asli +
    anti-sweep). Fail-closed: gagal baca = None, alert entry crypto
    TIDAK dikirim."""
    return _fetch_signal_decision(sym, "/api/signal-crypto")


def _fetch_signal_decision(sym, path):
    try:
        token = _read_sync_token()
        if not token:
            return None
        req = urllib.request.Request(
            f"{SITE_URL}{path}",
            headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
        for row in data.get("rows") or []:
            if row.get("pair") == sym or row.get("symbol") == sym:
                return row
    except Exception as e:  # noqa: BLE001
        print(f"[alerts] validasi keputusan signal {sym} gagal: {e}", flush=True)
    return None


def forex_decision_allows(decision, direction, entry=None):
    """Hanya BUY/SELL KUAT website yang boleh jadi alert entry Telegram.
    Lemah/WAIT/zona tersentuh/harga lewat area = tahan."""
    if not decision or not decision.get("notifyEntry"):
        return False
    if decision.get("direction") != direction:
        return False
    if entry is not None and decision.get("entry") is not None:
        tol = max(abs(decision["entry"]) * 0.003, 1e-9)
        if abs(entry - decision["entry"]) > tol:
            return False
    return True



def anti_sweep_stage_text(sym, decision):
    """Alert bertahap anti-sweep Telegram: tunggu/tersapu/batal BUKAN
    perintah entry dan tanpa Entry/SL/TP. Hanya notifyEntry (ENTRY
    KUAT) yang boleh jadi alert entry, lewat jalur signal biasa."""
    if not decision:
        return None
    status = decision.get("status")
    anti = decision.get("antiSweep") or {}
    liq = anti.get("liquidityPrice")
    kind = anti.get("liquidityKind") or "area likuiditas"
    direction = decision.get("direction") or ""
    if status == "TUNGGU_SWEEP":
        return (f"TUNGGU SAPUAN LIQUIDITY — {sym} {direction}\n"
                f"SAPU LIQUIDITY DULU di {kind} {liq}. Belum entry; "
                "jangan limit dengan SL di titik likuiditas ramai.")
    if status == "SWEEP_SELESAI_TUNGGU_KONFIRMASI":
        return (f"LIQUIDITY TERSAPU - TUNGGU KONFIRMASI — {sym} {direction}\n"
                "Liquidity tersapu dan reclaim, displacement/MSS belum "
                "cukup. Belum entry.")
    if status == "BATAL":
        return (f"BATAL — {sym} setup anti-sweep gugur\n"
                "Candle tutup menembus invalidasi sesudah sweep. "
                "Jangan averaging/martingale, jangan kejar harga.")
    return None


def _maybe_send_anti_sweep_stage(state, sym, decision, now_iso, send_vip):
    text = anti_sweep_stage_text(sym, decision)
    if not text:
        return False
    anti = decision.get("antiSweep") or {}
    key = (f"{sym}:{decision.get('direction')}:{decision.get('zonePrice')}:"
           f"{decision.get('status')}")
    stages = state.setdefault("antiSweepStages", {})
    last = stages.get(key)
    # Dedup pair+arah+zona+status, cooldown 6 jam.
    try:
        from datetime import datetime, timezone
        now = datetime.fromisoformat(str(now_iso).replace("Z", "+00:00"))
        if last:
            prev = datetime.fromisoformat(str(last).replace("Z", "+00:00"))
            if (now - prev).total_seconds() < 6 * 3600:
                return False
    except Exception:
        pass
    stages[key] = now_iso
    send_vip(text)
    return True

def push_alert_history(payload):
    """Kirim satu alert yang baru terkirim ke POST /api/alerts (riwayat
    website, cap 100 FIFO). Best-effort: return True bila 200, False bila
    gagal — TIDAK PERNAH raise, gagal kirim tidak boleh merusak alert."""
    try:
        token = _read_sync_token()
        if not token:
            print("[alerts] SYNC_TOKEN tidak ditemukan, history dilewati", flush=True)
            return False
        req = urllib.request.Request(
            f"{SITE_URL}/api/alerts",
            data=json.dumps(_json_safe(payload)).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            ok = r.status == 200
            print(f"[alerts] history {payload.get('source')} {payload.get('symbol')} "
                  f"{'tersimpan' if ok else 'gagal'}", flush=True)
            return ok
    except Exception as e:  # noqa: BLE001
        print(f"[alerts] push history gagal: {e}", flush=True)
        return False


def push_news_lock(until_dt):
    """Kirim POST /api/ea/news-lock {until} — blackout pra-rilis berita
    besar: EA memveto entry baru sampai until_dt. Website hanya
    memperpanjang lock (max), tidak pernah memendekkan, dan diam tanpa
    alert/bell member. Best-effort: return True bila 200, False bila
    gagal — TIDAK PERNAH raise, token tidak pernah di-log."""
    try:
        token = _read_sync_token()
        if not token:
            print("[alerts] SYNC_TOKEN tidak ditemukan, news-lock dilewati", flush=True)
            return False
        req = urllib.request.Request(
            f"{SITE_URL}/api/ea/news-lock",
            data=json.dumps({"until": until_dt.isoformat()}).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200
    except Exception as e:  # noqa: BLE001
        print(f"[alerts] push news-lock gagal: {e}", flush=True)
        return False


def push_autopilot_status():
    """Kirim status autopilot paper ke POST /api/autopilot/status
    (kartu divisi Autopilot Crypto di /kantor-ai). Best-effort: return
    True bila 200, False bila gagal — TIDAK PERNAH raise, gagal kirim
    tidak boleh merusak scan/alert. Dibaca dari autopilot_state.json +
    trade paper terakhir di paper_trades.json."""
    try:
        token = _read_sync_token()
        if not token:
            return False
        try:
            with open(os.path.join(BASE, "autopilot_state.json")) as f:
                state = json.load(f)
        except Exception:
            state = {}
        last_trade = None
        try:
            with open(os.path.join(BASE, "paper_trades.json")) as f:
                trades = json.load(f)
            if isinstance(trades, list) and trades:
                t = trades[-1]
                last_trade = {
                    "symbol": t.get("symbol"),
                    "verdict": t.get("verdict"),
                    "result": t.get("result"),
                    "pnl_usd": t.get("pnl_usd"),
                    "closed_utc": t.get("closed_utc"),
                }
        except Exception:
            last_trade = None
        op = state.get("open_position") or None
        payload = {
            "enabled": bool(state.get("enabled", False)),
            "trades_today": state.get("trades_today", 0),
            "daily_pnl_usd": state.get("daily_pnl_usd", 0.0),
            "day": state.get("day", ""),
            "open_position": (
                {
                    "symbol": op.get("symbol"),
                    "verdict": op.get("verdict"),
                    "entry": op.get("entry"),
                    "tp": op.get("tp"),
                    "sl": op.get("sl"),
                }
                if isinstance(op, dict)
                else None
            ),
            "last_scan_utc": state.get("last_scan_utc"),
            "last_trade": last_trade,
        }
        req = urllib.request.Request(
            f"{SITE_URL}/api/autopilot/status",
            data=json.dumps(_json_safe(payload)).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            ok = r.status == 200
            print(f"[alerts] autopilot status {'terkirim' if ok else 'gagal'}", flush=True)
            return ok
    except Exception as e:  # noqa: BLE001
        print(f"[alerts] push autopilot gagal: {e}", flush=True)
        return False


def _fmt(v, dec):
    return f"{v:,.{dec}f}"


def _forex_alert_text(sym, verdict, ta, plan):
    """Satu pesan lengkap, dikirim sekali — TIDAK PERNAH diedit sesudahnya.
    Format rapi: judul + skor, satu nilai per baris, lalu peringatan.
    (Dulu ada garis "-" pemisah dan arah LONG/SHORT; dirapikan 2026-12-02:
    tanpa "-", arah BUY/SELL seperti yang member kenal.)"""
    score = ta.get("score")
    unit = "$" if sym == "XAU/USD" else "pips"
    direction = "🟢 BUY" if verdict == "LONG" else "🔴 SELL"
    return (
        f"🔔 ALERT FOREX — {sym} {direction}"
        + (f" (skor {score}/10)" if score is not None else "")
        + f"\nEntry: {plan.entry}"
        f"\nTP: {plan.tp} (+{plan.tp_dist} {unit})"
        f"\nSL: {plan.sl} (-{plan.sl_dist} {unit})"
        f"\nRR: 1:{plan.rr}"
        f"\nData: {ta.get('data_status', 'BASI')} · candle tutup {ta.get('candle_close') or '—'}"
        "\nBerlaku maks 4 jam sejak alert; sesudah itu BASI, jangan dikejar."
        "\n\n⚠️ Skor bukan probabilitas menang dan bukan jaminan profit. "
        "Sinyal bisa berubah/gugur. Jangan kejar harga; analisa lengkap di "
        f"website: {SITE_URL}/engine"
    )


def _sniper_alert_text(panel):
    """Sama: satu pesan lengkap, dikirim sekali, tanpa garis pemisah."""
    sig = panel["signal"]
    dec = panel["dec"]
    emoji = "🟢 BUY" if sig["direction"] == "BUY" else "🔴 SELL"
    return (
        f"🎯 ALERT ANALISA — {panel['symbol']} M30 {emoji} "
        f"({sig['bars_ago']} bars ago @ {sig['time_wib']})\n"
        f"Entry: {_fmt(sig['entry'], dec)}\n"
        f"SL: {_fmt(sig['sl'], dec)}\n"
        f"TP1: {_fmt(sig['tp1'], dec)} (+1R)\n"
        f"TP2: {_fmt(sig['tp2'], dec)} (+2R)\n"
        f"TP3: {_fmt(sig['tp3'], dec)} (+3R)\n"
        "\nBerlaku maks 4 jam sejak flip; sesudah itu BASI."
        "\n⚠️ Sinyal dari bar yang sudah tutup; harga bisa sudah bergerak. "
        "Bukan jaminan profit. "
        "Jangan kejar harga; detail lengkap di website: "
        f"{SITE_URL}/sniper"
    )


def _is_new(last, key, now_iso):
    """True bila belum pernah di-alert, atau kuncinya berubah, atau alert
    terakhir sudah lebih dari REALERT_AFTER_HOURS jam."""
    if not last:
        return True
    if last.get("key") != key:
        return True
    try:
        last_t = datetime.fromisoformat(last.get("alerted_at", ""))
        if last_t.tzinfo is None:
            last_t = last_t.replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - last_t
        # Timestamp masa depan/rusak tidak boleh mengunci dedup
        # selamanya: anggap baru (state akan ditimpa setelah kirim).
        if age < timedelta(minutes=-5) or age > timedelta(hours=REALERT_AFTER_HOURS):
            return True
    except Exception:
        return True
    return False


def _gugur_alert_text(sym, prev_verdict, prev_entry, price, flipped_to=None):
    """Pemberitahuan sinyal sebelumnya gugur — satu pesan, sekali kirim.
    flipped_to diisi verdict baru bila arah berbalik (alert sinyal baru
    menyusul sesudah pesan ini)."""
    prev_dir = "BUY" if prev_verdict == "LONG" else "SELL"
    if flipped_to:
        new_dir = "BUY" if flipped_to == "LONG" else "SELL"
        status = f"sekarang berbalik arah jadi {new_dir} (alert baru menyusul)"
    else:
        status = "sekarang WAIT / tidak valid lagi"
    text = (
        f"⚠️ SINYAL GUGUR — {sym}\n"
        f"Alert {prev_dir} sebelumnya"
        + (f" @ {prev_entry}" if prev_entry is not None else "")
        + f" sudah gugur: {status}."
    )
    if price is not None:
        text += f"\nHarga sekarang: {price}"
    text += (
        "\nJangan dipakai entry lagi ya bro."
        "\n\n📝 Signal Real-time — bukan jaminan profit. Analisa lengkap di "
        f"website: {SITE_URL}/engine"
    )
    return text


def _alert_age_hours(last, now=None):
    """Umur alert terakhir dalam jam; None bila tidak bisa dibaca.
    Negatif besar = alerted_at dari masa depan (state rusak)."""
    try:
        last_t = datetime.fromisoformat(last.get("alerted_at", ""))
        if last_t.tzinfo is None:
            last_t = last_t.replace(tzinfo=timezone.utc)
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return (now - last_t).total_seconds() / 3600
    except Exception:
        return None


def forex_transition(last, verdict, now=None):
    """Keputusan transisi sinyal forex untuk satu pair.

    Return salah satu:
    - "gugur": alert LONG/SHORT sebelumnya mati (verdict WAIT) dan masih
      segar -> kirim SATU alert gugur, lalu bersihkan state.
    - "clear": alert sebelumnya mati tapi sudah basi (>GUGUR_MAX_AGE_HOURS)
      -> bersihkan state diam-diam, tanpa alert.
    - "flip": arah berbalik LONG<->SHORT -> kirim alert gugur dulu,
      lalu alert sinyal baru seperti biasa.
    - "flip_stale": berbalik arah tapi alert lama sudah basi/rusak
      (umur >GUGUR_MAX_AGE_HOURS, masa depan, atau tak terbaca) ->
      bersihkan state diam-diam, sinyal baru tetap dievaluasi.
    - "none": tidak ada pemberitahuan gugur (termasuk verdict sama,
      WAIT tanpa alert sebelumnya, atau verdict tidak dikenal).
    """
    if not last or last.get("verdict") not in ("LONG", "SHORT"):
        return "none"
    age = _alert_age_hours(last, now)
    # State rusak (timestamp masa depan / tak terbaca) tidak boleh
    # memicu gugur dan tidak boleh mengunci state: bersihkan.
    broken = age is None or age < -5 / 60
    if verdict == "WAIT":
        if broken or age > GUGUR_MAX_AGE_HOURS:
            return "clear"
        return "gugur"
    if verdict in ("LONG", "SHORT") and verdict != last.get("verdict"):
        if broken or age > GUGUR_MAX_AGE_HOURS:
            return "flip_stale"
        return "flip"
    return "none"


def _push_gugur_history(sym, prev_verdict, prev_entry, flipped_to=None):
    """Sinyal gugur VIP ikut ke website. tier="vip": website wajib
    menggerbang history/notif ini hanya ke VIP aktif, sama seperti
    alert aslinya. Best-effort (tidak pernah raise)."""
    status = (f"sekarang berbalik arah jadi {'BUY' if flipped_to == 'LONG' else 'SELL'}"
              if flipped_to else "sekarang WAIT / tidak valid lagi")
    push_alert_history({
        "source": "gugur",
        "market": "crypto" if sym.upper().endswith("USDT") else "forex",
        "tier": "vip",
        "vip": True,
        "symbol": sym,
        "direction": "BUY" if prev_verdict == "LONG" else "SELL",
        "entry": prev_entry,
        "note": f"Sinyal VIP sebelumnya sudah gugur: {status}. Jangan dipakai entry lagi.",
    })


def _process_forex_result(state, sym, ta, plan, now_iso, send_all, targets_count,
                          news_blackout=False, send_vip=None, vip_targets_count=None):
    """Satu hasil scan forex: alert VIP SCALPING baru / gugur / flip.

    send_vip = pengirim KHUSUS VIP aktif (send_all hanya fallback untuk
    pemanggil lama/tes). Gugur dan sinyal baru sama-sama VIP-only.
    Anti-spam flip: state lama DIBERSIHKAN begitu gugur terkirim,
    SEBELUM menilai sinyal baru — dulu bila sinyal arah baru tidak
    lolos >=85, state lama tertinggal dan alert gugur terkirim ulang
    tiap scan 15 menit. plan None / data basi / blackout tidak pernah
    menyatakan sinyal gugur — data gagal bukan sinyal mati."""
    if not plan:
        return
    if (ta or {}).get("data_status") != "LIVE" or news_blackout:
        return
    send_vip = send_vip or send_all
    vip_count = targets_count if vip_targets_count is None else vip_targets_count
    state.setdefault("forex", {})
    last = state["forex"].get(sym)
    transition = forex_transition(last, plan.verdict)
    price = (ta or {}).get("price")
    if transition == "gugur":
        # Bersihkan DULU: walau kirim/history gagal, tidak ada gugur kedua.
        state["forex"].pop(sym, None)
        send_vip(_gugur_alert_text(sym, last.get("verdict"),
                                   last.get("entry"), price))
        _push_gugur_history(sym, last.get("verdict"), last.get("entry"))
        print(f"[alerts] forex {sym} {last.get('verdict')} GUGUR -> WAIT "
              f"-> {vip_count} chat VIP", flush=True)
        return
    if transition == "clear":
        state["forex"].pop(sym, None)
        print(f"[alerts] forex {sym} state basi/rusak {last.get('verdict')} "
              f"dibersihkan diam-diam (WAIT)", flush=True)
        return
    if plan.verdict not in ("LONG", "SHORT"):
        return
    # Signal yang sudah ter-alert tapi keputusan website tidak lagi KUAT
    # (verdict berbalik, zona tersentuh/terlewat, data basi) = gugur sekali.
    if last and transition == "none":
        decision = fetch_forex_decision(sym)
        if decision is not None and not forex_decision_allows(
                decision, "BUY" if plan.verdict == "LONG" else "SELL"):
            state["forex"].pop(sym, None)
            send_vip(_gugur_alert_text(sym, last.get("verdict"),
                                       last.get("entry"), price))
            _push_gugur_history(sym, last.get("verdict"), last.get("entry"))
            print(f"[alerts] forex {sym} GUGUR -> keputusan website "
                  f"{decision.get('status')} skor {decision.get('score')}",
                  flush=True)
            return
    if transition in ("flip", "flip_stale"):
        # State lama mati sekarang juga, apa pun hasil penilaian arah
        # baru di bawah (lolos/tidak/exception): satu gugur, tidak spam.
        state["forex"].pop(sym, None)
        if transition == "flip":
            send_vip(_gugur_alert_text(sym, last.get("verdict"),
                                       last.get("entry"), price,
                                       flipped_to=plan.verdict))
            _push_gugur_history(sym, last.get("verdict"), last.get("entry"),
                                flipped_to=plan.verdict)
            print(f"[alerts] forex {sym} {last.get('verdict')} GUGUR -> "
                  f"flip {plan.verdict} -> {vip_count} chat VIP", flush=True)
        else:
            print(f"[alerts] forex {sym} state basi/rusak {last.get('verdict')} "
                  f"dibersihkan diam-diam (flip {plan.verdict})", flush=True)
        last = None
    key = plan.verdict  # dedup verdict saja + cooldown 6 jam (_is_new)
    if not _is_new(last, key, now_iso):
        return
    if vip_count <= 0:
        # Tidak ada penerima VIP: jangan nilai/jurnal SIGNAL yang tidak
        # terkirim (akan mengotori signal_counts/korelasi) dan jangan
        # tandai state seolah sudah ter-alert.
        print(f"[alerts] forex {sym} {plan.verdict}: tidak ada subscriber VIP, "
              "penilaian VIP dilewati", flush=True)
        return
    # Gerbang VIP SCALPING: hanya skor >=85 (A+) yang jadi alert entry.
    # Di bawah itu WATCHLIST/NO_TRADE dijurnal, tidak di-push ke member.
    try:
        import vip_signal
        vip = vip_signal.assess_and_journal(
            sym, 1 if plan.verdict == "LONG" else -1, is_crypto=False,
            news_clear=not news_blackout)
    except Exception:
        traceback.print_exc()
        return
    if vip.get("classification") != "SIGNAL" or not vip.get("signal_json"):
        print(f"[alerts] forex {sym} {plan.verdict} skor scalping "
              f"{vip.get('score')}/100 -> {vip.get('classification')}, tanpa alert entry",
              flush=True)
        return
    # Gerbang satu sumber: skor scalping >=85 saja tidak cukup; wajib
    # BUY/SELL KUAT Orderflow+Data CME website di zona yang sama.
    decision = fetch_forex_decision(sym)
    sig_entry = (vip["signal_json"].get("entry_zone") or [None, None])
    sig_mid = (sum(sig_entry) / 2) if all(v is not None for v in sig_entry) else None
    if not forex_decision_allows(decision, sig_direction := (
            "BUY" if plan.verdict == "LONG" else "SELL"), sig_mid):
        _maybe_send_anti_sweep_stage(state, sym, decision, now_iso, send_vip)
        print(f"[alerts] forex {sym} {sig_direction} ditahan: keputusan "
              f"website {decision.get('status') if decision else 'tidak terbaca'} "
              f"skor {decision.get('score') if decision else '-'} — "
              "bukan signal kuat Orderflow/Data CME", flush=True)
        return
    import scalping as _sc
    sig = vip["signal_json"]
    dec = 2 if sym in ("USD/JPY", "XAU/USD") else 4
    send_vip(_sc.format_vip_text(sig, dec=dec),
             buttons=_sc.inline_buttons(vip["sig_id"]))
    # Satu payload: history website + state dari signal_json yang sama
    # dengan teks Telegram (level, skor, expiry identik).
    payload = _sc.history_payload(sig, vip.get("sig_id"))
    state["forex"][sym] = {"key": key, "verdict": plan.verdict,
                           "entry": payload["entry"], "alerted_at": now_iso,
                           "sig_id": vip.get("sig_id"),
                           "expires_at": payload["expires_at"]}
    print(f"[alerts] forex {sym} VIP SCALP {sig['direction']} skor {sig['score']}/100 "
          f"@{payload['entry']} -> {vip_count} chat VIP", flush=True)
    push_alert_history(payload)


def _process_crypto_result(state, sym, cx, now_iso, send_vip, vip_targets_count,
                           news_blackout=False):
    """Satu hasil scan crypto: VIP SCALPING baru / gugur / flip, pola
    sama dengan forex. Dulu crypto tidak pernah masuk history website
    dan flip/WAIT tidak pernah menggugurkan state (alert lama
    menggantung, arah baru tanpa pemberitahuan gugur)."""
    if not cx or cx.get("verdict") not in ("LONG", "SHORT", "WAIT"):
        return
    state.setdefault("crypto", {})
    last = state["crypto"].get(sym)
    transition = forex_transition(last, cx["verdict"])
    price = cx.get("price")
    if transition == "gugur":
        state["crypto"].pop(sym, None)
        send_vip(_gugur_alert_text(sym, last.get("verdict"),
                                   last.get("entry"), price))
        _push_gugur_history(sym, last.get("verdict"), last.get("entry"))
        print(f"[alerts] crypto {sym} {last.get('verdict')} GUGUR -> WAIT "
              f"-> {vip_targets_count} chat VIP", flush=True)
        return
    if transition == "clear":
        state["crypto"].pop(sym, None)
        print(f"[alerts] crypto {sym} state basi/rusak dibersihkan diam-diam",
              flush=True)
        return
    if cx["verdict"] not in ("LONG", "SHORT"):
        return
    if transition in ("flip", "flip_stale"):
        state["crypto"].pop(sym, None)
        if transition == "flip":
            send_vip(_gugur_alert_text(sym, last.get("verdict"),
                                       last.get("entry"), price,
                                       flipped_to=cx["verdict"]))
            _push_gugur_history(sym, last.get("verdict"), last.get("entry"),
                                flipped_to=cx["verdict"])
            print(f"[alerts] crypto {sym} {last.get('verdict')} GUGUR -> "
                  f"flip {cx['verdict']} -> {vip_targets_count} chat VIP",
                  flush=True)
        last = None
    if vip_targets_count <= 0:
        print(f"[alerts] crypto {sym} {cx['verdict']}: tidak ada subscriber "
              "VIP, penilaian VIP dilewati", flush=True)
        return
    import scalping as _sc
    import vip_signal
    vip = vip_signal.assess_and_journal(
        sym, 1 if cx["verdict"] == "LONG" else -1,
        is_crypto=True, news_clear=not news_blackout)
    if vip.get("classification") != "SIGNAL" or not vip.get("signal_json"):
        print(f"[alerts] crypto {sym} skor scalping {vip.get('score')}/100 "
              f"-> {vip.get('classification')}, tanpa alert entry", flush=True)
        return
    sig = vip["signal_json"]
    # Gerbang satu sumber crypto: skor scalping >=85 saja tidak cukup;
    # wajib ENTRY KUAT anti-sweep website (sweep+reclaim+displacement
    # + delta/CVD/orderbook asli searah). Belum sweep = alert bertahap
    # SAPU LIQUIDITY DULU, bukan alert entry. Fail-closed.
    decision = fetch_crypto_decision(sym)
    sig_entry = (sig.get("entry_zone") or [None, None])
    sig_mid = (sum(sig_entry) / 2) if all(v is not None for v in sig_entry) else None
    if not forex_decision_allows(decision, vip["direction"], sig_mid):
        _maybe_send_anti_sweep_stage(state, sym, decision, now_iso, send_vip)
        print(f"[alerts] crypto {sym} {vip['direction']} ditahan: keputusan "
              f"website {decision.get('status') if decision else 'tidak terbaca'} "
              f"skor {decision.get('score') if decision else '-'} — "
              "bukan ENTRY KUAT anti-sweep", flush=True)
        return
    # Angka Telegram/history = keputusan kanonis persis.
    entry = decision["entry"]
    sig = {**sig, "entry_zone": [entry, entry],
           "stop_loss": decision["sl"],
           "take_profits": [t for t in (decision.get("tp1"), decision.get("tp2")) if t],
           "risk_reward": decision.get("rr") or sig.get("risk_reward"),
           "score": max(sig["score"], decision.get("score") or 0)}
    key = f"{vip['direction']}|{vip['sig_id']}"
    if not _is_new(last, key, now_iso):
        return
    send_vip(_sc.format_vip_text(sig, dec=2),
             buttons=_sc.inline_buttons(vip["sig_id"]))
    payload = _sc.history_payload(sig, vip.get("sig_id"))
    state["crypto"][sym] = {
        "key": key, "verdict": cx["verdict"],
        "entry": payload["entry"], "alerted_at": now_iso,
        "sig_id": vip.get("sig_id"), "expires_at": payload["expires_at"]}
    print(f"[alerts] crypto {sym} VIP SCALP {vip['direction']} "
          f"skor {vip['score']}/100 -> {vip_targets_count} chat VIP", flush=True)
    push_alert_history(payload)


def scan_and_alert(send_text, members):
    """Satu putaran scan: forex + sniper, kirim alert baru ke subscriber,
    push snapshot sniper XAU/USD ke website. Tidak pernah raise."""
    # --- Blackout pra-rilis (news-lock EA) ---
    # Jalan PERTAMA dan terlepas dari ada/tidaknya subscriber: yang
    # dilindungi EA dari spike berita (FOMC/CPI/dll), bukan penerima
    # alert. Best-effort, tidak pernah crash loop.
    news_blackout = False
    try:
        import fundamental_alert
        fundamental_alert.check_news_blackout(push_news_lock)
        # Alert entry baru juga ditahan selama blackout event USD besar:
        # spike berita bukan setup teknikal yang bisa dipercaya.
        events = fundamental_alert.fetch_ff_calendar()
        now_wib = datetime.now(timezone.utc) + timedelta(hours=7)
        news_blackout = bool(fundamental_alert.blackout_due(
            events, now_wib.replace(tzinfo=fundamental_alert.WIB)))
        if news_blackout:
            print("[alerts] blackout berita: alert entry baru ditahan", flush=True)
    except Exception:
        traceback.print_exc()

    from forex_ta_engine import analyse_symbol_forex_v2 as analyse_forex
    from sniper import build_sniper_panel

    state = load_alert_state()
    now_iso = datetime.now(timezone.utc).isoformat()
    targets = sorted(active_subscriber_ids(members))
    # VIP SCALPING hanya ke VIP aktif + owner; Pro tidak ikut.
    vip_targets = sorted(vip_subscriber_ids(members))
    if not targets:
        print("[alerts] tidak ada subscriber aktif, scan dilewati", flush=True)
        # Status autopilot tetap di-push: kartu /kantor-ai butuh datanya
        # walau sedang tidak ada subscriber alert.
        push_autopilot_status()
        return

    def _send_all(text, buttons=None):
        for chat_id in targets:
            try:
                send_text(chat_id, text, buttons=buttons)
            except Exception:
                traceback.print_exc()

    def _send_vip(text, buttons=None):
        for chat_id in vip_targets:
            try:
                send_text(chat_id, text, buttons=buttons)
            except Exception:
                traceback.print_exc()

    # --- Skenario News pra-rilis (60/15 menit): alert BUY/SELL + jaring
    # limit SEBELUM rilis, jalan juga saat blackout (memang untuk itu).
    try:
        import fundamental_alert
        fundamental_alert.check_pre_release_alert(_send_all)
    except Exception:
        traceback.print_exc()

    # --- Forex (paralel, 4 pair) ---
    try:
        import yaml
        with open(os.path.join(BASE, "config.yaml")) as f:
            config = yaml.safe_load(f)
        pairs = ((config.get("forex") or {}).get("pairs")
                 or ["EUR/USD", "GBP/USD", "USD/JPY", "XAU/USD"])
    except Exception:
        pairs = ["EUR/USD", "GBP/USD", "USD/JPY", "XAU/USD"]

    def _one_fx(sym):
        try:
            txt, ta, plan = analyse_forex(sym, "15m")
            return sym, ta, plan
        except Exception as e:  # noqa: BLE001
            print(f"[alerts] forex {sym} gagal: {e}", flush=True)
            return sym, None, None

    with ThreadPoolExecutor(max_workers=4) as ex:
        fx_results = list(ex.map(_one_fx, pairs))
    for sym, ta, plan in fx_results:
        _process_forex_result(state, sym, ta, plan, now_iso,
                              _send_all, len(targets),
                              news_blackout=news_blackout,
                              send_vip=_send_vip,
                              vip_targets_count=len(vip_targets))

    # --- Crypto VIP SCALPING (BTC/ETH; korelasi grup dicek di mesin) ---
    # WAIT ikut diproses supaya sinyal crypto lama bisa gugur sekali
    # dan state-nya bersih (bukan hanya LONG/SHORT yang dinilai).
    if not news_blackout:
        try:
            from ta import analyse as _cx_analyse
            for sym in ("BTC/USDT", "ETH/USDT"):
                try:
                    cx = _cx_analyse(sym, "15m")
                    _process_crypto_result(state, sym, cx, now_iso, _send_vip,
                                           len(vip_targets),
                                           news_blackout=news_blackout)
                except Exception:
                    traceback.print_exc()
        except Exception:
            traceback.print_exc()

    # --- Sniper (XAU/USD + EUR/USD) ---
    for sym in SNIPER_ALERT_SYMBOLS:
        try:
            panel = build_sniper_panel(sym)
        except Exception as e:  # noqa: BLE001
            print(f"[alerts] sniper {sym} gagal: {e}", flush=True)
            continue
        if sym in SNIPER_SNAPSHOT_SYMBOLS:
            push_sniper_snapshot(panel)
        sig = panel.get("signal")
        if not sig or news_blackout:
            continue
        # Hanya flip segar yang di-alert; setup lama tidak dikirim ulang
        # seolah baru (mis. setelah state hilang / bot restart).
        if panel.get("data_status") != "LIVE" or sig.get("bars_ago", 99) > 2:
            continue
        key = f"{sig['direction']}|{sig.get('time_utc')}"  # dedup per setup
        if not _is_new(state["sniper"].get(sym), key, now_iso):
            continue
        # Persiapan Entry forex juga wajib KUAT menurut Orderflow+Data
        # CME website; flip teknikal saja tidak cukup untuk alert entry.
        decision = fetch_forex_decision(sym)
        if not forex_decision_allows(decision, sig["direction"], sig["entry"]):
            print(f"[alerts] sniper {sym} {sig['direction']} ditahan: "
                  f"keputusan website "
                  f"{decision.get('status') if decision else 'tidak terbaca'}",
                  flush=True)
            continue
        _send_all(_sniper_alert_text(panel))
        state["sniper"][sym] = {"key": key, "direction": sig["direction"],
                                "entry": sig["entry"], "alerted_at": now_iso}
        print(f"[alerts] sniper {sym} {sig['direction']} @{sig['entry']} -> {len(targets)} chat", flush=True)
        push_alert_history({
            "source": "sniper",
            "symbol": sym,
            "direction": sig["direction"],
            "score": None,
            "entry": sig["entry"],
            "tp": sig["tp1"],
            "tp2": sig["tp2"],
            "tp3": sig["tp3"],
            "sl": sig["sl"],
            "rr": "1:1",
            "note": "Sinyal dari bar tutup yang segar. Berlaku maks 4 jam sejak flip; bukan jaminan profit. Jangan kejar harga.",
        })

    # --- Saham IDX anti-sweep (keputusan website, fail-closed) ---
    try:
        process_saham_decisions(state, fetch_saham_decisions(),
                                now_iso, _send_all)
    except Exception:
        traceback.print_exc()

    save_alert_state(state)
    # --- Fundamental (Actual vs Forecast, FRED + ForexFactory) ---
    # Best-effort, tidak pernah crash loop: modul menangkap semua error
    # di dalamnya, tapi tetap dibungkus di sini. Tanpa FRED_API_KEY modul
    # skip diam-diam (log sekali per proses).
    try:
        import fundamental_alert
        fundamental_alert.check_and_alert(_send_all, push_alert_history)
    except Exception:
        traceback.print_exc()
    # --- Shock (gerakan harga besar crypto + emas, konteks berita) ---
    # Best-effort, tidak pernah crash loop: modul menangkap semua error
    # di dalamnya, tapi tetap dibungkus di sini. Shock BUKAN sinyal
    # entry dan TIDAK PERNAH memicu trade — hanya memberitahu member
    # ada guncangan + konteks beritanya + bacaan TA saat itu.
    try:
        import shock_alert
        shock_alert.check_and_alert(_send_all, push_alert_history)
    except Exception:
        traceback.print_exc()
    # --- Big Money (zona buyer/seller, LP sweep, verdict) ---
    # Trigger dari website, sama dengan lonceng. MATI secara default:
    # hanya jalan bila env BIG_MONEY_TELEGRAM=1 di proses poller.
    try:
        import big_money_alert
        big_money_alert.check_and_alert(_send_all)
    except Exception:
        traceback.print_exc()
    # Status autopilot paper untuk kartu /kantor-ai (best-effort).
    push_autopilot_status()


def alert_loop(send_text, get_members, interval_minutes=15):
    """Loop background (thread daemon dari poller): scan tiap interval."""
    print(f"[alerts] loop jalan, scan tiap {interval_minutes} mnt", flush=True)
    while True:
        try:
            check_new_members(send_text, get_members())
            scan_and_alert(send_text, get_members())
        except Exception:
            traceback.print_exc()
        time.sleep(interval_minutes * 60)
