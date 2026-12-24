"""Gerbang Signal Forex Telegram: hanya KUAT Orderflow+Data CME website."""
import os
import sys
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alerts
import vip_signal
from test_vip_gating import _fake_vip


class ForexDecisionGateTest(unittest.TestCase):
    def setUp(self):
        self.sent, self.history = [], []
        self.now_iso = datetime.now(timezone.utc).isoformat()
        for target, repl in (
                ("push_alert_history",
                 lambda p: self.history.append(p) or True),):
            p = mock.patch.object(alerts, target, repl)
            p.start(); self.addCleanup(p.stop)

    def _run(self, decision):
        state = {"forex": {}, "sniper": {}}
        plan = SimpleNamespace(verdict="LONG", entry=3800, tp=3810, sl=3790,
                               tp_dist=10, sl_dist=10, rr=1.5, reasons=[])
        ta = {"score": 9, "price": 3800, "data_status": "LIVE"}
        with mock.patch.object(vip_signal, "assess_and_journal", _fake_vip), \
                mock.patch.object(alerts, "fetch_forex_decision",
                                  return_value=decision):
            alerts._process_forex_result(
                state, "XAU/USD", ta, plan, self.now_iso,
                lambda t, buttons=None: None, 5,
                send_vip=lambda t, buttons=None: self.sent.append(t),
                vip_targets_count=1)
        return state

    def test_wait_decision_blocks_telegram_and_history(self):
        state = self._run({"notifyEntry": False, "direction": None,
                           "status": "WAIT", "score": 62, "entry": None})
        self.assertEqual(self.sent, [])
        self.assertEqual(self.history, [])
        self.assertEqual(state["forex"], {})

    def test_unreadable_decision_fail_closed(self):
        state = self._run(None)
        self.assertEqual(self.sent, [])
        self.assertEqual(state["forex"], {})

    def test_strong_decision_allows(self):
        state = self._run({"notifyEntry": True, "direction": "BUY",
                           "status": "BUY_KUAT", "score": 90, "entry": 3800})
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.history), 1)
        self.assertIn("XAU/USD", state["forex"])

    def test_allows_helper(self):
        strong = {"notifyEntry": True, "direction": "SELL", "entry": 100}
        self.assertTrue(alerts.forex_decision_allows(strong, "SELL", 100.1))
        self.assertFalse(alerts.forex_decision_allows(strong, "BUY", 100))
        self.assertFalse(alerts.forex_decision_allows(strong, "SELL", 105))
        self.assertFalse(alerts.forex_decision_allows(None, "SELL", 100))


if __name__ == "__main__":
    unittest.main()
