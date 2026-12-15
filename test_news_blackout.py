"""Tes blackout pra-rilis (fundamental_alert.check_news_blackout +
alerts.push_news_lock).

Skenario asal: news-lock EA lama reaktif (60 mnt SETELAH alert
fundamental) dan FOMC tidak pernah memicunya, jadi EA bisa entry
semenit sebelum FOMC/CPI dan kena spike. Blackout memasang lock mulai
<=60 menit sebelum rilis event USD allowlist (EVENT_MAP + trio FOMC)
sampai 90 menit sesudahnya, sekali per event (dedup), best-effort.

POST selalu di-mock — tes ini TIDAK PERNAH menyentuh production.
"""

import json
import os
import tempfile
import unittest
import urllib.request
from datetime import datetime, timedelta
from unittest import mock

import alerts
import fundamental_alert as fa

# Kamis 10 Des 2026 01:00 WIB — 60 menit sebelum FOMC 02:00 WIB.
NOW = datetime(2026, 12, 10, 1, 0, tzinfo=fa.WIB)


def _ev(title, release, country="USD", impact="High"):
    return {"title": title, "country": country, "impact": impact,
            "date": release.strftime("%m-%d-%Y"), "time_raw": "7:00pm",
            "forecast": "", "previous": "", "release_wib": release}


class BlackoutTest(unittest.TestCase):
    def setUp(self):
        self.tmpd = tempfile.mkdtemp(prefix="blackout_test_")
        patcher = mock.patch.object(
            fa, "STATE_FILE",
            os.path.join(self.tmpd, "fundamental_state.json"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.posts = []

        def _post(until):
            self.posts.append(until)
            return True

        self.post = _post

    def _run(self, events, now=NOW, post=None):
        return fa.check_news_blackout(post or self.post, now=now,
                                      events=events)

    # --- jendela -----------------------------------------------------------
    def test_event_in_59_minutes_locks_until_release_plus_90(self):
        rel = NOW + timedelta(minutes=59)
        out = self._run([_ev("CPI m/m", rel)])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0], rel + timedelta(minutes=90))
        self.assertEqual(out["locked"], ["CPI m/m"])

    def test_event_exactly_60_minutes_ahead_locks(self):
        rel = NOW + timedelta(minutes=60)
        self._run([_ev("CPI m/m", rel)])
        self.assertEqual(len(self.posts), 1)

    def test_event_in_61_minutes_no_lock(self):
        rel = NOW + timedelta(minutes=61)
        out = self._run([_ev("CPI m/m", rel)])
        self.assertEqual(self.posts, [])
        self.assertEqual(out["locked"], [])

    def test_event_just_released_within_tail_locks(self):
        rel = NOW - timedelta(minutes=5)
        self._run([_ev("Non-Farm Employment Change", rel)])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0], rel + timedelta(minutes=90))

    def test_event_past_tail_no_lock(self):
        rel = NOW - timedelta(minutes=91)
        out = self._run([_ev("Non-Farm Employment Change", rel)])
        self.assertEqual(self.posts, [])
        self.assertEqual(out["locked"], [])

    # --- allowlist ---------------------------------------------------------
    def test_fomc_trio_matched_one_post_until_farthest(self):
        fomc = NOW + timedelta(minutes=60)          # 02:00 WIB
        press = NOW + timedelta(minutes=90)         # 02:30 WIB
        # Scan 01:00: trio 02:00 masuk jendela, press conf belum (90 mnt).
        out = self._run([
            _ev("Federal Funds Rate", fomc),
            _ev("FOMC Statement", fomc),
            _ev("FOMC Economic Projections", fomc),
            _ev("FOMC Press Conference", press),
        ])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0], fomc + timedelta(minutes=90))
        self.assertEqual(sorted(out["locked"]),
                         ["FOMC Statement", "Federal Funds Rate"])
        # Scan 01:30: press conf masuk jendela -> lock diperpanjang.
        out2 = self._run([_ev("FOMC Press Conference", press)],
                         now=NOW + timedelta(minutes=30))
        self.assertEqual(len(self.posts), 2)
        self.assertEqual(self.posts[1], press + timedelta(minutes=90))
        self.assertEqual(out2["locked"], ["FOMC Press Conference"])

    def test_title_matching_robust_case_and_spaces(self):
        rel = NOW + timedelta(minutes=30)
        self._run([_ev("  fomc   statement ", rel)])
        self.assertEqual(len(self.posts), 1)

    def test_non_allowlist_low_impact_ignored(self):
        rel = NOW + timedelta(minutes=30)
        out = self._run([_ev("NFIB Small Business Index", rel,
                             impact="Low")])
        self.assertEqual(self.posts, [])
        self.assertEqual(out["locked"], [])

    def test_non_allowlist_high_impact_ignored(self):
        # ISM tidak di allowlist (tidak ada di EVENT_MAP, bukan trio FOMC).
        rel = NOW + timedelta(minutes=30)
        out = self._run([_ev("ISM Manufacturing PMI", rel, impact="High")])
        self.assertEqual(self.posts, [])
        self.assertEqual(out["locked"], [])

    def test_non_usd_ignored(self):
        rel = NOW + timedelta(minutes=30)
        out = self._run([_ev("CPI m/m", rel, country="EUR")])
        self.assertEqual(self.posts, [])
        self.assertEqual(out["locked"], [])

    def test_allowlist_low_impact_still_locks(self):
        # ADP ditandai "Low" oleh FF tapi ada di EVENT_MAP: allowlist
        # adalah gerbangnya, impact hanya metadata (sama seperti alert
        # fundamental).
        rel = NOW + timedelta(minutes=30)
        self._run([_ev("ADP Non-Farm Employment Change", rel, impact="Low")])
        self.assertEqual(len(self.posts), 1)

    def test_event_without_release_time_ignored(self):
        ev = _ev("CPI m/m", NOW + timedelta(minutes=30))
        ev["release_wib"] = None
        out = self._run([ev])
        self.assertEqual(self.posts, [])
        self.assertEqual(out["locked"], [])

    # --- dedup + kegagalan ---------------------------------------------------
    def test_dedup_second_scan_no_repost(self):
        rel = NOW + timedelta(minutes=45)
        evs = [_ev("CPI m/m", rel)]
        self._run(evs)
        out = self._run(evs, now=NOW + timedelta(minutes=15))
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(out["locked"], [])
        self.assertEqual(out["dedup"], ["CPI m/m"])
        # State dedup benar-benar tersimpan di file.
        st = fa.load_fund_state()
        self.assertEqual(len(st["blackout"]), 1)

    def test_post_failure_not_deduped_retries_next_scan(self):
        rel = NOW + timedelta(minutes=45)
        evs = [_ev("CPI m/m", rel)]
        out = self._run(evs, post=lambda until: False)
        self.assertEqual(out["locked"], [])
        self.assertIn("failed", out)
        # Scan berikutnya retry dan sukses.
        out2 = self._run(evs, now=NOW + timedelta(minutes=15))
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(out2["locked"], ["CPI m/m"])

    def test_post_raising_never_crashes(self):
        rel = NOW + timedelta(minutes=45)

        def _boom(until):
            raise RuntimeError("network down")

        out = self._run([_ev("CPI m/m", rel)], post=_boom)
        self.assertEqual(out["locked"], [])
        self.assertIn("failed", out)

    def test_calendar_fetch_failure_skips_safely(self):
        with mock.patch.object(fa, "fetch_ff_calendar",
                               side_effect=OSError("ff down")):
            out = fa.check_news_blackout(self.post, now=NOW)
        self.assertEqual(out, {"skipped": "ff_error"})
        self.assertEqual(self.posts, [])


class PushNewsLockTest(unittest.TestCase):
    """alerts.push_news_lock: kontrak endpoint, token dummy, urlopen mock."""

    def test_posts_until_with_bearer_auth(self):
        captured = {}

        class _Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def _fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["auth"] = req.headers.get("Authorization")
            captured["body"] = json.loads(req.data.decode())
            return _Resp()

        until = datetime(2026, 12, 10, 3, 30, tzinfo=fa.WIB)
        with mock.patch.object(alerts, "_read_sync_token",
                               return_value="test-token"), \
                mock.patch.object(urllib.request, "urlopen",
                                  _fake_urlopen):
            ok = alerts.push_news_lock(until)
        self.assertTrue(ok)
        self.assertEqual(captured["url"],
                         "https://www.enigmacircletrade.web.id/api/ea/news-lock")
        self.assertEqual(captured["auth"], "Bearer test-token")
        self.assertEqual(captured["body"], {"until": until.isoformat()})

    def test_no_token_no_request(self):
        with mock.patch.object(alerts, "_read_sync_token", return_value=""), \
                mock.patch.object(urllib.request, "urlopen",
                                  side_effect=AssertionError("tidak boleh POST")):
            ok = alerts.push_news_lock(NOW)
        self.assertFalse(ok)

    def test_http_failure_returns_false(self):
        with mock.patch.object(alerts, "_read_sync_token",
                               return_value="test-token"), \
                mock.patch.object(urllib.request, "urlopen",
                                  side_effect=OSError("boom")):
            ok = alerts.push_news_lock(NOW)
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
