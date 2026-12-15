#!/usr/bin/env bash
# Sync member E.C.T dari aplikasi Vercel ke members.json poller Telegram.
# Dijalankan oleh cron telegram-members-sync tiap 5 menit.
# Menggantikan jalur lama (artifact action listmembers) yang rusak sejak 2026-11-30.
#
# SYNC_TOKEN dibaca dari ~/workspace/ect-vercel/.env.production.local
# (file chmod 600). Token TIDAK PERNAH di-print ke stdout/log.
# members.json hanya ditimpa kalau HTTP 200 DAN body JSON ok:true,
# lewat tulis atomik (temp file + mv). Kalau gagal, file lama dibiarkan.
set -u

BASE="$HOME/workspace/trading-bot"
ENV_FILE="$HOME/workspace/ect-vercel/.env.production.local"
URL="https://www.enigmacircletrade.web.id/api/sync/members"
OUT="$BASE/members.json"
LOG="$BASE/sync_members_vercel.log"
TS="$(date '+%Y-%m-%d %H:%M:%S %Z')"

log() { printf '%s %s\n' "$TS" "$*" >> "$LOG"; }

TOKEN="$(grep -E '^SYNC_TOKEN=' "$ENV_FILE" 2>/dev/null | cut -d= -f2- | tr -d '\r\n')"
if [ -z "$TOKEN" ]; then
  log "FAIL token SYNC_TOKEN tidak ditemukan di .env.production.local"
  exit 1
fi

TMP="$(mktemp "$BASE/.members.json.tmp.XXXXXX")" || { log "FAIL tidak bisa buat temp file"; exit 1; }

HTTP="$(curl -sS -o "$TMP" -w '%{http_code}' --max-time 30 \
  -H "Authorization: Bearer $TOKEN" "$URL" 2>/dev/null)"
CURL_RC=$?
if [ "$CURL_RC" -ne 0 ]; then
  rm -f "$TMP"
  log "FAIL curl rc=$CURL_RC"
  exit 1
fi
if [ "$HTTP" != "200" ]; then
  # Catat cuplikan body error (maks 300 char, satu baris) supaya penyebab
  # bisa dibedakan: env SYNC_TOKEN hilang vs error database di server.
  # Body non-200 endpoint ini hanya pesan error, bukan data member;
  # token tidak pernah ikut tertulis.
  SNIPPET="$(head -c 300 "$TMP" 2>/dev/null | tr '\r\n\t' '   ' | sed 's/  */ /g')"
  rm -f "$TMP"
  log "FAIL http=$HTTP body=${SNIPPET:-<kosong>}"
  exit 1
fi
if ! python3 - "$TMP" <<'PYEOF'
import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
if not d.get("ok") or not isinstance(d.get("members"), list):
    sys.exit(1)
sys.exit(0)
PYEOF
then
  rm -f "$TMP"
  log "FAIL http=200 tapi body bukan JSON ok:true"
  exit 1
fi

if ! mv "$TMP" "$OUT"; then
  rm -f "$TMP"
  log "FAIL mv ke members.json gagal"
  exit 1
fi
COUNT="$(python3 -c "import json; print(len(json.load(open('$OUT'))['members']))" 2>/dev/null || echo '?')"
log "OK http=200 members=$COUNT"
exit 0
