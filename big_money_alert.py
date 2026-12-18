"""Alert Telegram Big Money (zona buyer/seller menunggu, LP sweep, verdict).

Sumber: GET /api/sync/big-money di website (Bearer SYNC_TOKEN, dibaca dari
.env.production.local seperti sync member) — trigger yang sama persis dengan
notifikasi lonceng website, satu jalur angka, tidak dihitung ulang di sini.

- Penerima: member aktif Pro/VIP + owner, dikurangi opt-out (dipegang
  alerts.scan_and_alert lewat _send_all).
- Anti-spam: cooldown 6 jam per kind trigger (state big_money_state.json,
  file state TIDAK PERNAH di-commit), sama seperti lonceng website.
- GERBANG: mati secara default. Hanya jalan bila env BIG_MONEY_TELEGRAM=1
  di proses poller. Menyalakannya = deploy endpoint website dulu, lalu set
  env + restart poller.
- Best-effort: TIDAK PERNAH raise, gagal fetch tidak merusak alert loop.
- Bukan sinyal entry/jaminan profit — teks trigger dari website sudah
  memuat peringatan validasi setup.
"""

from __future__ import annotations

import json
import os
import traceback
import urllib.request
from datetime import datetime, timezone

BASE = os.path.expanduser("~/workspace/trading-bot")
STATE_FILE = os.path.join(BASE, "big_money_state.json")
ENV_FILE = os.path.expanduser("~/workspace/ect-vercel/.env.production.local")
SITE_URL = "https://www.enigmacircletrade.web.id"
COOLDOWN_HOURS = 6


def enabled() -> bool:
    return os.environ.get("BIG_MONEY_TELEGRAM", "").strip() == "1"


def _read_sync_token() -> str:
    """SYNC_TOKEN dari .env.production.local. TIDAK PERNAH di-print."""
    try:
        with open(ENV_FILE) as f:
            for line in f:
                line = line.strip()
                if line.startswith("SYNC_TOKEN="):
                    return line.split("=", 1)[1].strip().strip("\"'")
    except Exception:
        pass
    return ""


def fetch_triggers() -> list:
    """Trigger big money dari website; [] bila gagal/tidak ada."""
    token = _read_sync_token()
    if not token:
        print("[big-money] SYNC_TOKEN tidak ditemukan, dilewati", flush=True)
        return []
    req = urllib.request.Request(
        f"{SITE_URL}/api/sync/big-money",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    if not data.get("ok"):
        return []
    out = []
    for t in data.get("triggers") or []:
        if isinstance(t, dict) and t.get("kind") and t.get("title"):
            out.append({"kind": str(t["kind"]), "title": str(t["title"]),
                        "body": str(t.get("body") or "")})
    return out


def _load_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    tmp = f"{STATE_FILE}.tmp.{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)


def fresh_triggers(triggers, state, now_ts):
    """Trigger yang lolos cooldown 6 jam per kind. Murni, untuk tes."""
    fresh = []
    for t in triggers:
        last = state.get(t["kind"])
        if last is not None and now_ts - float(last) < COOLDOWN_HOURS * 3600:
            continue
        fresh.append(t)
    return fresh


def format_text(t) -> str:
    return (f"👁️ {t['title']}\n\n{t['body']}\n\n"
            f"Buka Orderflow: {SITE_URL}/orderflow")


def check_and_alert(send_all, fetch=None, now_ts=None) -> int:
    """Satu putaran: fetch trigger, kirim yang fresh, catat state.
    Return jumlah terkirim. Tidak pernah raise."""
    if not enabled():
        return 0
    try:
        triggers = (fetch or fetch_triggers)()
        if not triggers:
            return 0
        now = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
        state = _load_state()
        fresh = fresh_triggers(triggers, state, now)
        for t in fresh:
            send_all(format_text(t))
            state[t["kind"]] = now
        if fresh:
            # Buang state basi >7 hari supaya file tidak tumbuh terus.
            state = {k: v for k, v in state.items()
                     if now - float(v) < 7 * 24 * 3600}
            _save_state(state)
            print(f"[big-money] {len(fresh)} alert terkirim", flush=True)
        return len(fresh)
    except Exception:
        traceback.print_exc()
        return 0
