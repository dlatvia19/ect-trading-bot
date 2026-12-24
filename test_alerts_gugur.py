"""Tes alert "sinyal gugur" forex (alerts._process_forex_result).

Skenario asal: XAU/USD LONG ter-alert Senin 07:55 WIB, harga tembus SL
siang hari, verdict balik WAIT — penerima alert tidak pernah diberi tahu
sinyalnya gugur. Tes ini mengunci perilaku: satu alert gugur, state
bersih, tidak berulang, state basi dibersihkan diam-diam.
"""

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import alerts
import scalping as sc
import vip_signal


def _fake_vip(symbol, direction, is_crypto=False, news_clear=None, now=None):
    d = "BUY" if direction > 0 else "SELL"
    sig = sc.build_signal_json("scalping", symbol, d, 90, [3799, 3801],
                               3790 if d == "BUY" else 3810,
                               [3810, 3815, 3820] if d == "BUY" else [3790, 3785, 3780],
                               2.0, 0.5, {"lot": 0.01}, ["mock"], "mock",
                               "mock", "mock", "mock", "trending", "London",
                               "NEED DATA", ["spread_vol"])
    return {"classification": "SIGNAL", "score": 90, "signal_json": sig,
            "sig_id": "test123", "direction": d, "price": 3800}


def _plan(verdict, entry=3833.6):
    return SimpleNamespace(
        verdict=verdict, entry=entry, tp=entry + 18.84, sl=entry - 12.56,
        tp_dist=18.84, sl_dist=12.56, rr=1.5, reasons=[],
    )


def _state_with(sym="XAU/USD", verdict="LONG", entry=3833.6, age_hours=1):
    alerted = datetime.now(timezone.utc) - timedelta(hours=age_hours)
    return {"forex": {sym: {
        "key": verdict, "verdict": verdict, "entry": entry,
        "alerted_at": alerted.isoformat(),
    }}, "sniper": {}}


class GugurTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.now_iso = datetime.now(timezone.utc).isoformat()
        patcher = mock.patch.object(alerts, "push_alert_history",
                                    return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        vp = mock.patch.object(vip_signal, "assess_and_journal", _fake_vip)
        vp.start()
        self.addCleanup(vp.stop)
        # Keputusan website KUAT searah verdict scan (gerbang satu sumber).
        self._dec_dir = "BUY"
        dp = mock.patch.object(
            alerts, "fetch_forex_decision",
            lambda sym: {"notifyEntry": True, "direction": self._dec_dir,
                         "entry": 3800, "status": "BUY_KUAT", "score": 90})
        dp.start()
        self.addCleanup(dp.stop)

    def _run(self, state, sym, verdict, entry=3833.6, price=3794.4):
        self._dec_dir = "SELL" if verdict == "SHORT" else "BUY"
        ta = {"score": 1, "price": price, "data_status": "LIVE", "candle_close": self.now_iso}
        alerts._process_forex_result(state, sym, ta, _plan(verdict, entry),
                                     self.now_iso, lambda t, buttons=None: self.sent.append(t), 1)

    def test_long_to_wait_sends_one_gugur_and_clears_state(self):
        state = _state_with()
        self._run(state, "XAU/USD", "WAIT")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("SINYAL GUGUR", self.sent[0])
        self.assertIn("XAU/USD", self.sent[0])
        self.assertIn("BUY", self.sent[0])
        self.assertIn("Jangan dipakai entry", self.sent[0])
        self.assertIn("bukan jaminan profit", self.sent[0])
        self.assertIn("3794.4", self.sent[0])
        self.assertNotIn("XAU/USD", state["forex"])
        # Scan berikutnya tetap WAIT: tidak ada gugur kedua.
        self._run(state, "XAU/USD", "WAIT")
        self.assertEqual(len(self.sent), 1)

    def test_long_to_long_same_entry_no_gugur_no_realert(self):
        state = _state_with()
        self._run(state, "XAU/USD", "LONG")
        self.assertEqual(self.sent, [])
        self.assertIn("XAU/USD", state["forex"])

    def test_wait_without_prior_alert_sends_nothing(self):
        state = {"forex": {}, "sniper": {}}
        self._run(state, "EUR/USD", "WAIT", entry=1.0823, price=1.0823)
        self.assertEqual(self.sent, [])
        self.assertEqual(state["forex"], {})

    def test_flip_long_to_short_gugur_then_new_alert(self):
        state = _state_with()
        self._run(state, "XAU/USD", "SHORT", entry=3790.0, price=3790.0)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("SINYAL GUGUR", self.sent[0])
        self.assertIn("berbalik arah jadi SELL", self.sent[0])
        self.assertIn("VIP SCALP", self.sent[1])
        self.assertIn("SELL", self.sent[1])
        self.assertEqual(state["forex"]["XAU/USD"]["verdict"], "SHORT")

    def test_stale_friday_state_cleared_silently(self):
        # Alert Jumat 17:25 UTC, dicek Senin: umur >12 jam -> diam.
        state = _state_with(sym="EUR/USD", entry=1.08425, age_hours=68)
        self._run(state, "EUR/USD", "WAIT", entry=1.0823, price=1.0823)
        self.assertEqual(self.sent, [])
        self.assertNotIn("EUR/USD", state["forex"])

    def test_plan_none_never_declares_gugur(self):
        state = _state_with()
        alerts._process_forex_result(state, "XAU/USD", None, None,
                                     self.now_iso, lambda t, buttons=None: self.sent.append(t), 1)
        self.assertEqual(self.sent, [])
        self.assertIn("XAU/USD", state["forex"])

    def test_new_long_alert_still_fires_without_prior(self):
        state = {"forex": {}, "sniper": {}}
        self._run(state, "XAU/USD", "LONG", price=3833.6)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("VIP SCALP", self.sent[0])
        self.assertEqual(state["forex"]["XAU/USD"]["verdict"], "LONG")

    def test_stale_data_never_declares_gugur_or_new_alert(self):
        state = _state_with()
        ta = {"score": 8, "price": 3794.4, "data_status": "BASI"}
        alerts._process_forex_result(state, "XAU/USD", ta, _plan("WAIT"),
                                     self.now_iso, lambda t, buttons=None: self.sent.append(t), 1)
        self.assertEqual(self.sent, [])
        self.assertIn("XAU/USD", state["forex"])

    def test_transition_age_boundary(self):
        now = datetime.now(timezone.utc)
        fresh = {"verdict": "LONG",
                 "alerted_at": (now - timedelta(hours=11.9)).isoformat()}
        stale = {"verdict": "LONG",
                 "alerted_at": (now - timedelta(hours=12.1)).isoformat()}
        self.assertEqual(alerts.forex_transition(fresh, "WAIT", now), "gugur")
        self.assertEqual(alerts.forex_transition(stale, "WAIT", now), "clear")
        self.assertEqual(alerts.forex_transition(fresh, "LONG", now), "none")
        self.assertEqual(alerts.forex_transition(fresh, "SHORT", now), "flip")
        self.assertEqual(alerts.forex_transition(None, "WAIT", now), "none")
        self.assertEqual(alerts.forex_transition({}, "SHORT", now), "none")


if __name__ == "__main__":
    unittest.main()
