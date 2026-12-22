import os
import unittest
from unittest import mock
from urllib.parse import parse_qsl

from agent_terminal.errors import TerminalError
from agent_terminal.model import Candle, from_iso, iso
from agent_terminal.sources import alpaca

from .fakes import NIGHT, terminal


class Alpaca(unittest.TestCase):
    def test_refuses_a_key_that_can_trade_real_money(self):
        with mock.patch.dict(os.environ, {"ALPACA_KEY": "", "ALPACA_SECRET": ""}):
            fetch = mock.Mock()
            source = alpaca.Source({"key": "AKEXAMPLE", "secret": "invented"}, fetch)
            self.assertIn("refused", source.problem())
            with self.assertRaises(TerminalError):
                source._get("TSLA/snapshot")
            fetch.assert_not_called()
            self.assertIsNone(alpaca.Source({"key": "PKEXAMPLE", "secret": "invented"}).problem())


def trade(when, price):
    return {"latestTrade": {"t": when, "p": price}}


class WholeMarket(unittest.TestCase):
    """The free key's two feeds: one small exchange straight away, and every exchange 15 minutes late."""

    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, {"ALPACA_KEY": "", "ALPACA_SECRET": ""}))
        self.asked = []

    def source(self, now="2026-12-22T17:00:00Z", **pages):
        def fetch(url, headers):
            query = dict(parse_qsl(url.split("?")[1]))
            self.asked.append(query)
            page = pages[query["feed"]]
            if isinstance(page, Exception):
                raise page
            return page
        made = alpaca.Source({"key": "PKEXAMPLE", "secret": "invented"}, fetch)
        made._now = lambda: from_iso(now)
        return made

    def quote(self, **pages):
        source = self.source(**pages)
        return source.quote(source.market_for("stock:COIN", "US", ""))

    def test_the_price_is_whichever_traded_last_and_says_where(self):
        early, late = trade("2026-12-22T16:30:00.123456789Z", 98.09), trade("2026-12-22T16:44:00Z", 100.29)
        for iex, whole, price, where in ((early, late, 100.29, "15 minutes late"), (late, early, 100.29, "IEX")):
            quote = self.quote(iex=iex, delayed_sip=whole)
            self.assertEqual((quote.price, iso(quote.time)), (price, "2026-12-22T16:44:00Z"))
            self.assertIn(where, quote.note)

    def test_one_feed_is_enough_and_none_is_an_error(self):
        broken = TerminalError("refused", "It answered 403.")
        self.assertEqual(self.quote(iex=trade("2026-12-22T16:30:00Z", 98.09), delayed_sip=broken).price, 98.09)
        self.assertEqual(self.quote(iex={"latestTrade": None}, delayed_sip=trade("2026-12-22T16:30:00Z", 98.1)).price, 98.1)
        for answer, code in ((broken, "refused"), ({}, "no_price")):
            with self.assertRaises(TerminalError) as caught:
                self.quote(iex=answer, delayed_sip=answer)
            self.assertEqual(caught.exception.code, code)

    def past(self, interval, now, *starts):
        bars = [{"t": start, "o": 1, "h": 2, "l": 1, "c": 2, "v": 42_600_000} for start in reversed(starts)]
        source = self.source(now, sip={"bars": bars})
        return source.history(source.market_for("stock:COIN", "US", ""), interval, 5)

    def test_history_is_the_whole_market_and_stops_before_what_the_key_cant_read(self):
        rows = self.past("1h", "2026-12-22T17:00:00Z", "2026-12-22T15:00:00Z", "2026-12-22T16:00:00Z")
        self.assertEqual((self.asked[0]["feed"], self.asked[0]["end"]), ("sip", "2026-12-22T16:44:00Z"))
        self.assertEqual([(iso(row.time), row.complete) for row in rows],
                         [("2026-12-22T15:00:00Z", True), ("2026-12-22T16:00:00Z", False)])

    def test_a_day_is_complete_once_the_market_has_shut_and_the_delay_has_passed(self):
        day = "2026-12-22T05:00:00Z"
        self.assertEqual([self.past("1d", f"2026-12-22T21:{minute}:00Z", day)[0].complete for minute in ("15", "16")],
                         [False, True])
        early = "2026-12-24T05:00:00Z"
        self.assertTrue(self.past("1d", "2026-12-24T18:16:00Z", early)[0].complete, "it shuts at 1 pm on Christmas Eve")

    def test_what_the_source_says_about_a_row_reaches_the_answer(self):
        t = terminal(shares=(100.0, NIGHT), bybit=[])
        t.sources["alpaca"].history = lambda *asked: [Candle(time=NIGHT - 3600, close=1.0, complete=True)]
        self.assertTrue(t.history("alpaca:SPY", limit=1)["rows"][0]["complete"])
