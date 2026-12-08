import ea_token_alert as eta

NOW = 1_800_000_000_000
M = lambda **kw: {"tier": "vip", "status": "aktif", "telegram_id": "123",
                  "telegram_username": "owner1", **kw}

# decide: missing lama -> DM sekali, episode sama diam
a, s = eta.decide(M(ea_token_state="missing", ea_heartbeat_at=NOW - 20 * 60000), {}, NOW)
assert a == "missing" and s["notified_missing_for"] == NOW - 20 * 60000
a, _ = eta.decide(M(ea_token_state="missing", ea_heartbeat_at=NOW - 20 * 60000), s, NOW + 300000)
assert a is None, "episode sama tidak diulang"
# missing baru sebentar -> diam
a, _ = eta.decide(M(ea_token_state="missing", ea_heartbeat_at=NOW - 60000), {}, NOW)
assert a is None
# belum pernah terhubung -> diam (tidak spam member baru)
a, _ = eta.decide(M(ea_token_state="missing", ea_heartbeat_at=None), {}, NOW)
assert a is None
# pulih setelah notified -> DM installed sekali
a, s2 = eta.decide(M(ea_token_state="installed", ea_heartbeat_at=NOW), s, NOW)
assert a == "installed" and s2["notified_missing_for"] is None
a, _ = eta.decide(M(ea_token_state="installed", ea_heartbeat_at=NOW), s2, NOW)
assert a is None

# check_once: hanya VIP aktif, dedupe antar run
sent = []
members = [M(ea_token_state="missing", ea_heartbeat_at=NOW - 20 * 60000),
           M(tier="pro", telegram_username="pro1", telegram_id="124",
             ea_token_state="missing", ea_heartbeat_at=NOW - 20 * 60000)]
eta.STATE_FILE = "/tmp/ea_token_alert_state_test.json"
import os
if os.path.exists(eta.STATE_FILE):
    os.remove(eta.STATE_FILE)
eta.check_once(lambda cid, t: sent.append((cid, t)), lambda: members, NOW)
assert len(sent) == 1 and "Token EA tidak terpasang" in sent[0][1]
eta.check_once(lambda cid, t: sent.append((cid, t)), lambda: members, NOW + 300000)
assert len(sent) == 1, "run berikutnya diam"
members[0] = M(ea_token_state="installed", ea_heartbeat_at=NOW + 600000)
eta.check_once(lambda cid, t: sent.append((cid, t)), lambda: members, NOW + 600000)
assert len(sent) == 2 and "Token EA sudah terpasang" in sent[1][1]
print("SEMUA TES LOLOS")
