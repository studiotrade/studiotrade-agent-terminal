import os
import unittest
from unittest import mock
from urllib.parse import parse_qsl

from agent_terminal.errors import TerminalError
from agent_terminal.model import Candle, Market, from_iso, iso
from agent_terminal.sources import alpaca

from .fakes import NIGHT, terminal

KEYS = {"key": "PKEXAMPLE", "secret": "invented"}


def surroundings(key="", secret=""):
    return mock.patch.dict(os.environ, {"ALPACA_KEY": key, "ALPACA_SECRET": secret})


class Alpaca(unittest.TestCase):
    def refused(self, config, says):
        """It has to say no before anything is sent."""
        fetch = mock.Mock()
        source = alpaca.Source(config, fetch)
        self.assertIn(says, source.problem())
        share = source.market_for("stock:TSLA", "US", "")
        for ask in (lambda: source.quote(share), lambda: source.history(share, "1d", 5)):
            with self.assertRaises(TerminalError) as caught:
                ask()
            self.assertEqual((caught.exception.code, str(caught.exception)), ("needs_key", source.problem()))
        fetch.assert_not_called()

    def test_refuses_a_key_that_can_trade_real_money(self):
        with surroundings():
            self.refused({"key": "AKEXAMPLE", "secret": "invented"}, "refused")
        with surroundings("AKEXAMPLE", "invented"):
            self.refused(KEYS, "refused")

    def test_half_a_key_is_no_key(self):
        with surroundings():
            for config in ({}, {"key": "PKEXAMPLE"}, {"secret": "invented"}):
                self.refused(config, "Needs a free Alpaca paper-trading key")

    def test_the_key_goes_to_alpaca_and_one_set_for_this_session_comes_first(self):
        for settings, sent in ((("", ""), ("PKEXAMPLE", "invented")), (("PKOTHER", "other"), ("PKOTHER", "other"))):
            fetch = mock.Mock(return_value=trade("2026-12-22T16:30:00Z", 98.09))
            with surroundings(*settings):
                source = alpaca.Source(KEYS, fetch)
                self.assertIsNone(source.problem())
                source.quote(source.market_for("stock:BRK.B", "US", ""))
            page = "https://data.alpaca.markets/v2/stocks/BRK.B/snapshot?feed="
            headers = {"APCA-API-KEY-ID": sent[0], "APCA-API-SECRET-KEY": sent[1]}
            asked = [mock.call(page + feed, headers=headers) for feed in ("iex", "delayed_sip")]
            self.assertEqual(fetch.call_args_list, asked)

    def test_only_us_shares(self):
        source = alpaca.Source(KEYS)
        self.assertEqual(source.market_for("stock:COIN", "US", "Coinbase"),
                         Market(id="alpaca:COIN", source="alpaca", symbol="COIN", asset="stock:COIN", kind="stock",
                                unit="USD", link="unchecked", name="Coinbase", region="US"))
        self.assertIsNone(source.market_for("stock:SONY", "JP", "Sony"))
        self.assertIsNone(source.market_for("crypto:COIN", "US", ""))


def trade(when, price):
    return {"latestTrade": {"t": when, "p": price}}


class WholeMarket(unittest.TestCase):
    """The free key's two feeds: one small exchange straight away, and every exchange 15 minutes late."""

    def setUp(self):
        self.enterContext(surroundings())
        self.asked = []

    def source(self, now="2026-12-22T17:00:00Z", **pages):
        def fetch(url, headers):
            path, query = url.split("?")
            query = dict(parse_qsl(query))
            self.asked.append((path, query))
            page = pages[query["feed"]]
            if isinstance(page, Exception):
                raise page
            return page
        made = alpaca.Source(KEYS, fetch)
        made.now = lambda: from_iso(now)
        return made

    def quote(self, **pages):
        source = self.source(**pages)
        return source.quote(source.market_for("stock:COIN", "US", ""))

    def test_the_price_is_whichever_traded_last_and_says_where(self):
        early, late = trade("2026-12-22T16:30:00.123456789Z", 98.09), trade("2026-12-22T16:44:00Z", 100.29)
        for iex, whole, price, where in ((early, late, 100.29, "15 minutes late"), (late, early, 100.29, "IEX")):
            quote = self.quote(iex=iex, delayed_sip=whole)
            self.assertEqual((quote.price, iso(quote.time), quote.time_from), (price, "2026-12-22T16:44:00Z", "last_trade"))
            self.assertIn(where, quote.note)

    def test_one_feed_is_enough_and_none_is_an_error(self):
        broken = TerminalError("refused", "It answered 403.")
        self.assertEqual(self.quote(iex=trade("2026-12-22T16:30:00Z", 98.09), delayed_sip=broken).price, 98.09)
        self.assertEqual(self.quote(iex={"latestTrade": None}, delayed_sip=trade("2026-12-22T16:30:00Z", 98.1)).price, 98.1)
        for answer, code in ((broken, "refused"), ({}, "no_price")):
            with self.assertRaises(TerminalError) as caught:
                self.quote(iex=answer, delayed_sip=answer)
            self.assertEqual(caught.exception.code, code)

    def test_when_neither_feed_answers_the_live_one_says_why(self):
        wrong, refused = TerminalError("bad_key", "It answered 401."), TerminalError("refused", "It answered 403.")
        with self.assertRaises(TerminalError) as caught:
            self.quote(iex=wrong, delayed_sip=refused)
        self.assertEqual(caught.exception.code, "bad_key")

    def test_one_feed_that_doesnt_know_it_proves_nothing_when_the_other_didnt_answer(self):
        unknown, gone = TerminalError("not_found", "It answered 404."), TerminalError("unreachable", "Gone")
        for iex, whole, code in ((unknown, gone, "unreachable"), (gone, unknown, "unreachable"),
                                 (unknown, unknown, "not_found")):
            with self.assertRaises(TerminalError) as caught:
                self.quote(iex=iex, delayed_sip=whole)
            self.assertEqual(caught.exception.code, code)

    def test_a_trade_with_no_price_or_no_time_isnt_one(self):
        good = trade("2026-12-22T16:30:00Z", 98.09)
        for half in (trade("2026-12-22T16:44:00Z", None), trade("2026-12-22T16:44:00Z", 0), trade(None, 100.29)):
            self.assertEqual(self.quote(iex=half, delayed_sip=good).price, 98.09)

    def past(self, interval, now, *starts, limit=5):
        bars = [{"t": start, "o": 101.5, "h": 104.5, "l": 100.5, "c": 103.5, "v": 42_600_000} for start in reversed(starts)]
        source = self.source(now, sip={"bars": bars or None})
        return source.history(source.market_for("stock:COIN", "US", ""), interval, limit)

    def test_history_is_the_whole_market_and_stops_before_what_the_key_cant_read(self):
        rows = self.past("1h", "2026-12-22T17:00:00Z", "2026-12-22T15:00:00Z", "2026-12-22T16:00:00Z")
        first, second = (from_iso(f"2026-12-22T{hour}:00:00Z") for hour in (15, 16))
        prices = {"open": 101.5, "high": 104.5, "low": 100.5, "close": 103.5, "volume": 42_600_000}
        self.assertEqual(rows, [Candle(time=first, complete=True, **prices), Candle(time=second, complete=False, **prices)])

    def test_history_asks_for_the_newest_rows_adjusted_for_splits(self):
        """Going back six times as long as it needs, and at least a week, gets past nights, weekends and holidays."""
        for interval, limit, start in (("1h", 5, "2026-12-15T16:44:00Z"), ("1h", 100, "2026-11-27T16:44:00Z"),
                                       ("1d", 5, "2026-11-22T16:44:00Z")):
            self.asked.clear()
            self.assertEqual(self.past(interval, "2026-12-22T17:00:00Z", limit=limit), [])
            self.assertEqual(self.asked, [("https://data.alpaca.markets/v2/stocks/COIN/bars", {
                "timeframe": {"1h": "1Hour", "1d": "1Day"}[interval], "limit": str(limit), "sort": "desc", "feed": "sip",
                "start": start, "end": "2026-12-22T16:44:00Z", "adjustment": "split"})])

    def test_each_length_of_row_is_complete_when_that_long_has_passed(self):
        for interval, name, start in (("1m", "1Min", "16:43"), ("5m", "5Min", "16:39"), ("15m", "15Min", "16:29"),
                                      ("1h", "1Hour", "15:44"), ("4h", "4Hour", "12:44")):
            rows = self.past(interval, "2026-12-22T17:00:00Z", f"2026-12-22T{start}:00Z", f"2026-12-22T{start}:01Z")
            self.assertEqual([row.complete for row in rows], [True, False], interval)
            self.assertEqual(self.asked[-1][1]["timeframe"], name)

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
