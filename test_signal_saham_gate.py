"""Gerbang Signal Saham Telegram: hanya ENTRY KUAT anti-sweep website."""
import unittest
from unittest.mock import patch

import alerts


def decision(**kw):
    d = {"symbol": "BBCA", "sector": "Perbankan", "status": "ENTRY_KUAT",
         "notifyEntry": True, "direction": "BUY", "score": 90,
         "entryLow": 9400, "entryHigh": 9500, "sl": 9200,
         "tp1": 9800, "tp2": 10100, "rr": 2.0, "riskPerLotRp": 30000,
         "dedupKey": "saham:BBCA:BUY:9300:2026-12-24", "zonePrice": 9300}
    d.update(kw)
    return d


class SahamGateTest(unittest.TestCase):
    def test_entry_kuat_text(self):
        text = alerts.saham_entry_text(decision())
        self.assertIn("ENTRY KUAT BUY", text)
        self.assertIn("tertunda", text)

    def test_bukan_kuat_ditahan(self):
        for kw in ({"status": "TUNGGU_SWEEP", "notifyEntry": False},
                   {"score": 84}, {"direction": "SELL"},
                   {"notifyEntry": False}):
            self.assertIsNone(alerts.saham_entry_text(decision(**kw)))

    def test_dedup_dan_satu_risiko_sektor(self):
        sent = []
        state = {}
        rows = [decision(), decision(symbol="BBRI",
                dedupKey="saham:BBRI:BUY:5000:2026-12-24")]
        n = alerts.process_saham_decisions(
            state, rows, "2026-12-24T03:00:00+00:00", sent.append)
        self.assertEqual(n, 1)  # se-sektor per hari = satu risiko
        n2 = alerts.process_saham_decisions(
            state, rows, "2026-12-24T04:00:00+00:00", sent.append)
        self.assertEqual(n2, 0)  # dedupKey tidak dikirim ulang

    def test_stage_bukan_entry(self):
        sent = []
        state = {}
        d = decision(status="TUNGGU_SWEEP", notifyEntry=False)
        alerts.process_saham_decisions(
            state, [d], "2026-12-24T03:00:00+00:00", sent.append)
        self.assertEqual(len(sent), 1)
        self.assertIn("SAPU LIQUIDITY DULU", sent[0])
        self.assertNotIn("ENTRY KUAT", sent[0])


if __name__ == "__main__":
    unittest.main()
