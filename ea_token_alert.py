"""DM Telegram status token EA (sekali per episode).

Sumber: members.json hasil sync website — field ea_token_state
("installed"/"missing", simpulan heartbeat) + ea_heartbeat_at (ms epoch
heartbeat terakhir, boleh None). Hanya member VIP aktif yang pernah
terhubung (heartbeat_at ada) yang di-DM: token terindikasi tidak
terpasang >10 menit -> satu DM; pulih -> satu DM. Member yang belum
pernah terhubung tidak di-spam. Isi DM tidak pernah memuat token.
"""
import json
import os
import time

BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, "ea_token_alert_state.json")
STALE_MS = 10 * 60 * 1000

MSG_MISSING = (
    "⚠️ *Token EA tidak terpasang / tidak valid*\n"
    "EA kamu berhenti melapor ke website — token bridge mungkin belum "
    "terpasang, sudah diregenerasi, atau MT5/VPS mati.\n"
    "Cara beresin: website menu EA Robot → regenerasi token bila perlu → "
    "paste ke InpBridgeToken di Inputs MT5 → klik Mulai EA."
)
MSG_INSTALLED = (
    "✅ *Token EA sudah terpasang*\n"
    "EA kamu kembali melapor ke website — token bridge terpasang & valid."
)


def decide(member, prev, now_ms):
    """(aksi, state_baru): aksi None | 'missing' | 'installed'."""
    state = member.get("ea_token_state")
    hb = member.get("ea_heartbeat_at")
    prev = prev or {}
    if state == "installed":
        if prev.get("notified_missing_for") is not None:
            return "installed", {"notified_missing_for": None}
        return None, prev
    if state == "missing" and isinstance(hb, (int, float)):
        if now_ms - hb > STALE_MS and prev.get("notified_missing_for") != hb:
            return "missing", {"notified_missing_for": hb}
    return None, prev


def _load_state():
    try:
        with open(STATE_FILE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_FILE)


def check_once(send_text, load_members, now_ms=None):
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    state = _load_state()
    changed = False
    for m in load_members():
        if m.get("tier") != "vip" or m.get("status") != "aktif" or m.get("suspended"):
            continue
        tid = m.get("telegram_id")
        if not tid:
            continue
        try:
            chat_id = int(tid)
        except Exception:
            continue
        key = str(m.get("telegram_username") or chat_id)
        action, new_prev = decide(m, state.get(key), now_ms)
        if new_prev != state.get(key):
            state[key] = new_prev
            changed = True
        if action == "missing":
            send_text(chat_id, MSG_MISSING)
        elif action == "installed":
            send_text(chat_id, MSG_INSTALLED)
    if changed:
        _save_state(state)


def alert_loop(send_text, load_members):
    while True:
        try:
            check_once(send_text, load_members)
        except Exception:
            pass
        time.sleep(300)
