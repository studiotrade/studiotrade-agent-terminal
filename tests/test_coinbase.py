"""Samples are invented, but shaped like the real thing."""

import unittest
from unittest import mock

from agent_terminal.errors import TerminalError
from agent_terminal.model import Candle, iso
from agent_terminal.sources import coinbase

from .fakes import market, terminal

BTC = market("coinbase:BTC-USD", "crypto:BTC", "spot", "USD")


def listing(name, quoted="USD", **more):
    return {"id": f"{name}-{quoted}", "base_currency": name, "quote_currency": quoted, "status": "online",
            "trading_disabled": False, **more}


class Coinbase(unittest.TestCase):
    def source(self, **pages):
        """Each page is named by how its address ends."""
        self.asked = []

        def fetch(url):
            self.asked.append(url.removeprefix(coinbase.API))
            return pages[url.split("?")[0].split("/")[-1]]
        return coinbase.Source({}, fetch)

    def quote(self, bids=(["99.5", "2", 1],), asks=(["100.5", "3", 1],), price="100", volume="20", **ticker):
        return self.source(book={"bids": bids, "asks": asks, "time": "2026-12-22T08:22:00.5Z"},
                           ticker={"price": price, "volume": volume, "time": "2026-12-21T09:00:00.25Z", **ticker}).quote(BTC)

    def test_history_is_put_in_order(self):
        newest_first = [[120, 1, 4, 2, 3, 9], [60, 1, 5, 2, 3, 9]]
        source = coinbase.Source({}, lambda url: newest_first)
        self.assertEqual(source.history(mock.Mock(symbol="BTC-USD"), "1m", 5)[0],
                         Candle(time=60, open=2, high=5, low=1, close=3, volume=9))

    def test_history_is_the_newest_rows_at_the_length_asked_for(self):
        source = self.source(candles=[[time, 1, 5, 2, 3, 9] for time in (180, 120, 60)])
        for interval, seconds in (("1m", 60), ("5m", 300), ("15m", 900), ("1h", 3600), ("1d", 86400)):
            self.assertEqual([row.time for row in source.history(BTC, interval, 2)], [120, 180])
            self.assertEqual(self.asked.pop(), f"/BTC-USD/candles?granularity={seconds}")
        with self.assertRaises(TerminalError) as caught:
            source.history(BTC, "4h", 2)
        self.assertEqual(caught.exception.details["intervals"], ["15m", "1d", "1h", "1m", "5m"])

    def test_only_lists_what_trades_for_dollars_right_now(self):
        found = self.source(products=[
            listing("BTC"), listing("ETH", "USDC"), listing("BTC", "EUR"), listing("OLD", status="delisted"),
            listing("HALTED", trading_disabled=True)]).markets()
        self.assertEqual([(m.id, m.symbol, m.asset, m.kind, m.unit, m.link) for m in found],
                         [("coinbase:BTC-USD", "BTC-USD", "crypto:BTC", "spot", "USD", "ticker_only"),
                          ("coinbase:ETH-USDC", "ETH-USDC", "crypto:ETH", "spot", "USDC", "ticker_only")])

    def test_a_price_has_both_sides_the_last_trade_and_what_traded_in_dollars(self):
        quote = self.quote()
        self.assertEqual((quote.bid, quote.ask, quote.last, quote.volume_24h_usd), (99.5, 100.5, 100, 2000))
        self.assertEqual((quote.market, iso(quote.time)), ("coinbase:BTC-USD", "2026-12-22T08:22:00Z"))
        self.assertEqual(self.asked, ["/BTC-USD/book?level=1", "/BTC-USD/ticker"])

    def test_what_it_leaves_out_stays_missing(self):
        quote = self.quote(bids=[], asks=[], volume=None)
        self.assertEqual((quote.bid, quote.ask, quote.last, quote.volume_24h_usd), (None, None, 100, None))
        quote = self.quote(price=None)
        self.assertEqual((quote.bid, quote.last, quote.volume_24h_usd), (99.5, None, None))

    def test_without_both_sides_its_the_last_trade_and_has_that_trades_time(self):
        for missing in ({"bids": []}, {"asks": []}, {"bids": [], "asks": []}):
            quote = self.quote(**missing)
            self.assertEqual((quote.price, iso(quote.time), quote.time_from), (100, "2026-12-21T09:00:00Z", "last_trade"))
        self.assertIsNone(self.quote(bids=[], time=None).time)
        self.assertEqual(self.quote().time_from, "exchange")

    def test_a_day_old_trade_beside_a_live_book_is_called_old(self):
        t = terminal()
        t.sources["coinbase"] = self.source(
            products=[listing("BTC")], book={"bids": [], "asks": [["100.5", "3", 1]], "time": "2026-12-22T08:22:00Z"},
            ticker={"price": "100", "volume": "20", "time": "2026-12-21T08:22:00Z"})
        self.assertEqual(t.price("coinbase:BTC-USD")["warnings"], ["coinbase:BTC-USD is old: 24 hours"])

    def test_the_order_book(self):
        book = self.source(book={"bids": [["99", "2", 1], ["98", "4", 7]], "asks": [["101", "3", 1]],
                                 "time": "2026-12-22T08:22:00Z"}).book(BTC)
        self.assertEqual((book.bids, book.asks, iso(book.time)), ([(99, 2), (98, 4)], [(101, 3)], "2026-12-22T08:22:00Z"))
        self.assertEqual(self.asked, ["/BTC-USD/book?level=2"])
