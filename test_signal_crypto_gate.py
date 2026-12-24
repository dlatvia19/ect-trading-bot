"""Gerbang Signal Crypto Telegram: hanya ENTRY KUAT anti-sweep website.

Skor scalping >=85 saja tidak cukup; belum sweep = alert bertahap
SAPU LIQUIDITY DULU, keputusan tak terbaca = fail-closed, angka
Telegram/history = keputusan kanonis persis.
"""
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alerts
import vip_signal
from test_vip_gating import _fake_vip


class CryptoDecisionGateTest(unittest.TestCase):
    def setUp(self):
        self.sent, self.history = [], []
        self.now_iso = datetime.now(timezone.utc).isoformat()
        p = mock.patch.object(
            alerts, "push_alert_history",
            lambda payload: self.history.append(payload) or True)
        p.start(); self.addCleanup(p.stop)

    def _run(self, decision):
        state = {"crypto": {}}
        cx = {"verdict": "LONG", "price": 3800}
        with mock.patch.object(vip_signal, "assess_and_journal", _fake_vip), \
                mock.patch.object(alerts, "fetch_crypto_decision",
                                  return_value=decision):
            alerts._process_crypto_result(
                state, "BTC/USDT", cx, self.now_iso,
                lambda t, buttons=None: self.sent.append(t), 1)
        return state

    def test_tunggu_sweep_stage_alert_not_entry(self):
        state = self._run({
            "notifyEntry": False, "direction": "BUY", "status": "TUNGGU_SWEEP",
            "score": 80, "entry": None, "zonePrice": 3790,
            "antiSweep": {"liquidityPrice": 3780, "liquidityKind": "equal lows"}})
        self.assertEqual(len(self.sent), 1)
        self.assertIn("SAPU LIQUIDITY DULU", self.sent[0])
        self.assertIn("Belum entry", self.sent[0])
        self.assertEqual(self.history, [])
        self.assertNotIn("BTC/USDT", state["crypto"])

    def test_unreadable_decision_fail_closed(self):
        state = self._run(None)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.history, [])
        self.assertNotIn("BTC/USDT", state["crypto"])

    def test_strong_decision_allows_with_canonical_numbers(self):
        state = self._run({
            "notifyEntry": True, "direction": "BUY", "status": "BUY_KUAT",
            "score": 91, "entry": 3800, "sl": 3770, "tp1": 3830,
            "tp2": 3845, "rr": 1.5})
        self.assertEqual(len(self.sent), 1)
        self.assertIn("3,770", self.sent[0])  # SL kanonis, bukan payload bot
        self.assertEqual(len(self.history), 1)
        self.assertEqual(self.history[0]["sl"], 3770)
        self.assertIn("BTC/USDT", state["crypto"])


if __name__ == "__main__":
    unittest.main()
