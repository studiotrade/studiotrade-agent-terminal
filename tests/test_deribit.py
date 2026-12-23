import unittest
from unittest import mock
from urllib.parse import parse_qsl

from agent_terminal.errors import TerminalError
from agent_terminal.greeks import YEAR, price
from agent_terminal.model import Book, Candle, Quote, Rate, Side
from agent_terminal.sources import deribit

from .fakes import market

START = 1_800_000_000_000
EXPIRY = START + YEAR * 1000


def listing(name, base="BTC", settled="BTC", kind="reversed", **more):
    return {"instrument_name": name, "base_currency": base, "settlement_currency": settled, "instrument_type": kind,
            "kind": "option",
            "option_type": "call" if name.endswith("C") else "put", "strike": 100.0, "expiration_timestamp": EXPIRY,
            "contract_size": 1, "min_trade_amount": 0.1, "state": "open", **more}


def summary(name, bid, ask, mark, **more):
    return {"instrument_name": name, "bid_price": bid, "ask_price": ask, "mark_price": mark, "mark_iv": 20.0,
            "underlying_price": 100.0, "open_interest": 5.0, "volume": 1.0, "creation_timestamp": START, **more}


class Deribit(unittest.TestCase):
    def source(self, listed, summaries=()):
        self.asked = []

        def fetch(url):
            self.asked.append(url)
            if "index_price" in url:
                return {"result": {"index_price": 98.0}}
            return {"result": listed if "/get_instruments" in url else summaries}
        return deribit.Source({}, fetch)

    def option_sets(self, source):
        return [found for found in source.markets() if found.kind == "options"]

    def test_one_set_of_options_for_each_way_they_pay(self):
        found = {m.id: m for m in self.option_sets(self.source([
            listing("BTC-1JAN28-100-C"), listing("BTC-1JAN28-100-P"), listing("BTC_USDC-1JAN28-100-C", settled="USDC"),
            listing("NEW_EURR-1JAN28-100-C", base="NEW", settled="EURR")]))}
        self.assertEqual({name: (m.asset, m.unit, m.kind) for name, m in found.items()},
                         {"deribit:options/BTC": ("crypto:BTC", "USD", "options"),
                          "deribit:options/BTC_USDC": ("crypto:BTC", "USDC", "options")})

    def traded(self, name, base="BTC", quoted="USDC", period="perpetual", tracks="crypto", kind="future"):
        return {"instrument_name": name, "base_currency": base, "quote_currency": quoted, "settlement_period": period,
                "underlying_type": tracks, "kind": kind, "state": "open"}

    def test_perpetuals_futures_and_spot(self):
        found = {m.symbol: (m.asset, m.kind, m.unit, m.units) for m in self.source([
            self.traded("BTC-PERPETUAL", quoted="USD"), self.traded("BTC_USDC-26MAR27", period="month"),
            self.traded("1000PEPE_USDC-PERPETUAL", "1000PEPE"), self.traded("NVDA_USDC-PERPETUAL", "NVDA", tracks="equity"),
            self.traded("WTIOIL_USDC-PERPETUAL", "WTIOIL", tracks="commodity"),
            self.traded("NEW-PERPETUAL", "NEW", tracks="?"), {**self.traded("OLD-PERPETUAL", "OLD"), "state": "closed"},
            self.traded("BTC_USDC", period=None, kind="spot"),
            self.traded("ETH_BTC", "ETH", "BTC", None, kind="spot")]).markets() if m.kind != "index"}
        self.assertEqual(found, {
            "BTC-PERPETUAL": ("crypto:BTC", "perp", "USD", 1), "BTC_USDC-26MAR27": ("crypto:BTC", "future", "USDC", 1),
            "1000PEPE_USDC-PERPETUAL": ("crypto:PEPE", "perp", "USDC", 1000),
            "NVDA_USDC-PERPETUAL": ("stock:NVDA", "perp", "USDC", 1),
            "WTIOIL_USDC-PERPETUAL": ("commodity:WTI", "perp", "USDC", 1), "NEW-PERPETUAL": ("other:NEW", "perp", "USDC", 1),
            "BTC_USDC": ("crypto:BTC", "spot", "USDC", 1)})

    def test_contracts_sized_in_dollars_are_turned_into_coins(self):
        """10 dollars at a price of 5 is 2 coins. The newer contracts already count in coins."""
        prices = [{"instrument_name": name, "creation_timestamp": START, "bid_price": 4.0, "ask_price": None, "last": 5.0,
                   "mark_price": 5.0, "open_interest": 10.0, "funding_8h": 0.001}
                  for name in ("BTC-PERPETUAL", "BTC_USDC-PERPETUAL")]

        def fetch(url):
            return {"result": {"timestamp": START, "bids": [[5.0, 10.0]], "asks": []} if "order_book" in url else prices}
        source = deribit.Source({}, fetch)
        for name, unit, size, dollars in (("BTC-PERPETUAL", "USD", 2, 10), ("BTC_USDC-PERPETUAL", "USDC", 10, 50)):
            traded = market(f"deribit:{name}", "crypto:BTC", unit=unit)
            self.assertEqual(source.book(traded).bids, [(5.0, size)], name)
            quote = source.quote(traded)
            self.assertEqual((quote.open_interest_usd, quote.ask, quote.funding_hours), (dollars, None, 8), name)

    def test_the_volatility_index_is_the_newest_figure_and_not_a_price(self):
        rows = [[START, 60, 62, 59, 61], [START + 1000, 61, 66, 61, 65.3]]

        def fetch(url):
            self.asked = url
            return {"result": {"data": rows}}
        source = deribit.Source({}, fetch)
        index = source._volatility_index("ETH")
        quote = source.quote(index)
        self.assertEqual((index.asset, quote.last, quote.time, quote.bid), ("index:ETHDVOL", 65.3, START / 1000 + 1, None))
        self.assertIn("currency=ETH&", self.asked)
        self.assertEqual([row.close for row in source.history(index, "1d", 1)], [65.3])
        self.assertRaises(TerminalError, source.history, index, "5m", 1)
        rows.clear()
        self.assertRaises(TerminalError, source.quote, index)

    def test_a_market_that_disappears_is_an_error(self):
        with self.assertRaisesRegex(TerminalError, "no price for GONE"):
            self.source([]).quote(market("deribit:GONE", "crypto:BTC", unit="USDC"))

    def test_prices_in_coins_are_turned_into_dollars(self):
        """The dollars are what it costs today, so they use the index. Volatility uses the forward."""
        fair = price(Side.CALL, 100, 100, YEAR, 0.2) / 100
        source = self.source([listing("BTC-1JAN28-100-C")], [summary("BTC-1JAN28-100-C", fair, None, fair)])
        chain = source.options(self.option_sets(source)[0])
        option, = chain.options
        self.assertEqual((option.coin_bid, option.coin_mark, option.coin_ask, option.ask, option.ask_iv),
                         (fair, fair, None, None, None))
        self.assertAlmostEqual(option.bid, fair * 98)
        self.assertEqual((option.iv, option.bid_iv, chain.index, chain.terms.quoted_in), (0.2, 0.2, 98.0, "BTC"))
        self.assertAlmostEqual(option.delta, 0.53983, 5)

    def test_dollar_options_keep_their_prices_and_only_their_own_family(self):
        fair = price(Side.PUT, 100, 100, YEAR, 0.2)
        names = ("XRP_USDC-1JAN28-100-P", "XLM_USDC-1JAN28-100-P")
        source = self.source([listing(name, base=name[:3], settled="USDC", kind="linear", contract_size=1000)
                              for name in names],
                             [summary(name, fair, fair, fair, mark_iv=68.91) for name in names])
        chain = source.options(self.option_sets(source)[0])
        option, = chain.options
        self.assertEqual((option.market, option.bid, option.coin_bid, option.bid_iv, option.iv),
                         ("deribit:XRP_USDC-1JAN28-100-P", fair, None, 0.2, 0.6891))
        self.assertEqual((chain.terms.quoted_in, chain.terms.contract_size), ("USDC", 1000))
        self.assertTrue(any(url.endswith("index_name=xrp_usdc") for url in self.asked))

    def test_an_option_at_its_last_moment_has_no_greeks(self):
        source = self.source([listing("BTC-1JAN28-100-C", expiration_timestamp=START)],
                             [summary("BTC-1JAN28-100-C", 0.1, 0.2, 0.1)])
        option, = source.options(self.option_sets(source)[0]).options
        self.assertEqual((option.delta, option.bid_iv), (None, None))


class WhatItSends(unittest.TestCase):
    """Every number lands in the right place, and we ask for the right thing."""

    def setUp(self):
        self.asked = []
        self.perp = market("deribit:BTC-PERPETUAL", "crypto:BTC", unit="USD")
        self.enterContext(mock.patch.object(deribit.time, "time", return_value=10_000_000.0))

    def source(self, result):
        def fetch(url):
            page, _, query = url.removeprefix(deribit.API).partition("?")
            self.asked.append((page, dict(parse_qsl(query))))
            return {"result": result}
        made = deribit.Source({}, fetch)
        made.now = lambda: 10_000_000.0
        return made

    def test_a_price(self):
        row = {"creation_timestamp": 5000, "bid_price": 99.0, "ask_price": 101.0, "last": 100.0, "mark_price": 100.5,
               "funding_8h": -0.0001, "volume_usd": 7000.0, "open_interest": 900.0}
        for name, unit, kind, listed_under, funding, contracts_worth in (
                ("BTC-PERPETUAL", "USD", "perp", "BTC", (-0.0001, 8), 1),
                ("BTC-26MAR27", "USD", "future", "BTC", (None, None), 1),
                ("ETH_USDC", "USDC", "spot", "USDC", (None, None), 100.5)):
            self.asked.clear()
            source = self.source([{**row, "instrument_name": "OTHER", "bid_price": 1.0}, {**row, "instrument_name": name}])
            self.assertEqual(source.quote(market(f"deribit:{name}", "crypto:BTC", kind, unit)), Quote(
                market=f"deribit:{name}", time=5, bid=99, ask=101, last=100, mark=100.5, funding_rate=funding[0],
                funding_hours=funding[1], volume_24h_usd=7000, open_interest_usd=900 * contracts_worth))
            self.assertEqual(self.asked, [("book_summary_by_currency", {
                "currency": listed_under, "kind": "spot" if kind == "spot" else "future"})])

    def test_past_prices(self):
        rows = {"ticks": [1000, 2000, 3000], "open": [1, 1, 5], "high": [4, 4, 8], "low": [0.5, 0.5, 4], "close": [3, 3, 6],
                "volume": [10, 10, 70]}
        past = self.source(rows).history(self.perp, "1h", 2)
        self.assertEqual(past, [Candle(time=2, open=1, high=4, low=0.5, close=3, volume=10),
                                Candle(time=3, open=5, high=8, low=4, close=6, volume=70)])
        self.assertEqual(self.asked, [("tradingview_chart_data", {
            "instrument_name": "BTC-PERPETUAL", "resolution": "60", "start_timestamp": "9989200000",
            "end_timestamp": "10000000000"})])
        with self.assertRaises(TerminalError) as caught:
            self.source(rows).history(self.perp, "4h", 2)
        self.assertEqual(caught.exception.details["intervals"], ["1m", "5m", "15m", "1h", "1d"])

    def test_past_funding(self):
        """`interest_8h` is there too, and it isn't what was paid that hour."""
        rows = [{"timestamp": 5_000_000, "interest_1h": 0.1, "interest_8h": 9.0},
                {"timestamp": 8_600_000, "interest_1h": -0.2, "interest_8h": 9.0}]
        self.assertEqual(self.source(rows).funding(self.perp, 2), [Rate(time=5000, rate=0.1), Rate(time=8600, rate=-0.2)])
        self.assertEqual(self.asked, [("funding_rate_history", {
            "instrument_name": "BTC-PERPETUAL", "start_timestamp": "9989200000", "end_timestamp": "10000000000"})])

    def test_only_perps_have_funding(self):
        with self.assertRaisesRegex(TerminalError, "doesn't offer funding"):
            self.source([]).funding(market("deribit:BTC-26MAR27", "crypto:BTC", "future", "USD"), 2)

    def test_the_order_book(self):
        answer = {"timestamp": 7000, "bids": [[99.0, 2.0]], "asks": [[101.0, 3.0], [102.0, 4.0]]}
        self.assertEqual(self.source(answer).book(market("deribit:BTC_USDC", "crypto:BTC", "spot", "USDC")),
                         Book(time=7, bids=[(99, 2)], asks=[(101, 3), (102, 4)]))
