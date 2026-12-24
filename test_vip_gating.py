"""Tes P0/P1 VIP SCALPING: gating tier, satu payload Telegram=history,
crypto masuk history, flip anti-spam, expiry counts/korelasi,
stale/future fail-closed, callback Telegram VIP-only.

Sintetis, tanpa internet. Jalankan: .venv/bin/python -m unittest test_vip_gating
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.expanduser(
    "~/workspace/custom-connectors/custom.telegram/bin"))

import pandas as pd

import alerts
import scalping as sc
import vip_signal


def _sig(symbol="XAU/USD", direction="BUY", score=90, now=None):
    buy = direction == "BUY"
    return sc.build_signal_json(
        "scalping", symbol, direction, score, [3799, 3801],
        3790 if buy else 3810,
        [3810, 3815, 3820] if buy else [3790, 3785, 3780],
        2.0, 0.5, {"lot": 0.01}, ["mock"], "mock", "mock", "mock",
        "mock", "trending", "London", "NEED DATA", ["spread_vol"], now)


def _fake_vip(symbol, direction, is_crypto=False, news_clear=None, now=None):
    d = "BUY" if direction > 0 else "SELL"
    return {"classification": "SIGNAL", "score": 90,
            "signal_json": _sig(symbol, d, now=now),
            "sig_id": "test123", "direction": d, "price": 3800}


def _blocked_vip(symbol, direction, is_crypto=False, news_clear=None, now=None):
    return {"classification": "WATCHLIST", "score": 80, "signal_json": None,
            "sig_id": "blocked1", "direction": "SELL", "price": 3800}


def _member(tid, tier, exp="2099-01-01", **kw):
    return {"telegram_id": tid, "tier": tier, "expires_at": exp, **kw}


class SubscriberGatingTest(unittest.TestCase):
    def test_vip_only_excludes_pro_expired_suspended(self):
        members = [
            _member(111, "pro"), _member(222, "vip"),
            _member(333, "vip", exp="2020-01-01"),
            _member(444, "vip", suspended=True),
            _member(555, "free"),
        ]
        with mock.patch.object(alerts, "load_optout", return_value=set()):
            vip = alerts.vip_subscriber_ids(members)
            all_ = alerts.active_subscriber_ids(members)
        self.assertEqual(vip, {222, alerts.OWNER_CHAT_ID})
        self.assertEqual(all_, {111, 222, alerts.OWNER_CHAT_ID})


class ForexVipPayloadTest(unittest.TestCase):
    def setUp(self):
        self.sent_vip, self.sent_all, self.history = [], [], []
        self.now_iso = datetime.now(timezone.utc).isoformat()
        for target, repl in (
                ("push_alert_history",
                 lambda p: self.history.append(p) or True),
                ("fetch_forex_decision",
                 lambda sym: {"notifyEntry": True,
                              "direction": getattr(self, "_dec_dir", "BUY"),
                              "entry": 3800, "status": "BUY_KUAT",
                              "score": 90})):
            p = mock.patch.object(alerts, target, repl)
            p.start(); self.addCleanup(p.stop)

    def _run(self, state, verdict, fake=_fake_vip, vip_count=1):
        self._dec_dir = "SELL" if verdict == "SHORT" else "BUY"
        plan = SimpleNamespace(verdict=verdict, entry=9999.0, tp=1.0, sl=2.0,
                               tp_dist=1, sl_dist=1, rr=1.5, reasons=[])
        ta = {"score": 9, "price": 3800, "data_status": "LIVE"}
        with mock.patch.object(vip_signal, "assess_and_journal", fake):
            alerts._process_forex_result(
                state, "XAU/USD", ta, plan, self.now_iso,
                lambda t, buttons=None: self.sent_all.append(t), 5,
                send_vip=lambda t, buttons=None: self.sent_vip.append(t),
                vip_targets_count=vip_count)

    def test_signal_only_to_vip_and_history_same_levels_expiry(self):
        state = {"forex": {}, "sniper": {}}
        self._run(state, "LONG")
        self.assertEqual(self.sent_all, [])
        self.assertEqual(len(self.sent_vip), 1)
        self.assertEqual(len(self.history), 1)
        h = self.history[0]
        # Level history = level signal_json Telegram, BUKAN plan TA.
        self.assertEqual((h["entry"], h["sl"], h["tp"], h["tp2"], h["tp3"]),
                         (3800, 3790, 3810, 3815, 3820))
        self.assertEqual(h["entry_zone"], [3799, 3801])
        self.assertEqual(h["tier"], "vip")
        self.assertEqual(h["vip_score"], 90)
        self.assertIsNone(h["score"])  # bukan skor /10 palsu
        self.assertIn(h["valid_until_wib"], self.sent_vip[0])
        self.assertIn("15 menit", h["note"])
        self.assertNotIn("4 jam", h["note"])
        self.assertEqual(state["forex"]["XAU/USD"]["entry"], 3800)
        self.assertEqual(state["forex"]["XAU/USD"]["expires_at"],
                         h["expires_at"])

    def test_no_vip_recipient_no_assess_no_state_no_history(self):
        state = {"forex": {}, "sniper": {}}
        with mock.patch.object(vip_signal, "assess_and_journal") as assess:
            plan = SimpleNamespace(verdict="LONG", entry=1, tp=2, sl=0,
                                   tp_dist=1, sl_dist=1, rr=1.5, reasons=[])
            alerts._process_forex_result(
                state, "XAU/USD", {"data_status": "LIVE", "price": 1}, plan,
                self.now_iso, lambda t, buttons=None: None, 5,
                send_vip=lambda t, buttons=None: self.sent_vip.append(t),
                vip_targets_count=0)
        assess.assert_not_called()
        self.assertEqual(state["forex"], {})
        self.assertEqual(self.history, [])

    def test_flip_blocked_new_signal_gugur_once_state_cleared(self):
        alerted = datetime.now(timezone.utc) - timedelta(hours=1)
        state = {"forex": {"XAU/USD": {
            "key": "LONG", "verdict": "LONG", "entry": 3800,
            "alerted_at": alerted.isoformat()}}, "sniper": {}}
        # Arah baru SHORT tapi tidak lolos >=85: gugur SEKALI, state bersih.
        self._run(state, "SHORT", fake=_blocked_vip)
        self.assertEqual(len(self.sent_vip), 1)
        self.assertIn("SINYAL GUGUR", self.sent_vip[0])
        self.assertEqual(self.sent_all, [])
        self.assertNotIn("XAU/USD", state["forex"])
        # Scan berikut tetap SHORT terblokir: tidak ada gugur kedua.
        self._run(state, "SHORT", fake=_blocked_vip)
        self.assertEqual(len(self.sent_vip), 1)

    def test_flip_stale_state_cleared_silently_new_signal_fires(self):
        alerted = datetime.now(timezone.utc) - timedelta(hours=30)
        state = {"forex": {"XAU/USD": {
            "key": "LONG", "verdict": "LONG", "entry": 3800,
            "alerted_at": alerted.isoformat()}}, "sniper": {}}
        self._run(state, "SHORT")
        self.assertEqual(len(self.sent_vip), 1)  # hanya sinyal baru
        self.assertIn("VIP SCALP", self.sent_vip[0])
        self.assertEqual(state["forex"]["XAU/USD"]["verdict"], "SHORT")

    def test_future_state_cleared_not_gugur(self):
        alerted = datetime.now(timezone.utc) + timedelta(days=2)
        state = {"forex": {"XAU/USD": {
            "key": "LONG", "verdict": "LONG", "entry": 3800,
            "alerted_at": alerted.isoformat()}}, "sniper": {}}
        self._run(state, "WAIT")
        self.assertEqual(self.sent_vip, [])
        self.assertNotIn("XAU/USD", state["forex"])


class CryptoVipTest(unittest.TestCase):
    def setUp(self):
        self.sent, self.history = [], []
        self.now_iso = datetime.now(timezone.utc).isoformat()
        p = mock.patch.object(alerts, "push_alert_history",
                              lambda x: self.history.append(x) or True)
        p.start(); self.addCleanup(p.stop)

    def _run(self, state, verdict, fake=_fake_vip):
        # Gerbang anti-sweep website: ENTRY KUAT kanonis searah.
        decision = {"notifyEntry": True, "direction": "BUY",
                    "status": "BUY_KUAT", "score": 90, "entry": 3800,
                    "sl": 3790, "tp1": 3810, "tp2": 3815, "rr": 1.5}
        with mock.patch.object(vip_signal, "assess_and_journal", fake), \
                mock.patch.object(alerts, "fetch_crypto_decision",
                                  return_value=decision):
            alerts._process_crypto_result(
                state, "BTC/USDT", {"verdict": verdict, "price": 3800},
                self.now_iso,
                lambda t, buttons=None: self.sent.append(t), 1)

    def test_crypto_vip_enters_history_same_payload(self):
        state = {"crypto": {}}
        self._run(state, "LONG")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.history), 1)
        h = self.history[0]
        self.assertEqual(h["symbol"], "BTC/USDT")
        self.assertEqual(h["market"], "crypto")
        self.assertEqual(h["tier"], "vip")
        self.assertEqual((h["entry"], h["sl"], h["tp"]), (3800, 3790, 3810))
        self.assertIn(h["valid_until_wib"], self.sent[0])

    def test_crypto_wait_gugur_once_and_clears(self):
        alerted = datetime.now(timezone.utc) - timedelta(hours=1)
        state = {"crypto": {"BTC/USDT": {
            "key": "BUY|x", "verdict": "LONG", "entry": 3800,
            "alerted_at": alerted.isoformat()}}}
        self._run(state, "WAIT")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("SINYAL GUGUR", self.sent[0])
        self.assertEqual(self.history[0]["source"], "gugur")
        self.assertEqual(self.history[0]["tier"], "vip")
        self._run(state, "WAIT")
        self.assertEqual(len(self.sent), 1)


class ExpiryCountsTest(unittest.TestCase):
    def _rec(self, symbol, direction, ts, sig_id, valid_until=None):
        sig = {"valid_until": valid_until.isoformat()} if valid_until else {}
        return {"symbol": symbol, "direction": direction,
                "classification": "SIGNAL", "ts": ts.isoformat(),
                "sig_id": sig_id, "signal_json": sig, "mode": "scalping"}

    def test_expired_not_active_not_correlation_but_counts_today(self):
        now = datetime.now(timezone.utc)
        old = self._rec("EUR/USD", "BUY", now - timedelta(hours=3), "a",
                        now - timedelta(hours=3) + timedelta(minutes=15))
        counts = sc.signal_counts([old], now)
        self.assertEqual(counts["today"], 1)   # maks/hari tetap terhitung
        self.assertEqual(counts["active"], 0)  # tapi tidak memblokir
        self.assertFalse(sc.correlation_conflict("GBP/USD", "BUY", [old], now))

    def test_fresh_active_and_correlation_and_dedup(self):
        now = datetime.now(timezone.utc)
        rec = self._rec("EUR/USD", "BUY", now - timedelta(minutes=5), "a",
                        now + timedelta(minutes=10))
        counts = sc.signal_counts([rec, dict(rec)], now)  # jurnal ulang
        self.assertEqual((counts["today"], counts["active"]), (1, 1))
        self.assertTrue(sc.correlation_conflict("GBP/USD", "BUY", [rec], now))
        self.assertFalse(sc.correlation_conflict("GBP/USD", "SELL", [rec], now))

    def test_legacy_record_expiry_from_ts_and_future_not_active(self):
        now = datetime.now(timezone.utc)
        legacy = self._rec("BTC/USDT", "BUY", now - timedelta(minutes=20), "b")
        future = self._rec("ETH/USDT", "BUY", now + timedelta(hours=1), "c",
                           now + timedelta(hours=2))
        counts = sc.signal_counts([legacy, future], now)
        self.assertEqual(counts["active"], 0)
        self.assertFalse(
            sc.correlation_conflict("BTC/USDT", "BUY", [future], now))


class CandleStaleTest(unittest.TestCase):
    def _df(self, ts):
        return pd.DataFrame([{"ts": ts, "open": 1, "high": 1, "low": 1,
                              "close": 1, "volume": 1}])

    def test_future_and_broken_fail_closed(self):
        now = datetime(2026, 1, 15, 8, 0, tzinfo=timezone.utc)
        self.assertTrue(sc.candle_stale(
            self._df(now + timedelta(minutes=30)), now)["stale"])
        self.assertTrue(sc.candle_stale(self._df("bukan-tanggal"), now)["stale"])
        self.assertTrue(sc.candle_stale(pd.DataFrame(), now)["stale"])
        self.assertTrue(sc.candle_stale(None, now)["stale"])
        no_ts = pd.DataFrame([{"close": 1}])
        self.assertTrue(sc.candle_stale(no_ts, now)["stale"])

    def test_fresh_and_old(self):
        now = datetime(2026, 1, 15, 8, 0, tzinfo=timezone.utc)
        self.assertFalse(sc.candle_stale(
            self._df(now - timedelta(minutes=10)), now)["stale"])
        self.assertTrue(sc.candle_stale(
            self._df(now - timedelta(minutes=60)), now)["stale"])


class CallbackGatingTest(unittest.TestCase):
    def test_callback_requires_active_vip(self):
        import poll_bot
        members = [_member(111, "pro"), _member(222, "vip"),
                   _member(333, "vip", exp="2020-01-01")]
        rec = {"sig_id": "abc", "symbol": "XAU/USD", "direction": "BUY",
               "score": 90, "classification": "SIGNAL",
               "signal_json": _sig(), "entry_zone": [3799, 3801],
               "stop_loss": 3790, "price": 3800, "blocks": []}
        with mock.patch.object(poll_bot, "load_members", return_value=members), \
                mock.patch.object(sc, "journal_read", return_value=[rec]):
            pro = poll_bot.handle_signal_callback("sig:detail:abc", 111)
            self.assertIn("khusus member VIP", pro)
            self.assertNotIn("Entry Zone", pro)
            expired = poll_bot.handle_signal_callback("sig:detail:abc", 333)
            self.assertNotIn("Entry Zone", expired)
            stranger = poll_bot.handle_signal_callback("sig:detail:abc", 999)
            self.assertIsNone(stranger)  # diam total
            self.assertIsNone(poll_bot.handle_signal_callback("sig:detail:abc"))
            vip = poll_bot.handle_signal_callback("sig:detail:abc", 222)
            self.assertIn("VIP SCALP", vip)
            owner = poll_bot.handle_signal_callback(
                "sig:detail:abc", poll_bot.OWNER_CHAT_ID)
            self.assertIn("VIP SCALP", owner)


if __name__ == "__main__":
    unittest.main()
