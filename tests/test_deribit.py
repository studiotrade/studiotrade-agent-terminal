import math
import unittest
from dataclasses import replace
from unittest import mock
from urllib.parse import parse_qsl

from agent_terminal.errors import TerminalError
from agent_terminal.greeks import YEAR, price
from agent_terminal.model import Book, Candle, Kind, Market, Option, Quote, Rate, Side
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
            listing("ETH-1JAN28-100-C", base="ETH", settled="ETH"),
            listing("NEW_EURR-1JAN28-100-C", base="NEW", settled="EURR")]))}
        same = {"source": "deribit", "kind": "options", "link": "ticker_only"}
        self.assertEqual(found, {market.id: market for market in (
            Market(id="deribit:options/BTC", symbol="BTC", asset="crypto:BTC", unit="USD", **same),
            Market(id="deribit:options/ETH", symbol="ETH", asset="crypto:ETH", unit="USD", **same),
            Market(id="deribit:options/BTC_USDC", symbol="BTC_USDC", asset="crypto:BTC", unit="USDC", **same))})

    def traded(self, name, base="BTC", quoted="USDC", period="perpetual", tracks="crypto", kind="future"):
        return {"instrument_name": name, "base_currency": base, "quote_currency": quoted, "settlement_period": period,
                "underlying_type": tracks, "kind": kind, "state": "open"}

    def test_perpetuals_futures_and_spot(self):
        found = {m.symbol: (m.asset, m.kind, m.unit, m.units) for m in self.source([
            self.traded("BTC-PERPETUAL", quoted="USD"),
            self.traded("BTC_USDC-26MAR27", period="month"),
            self.traded("1000PEPE_USDC-PERPETUAL", "1000PEPE"), self.traded("NVDA_USDC-PERPETUAL", "NVDA", tracks="equity"),
            self.traded("WTIOIL_USDC-PERPETUAL", "WTIOIL", tracks="commodity"),
            self.traded("SPY_USDC-PERPETUAL", "SPY", tracks="equity_etf"),
            self.traded("SOON_USDC-PERPETUAL", "SOON", tracks="preipo"),
            self.traded("TOP_USDC-PERPETUAL", "TOP", tracks="crypto_index"),
            self.traded("100TEN_USDC-PERPETUAL", "100TEN", tracks="equity"),
            self.traded("NEW-PERPETUAL", "NEW", tracks="?"), {**self.traded("OLD-PERPETUAL", "OLD"), "state": "closed"},
            self.traded("BTC_USDC", period=None, kind="spot"),
            self.traded("ETH_BTC", "ETH", "BTC", None, kind="spot")]).markets() if not m.symbol.endswith("DVOL")}
        self.assertEqual(found, {
            "BTC-PERPETUAL": ("crypto:BTC", "perp", "USD", 1), "BTC_USDC-26MAR27": ("crypto:BTC", "future", "USDC", 1),
            "1000PEPE_USDC-PERPETUAL": ("crypto:PEPE", "perp", "USDC", 1000),
            "NVDA_USDC-PERPETUAL": ("stock:NVDA", "perp", "USDC", 1),
            "WTIOIL_USDC-PERPETUAL": ("commodity:WTI", "perp", "USDC", 1), "NEW-PERPETUAL": ("other:NEW", "perp", "USDC", 1),
            "SPY_USDC-PERPETUAL": ("stock:SPY", "perp", "USDC", 1), "SOON_USDC-PERPETUAL": ("stock:SOON", "perp", "USDC", 1),
            "TOP_USDC-PERPETUAL": ("index:TOP", "perp", "USDC", 1),
            "100TEN_USDC-PERPETUAL": ("stock:100TEN", "perp", "USDC", 1),
            "BTC_USDC": ("crypto:BTC", "spot", "USDC", 1)})

    def test_everything_it_says_about_a_market(self):
        source = self.source([self.traded("BTC-PERPETUAL", quoted="USD")])
        same = {"source": "deribit", "kind": "index", "unit": "percent", "link": "confirmed"}
        self.assertCountEqual(source.markets(), [
            Market(id="deribit:BTC-DVOL", symbol="BTC-DVOL", asset="index:BTCDVOL", words="DVOL BTC",
                   name="Deribit volatility index for bitcoin", **same),
            Market(id="deribit:ETH-DVOL", symbol="ETH-DVOL", asset="index:ETHDVOL", words="DVOL ETH",
                   name="Deribit volatility index for ether", **same),
            Market(id="deribit:BTC-PERPETUAL", symbol="BTC-PERPETUAL", source="deribit", asset="crypto:BTC", kind="perp",
                   unit="USD", link="ticker_only")])
        self.assertEqual(self.asked, [deribit.API + "instruments?currency=any"])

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

    def test_a_market_that_disappears_is_an_error(self):
        with self.assertRaisesRegex(TerminalError, "no price for GONE") as caught:
            self.source([]).quote(market("deribit:GONE", "crypto:BTC", unit="USDC"))
        self.assertEqual(caught.exception.code, "no_price")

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
        self.assertEqual((option.coin_ask, option.coin_mark), (None, None))
        self.assertTrue(chain.terms.pays.endswith("settles straight away."), chain.terms.pays)
        self.assertTrue(any(url.endswith("index_name=xrp_usdc") for url in self.asked))

    def test_an_option_at_its_last_moment_has_no_greeks(self):
        source = self.source([listing("BTC-1JAN28-100-C", expiration_timestamp=START)],
                             [summary("BTC-1JAN28-100-C", 0.1, 0.2, 0.1)])
        option, = source.options(self.option_sets(source)[0]).options
        self.assertEqual((option.delta, option.bid_iv), (None, None))

    def test_an_option_it_gives_no_volatility_for_has_none(self):
        source = self.source([listing("BTC-1JAN28-100-C")], [summary("BTC-1JAN28-100-C", None, None, 0.1, mark_iv=0.0)])
        option, = source.options(self.option_sets(source)[0]).options
        self.assertEqual((option.iv, option.delta), (None, None))

    def test_no_options_is_an_empty_list(self):
        source = self.source([])
        self.assertEqual(source.options(market("deribit:BTC", "crypto:BTC", "options", "USD")).options, [])


class WhatItSends(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.perp = market("deribit:BTC-PERPETUAL", "crypto:BTC", unit="USD")
        self.volatility = market("deribit:ETH-DVOL", "index:ETHDVOL", "index", "percent")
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
                ("ETH_USDC", "USDC", "spot", "USDC", (None, None), 100.5),
                ("ETH_USDT", "USDT", "spot", "ETH", (None, None), 100.5)):
            self.asked.clear()
            source = self.source([{**row, "instrument_name": "OTHER", "bid_price": 1.0}, {**row, "instrument_name": name}])
            self.assertEqual(source.quote(market(f"deribit:{name}", "crypto:BTC", kind, unit)), Quote(
                market=f"deribit:{name}", time=5, bid=99, ask=101, last=100, mark=100.5, funding_rate=funding[0],
                funding_hours=funding[1], volume_24h_usd=7000, open_interest_usd=900 * contracts_worth))
            self.assertEqual(self.asked, [("book_summary_by_currency", {
                "currency": listed_under, "kind": "spot" if kind == "spot" else "future"})])

    def test_open_interest_it_cant_work_out_stays_missing(self):
        row = {"instrument_name": "BTC_USDC-PERPETUAL", "creation_timestamp": 5000, "bid_price": None, "ask_price": None,
               "last": None}
        perp = market("deribit:BTC_USDC-PERPETUAL", "crypto:BTC", unit="USDC")
        for more in ({"mark_price": None, "open_interest": 900.0}, {"mark_price": 100.5}):
            quote = self.source([{**row, **more}]).quote(perp)
            self.assertEqual(quote, Quote(market=perp.id, time=5, mark=more["mark_price"], funding_hours=8))

    def test_it_doesnt_say_when_the_last_trade_was_so_a_price_from_one_has_no_time(self):
        row = {"instrument_name": "BTC-PERPETUAL", "creation_timestamp": 5000, "bid_price": 99.0, "ask_price": 101.0,
               "last": 100.0, "mark_price": 100.5}
        for change, shown, time, time_from in (
                ({"bid_price": None}, 100, None, "last_trade"), ({"ask_price": None}, 100, None, "last_trade"),
                ({"bid_price": None, "last": None}, 100.5, 5, "exchange")):
            quote = self.source([{**row, **change}]).quote(market("deribit:BTC-PERPETUAL", "crypto:BTC", unit="USD"))
            self.assertEqual((quote.price, quote.time, quote.time_from), (shown, time, time_from), change)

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

    def test_each_length_of_candle_goes_back_one_more_than_asked_for(self):
        """The newest one is still in progress, so it may or may not be there."""
        prices = dict.fromkeys(("ticks", "open", "high", "low", "close", "volume"), ())
        for listed, answer, lengths in (
                (self.perp, prices, {"1m": ("1", 60), "5m": ("5", 300), "15m": ("15", 900), "1h": ("60", 3600),
                                     "1d": ("1D", 86400)}),
                (self.volatility, {"data": []}, {"1m": ("60", 60), "1h": ("3600", 3600), "1d": ("1D", 86400)})):
            for interval, (theirs, seconds) in lengths.items():
                self.source(answer).history(listed, interval, 2)
                _, asked = self.asked.pop()
                self.assertEqual((asked["resolution"], int(asked["end_timestamp"]) - int(asked["start_timestamp"])),
                                 (theirs, 3000 * seconds), f"{listed.id} {interval}")

    def test_the_volatility_index_is_the_newest_figure_and_not_a_price(self):
        rows = [[1000, 60, 62, 59, 61], [2000, 61, 67, 58, 66], [3000, 66, 68, 63, 65.3]]
        source = self.source({"data": rows})
        self.assertEqual(source.quote(self.volatility), Quote(
            market="deribit:ETH-DVOL", time=3, time_from="published", last=65.3))
        self.assertEqual(source.history(self.volatility, "1d", 2), [
            Candle(time=2, open=61, high=67, low=58, close=66), Candle(time=3, open=66, high=68, low=63, close=65.3)])
        self.assertEqual(self.asked, [("volatility_index_data", {
            "currency": "ETH", "resolution": resolution, "start_timestamp": start, "end_timestamp": "10000000000"})
            for resolution, start in (("1", "9999940000"), ("1D", "9740800000"))])
        with self.assertRaises(TerminalError) as caught:
            source.history(self.volatility, "5m", 1)
        self.assertEqual(caught.exception.details["intervals"], ["1m", "1h", "1d"])

    def test_a_volatility_index_that_stopped_has_no_price(self):
        with self.assertRaises(TerminalError) as caught:
            self.source({"data": []}).quote(self.volatility)
        self.assertEqual(caught.exception.code, "no_price")

    def test_past_funding(self):
        """`interest_8h` is there too, and it isn't what was paid that hour."""
        rows = [{"timestamp": 5_000_000, "interest_1h": 0.1, "interest_8h": 9.0},
                {"timestamp": 8_600_000, "interest_1h": -0.2, "interest_8h": 9.0}]
        self.assertEqual(self.source(rows).funding(self.perp, 2), [Rate(time=5000, rate=0.1), Rate(time=8600, rate=-0.2)])
        self.assertEqual(self.asked, [("funding_rate_history", {
            "instrument_name": "BTC-PERPETUAL", "start_timestamp": "9989200000", "end_timestamp": "10000000000"})])

    def test_only_perps_have_funding(self):
        with self.assertRaisesRegex(TerminalError, "doesn't offer funding for"):
            self.source([]).funding(market("deribit:BTC-26MAR27", "crypto:BTC", "future", "USD"), 2)

    def test_the_order_book(self):
        answer = {"timestamp": 7000, "bids": [[99.0, 2.0]], "asks": [[101.0, 3.0], [102.0, 4.0]]}
        self.assertEqual(self.source(answer).book(market("deribit:BTC_USDC", "crypto:BTC", "spot", "USDC")),
                         Book(time=7, bids=[(99, 2)], asks=[(101, 3), (102, 4)]))
        self.assertEqual(self.asked, [("order_book", {"depth": "1000", "instrument_name": "BTC_USDC"})])

    def test_past_funding_never_asks_for_more_than_it_gives_at_a_time(self):
        def fetch(url):
            asked = dict(parse_qsl(url.split("?")[1]))
            first, last = (int(asked[name]) / 3_600_000 for name in ("start_timestamp", "end_timestamp"))
            self.assertLessEqual(last - first, 744, "the most hours it answers for")
            return {"result": [{"timestamp": hour * 3_600_000, "interest_1h": 0.1}
                               for hour in range(math.ceil(first), math.floor(last) + 1)]}
        source = deribit.Source({}, fetch)
        source.now = lambda: 3600 * 5000
        self.assertEqual([rate.time for rate in source.funding(self.perp, 1000)],
                         [3600 * hour for hour in range(4001, 5001)])

    def test_an_option_paid_in_coins(self):
        """At the money for a year, a volatility of 10%, 20% and 30% costs 3.98776%, 7.96557% and 11.92354% of the asset."""
        name, shut = "BTC-1JAN28-100-C", "BTC-1JAN28-200-C"
        listed = [listing(name, contract_size=1, min_trade_amount=0.2), listing(shut, state="closed"),
                  listing("BTC-1JAN28-300-P", strike=300.0)]
        numbers = {"open_interest": 5.0, "volume": 7.0, "mark_iv": 20.0}
        rows = [summary(name, 0.0398776, 0.1192354, 0.0796557, **numbers), summary(shut, 0.1, 0.1, 0.1),
                summary("BTC-1JAN28-300-P", None, None, 2.0, creation_timestamp=START - 4000)]
        pages = {"instruments": listed, "book_summary_by_currency": rows, "index_price": {"index_price": 98.0}}

        def fetch(url):
            page, _, query = url.removeprefix(deribit.API).partition("?")
            self.asked.append((page, dict(parse_qsl(query))))
            return {"result": pages[page]}
        options = replace(self.perp, id="deribit:options/BTC", symbol="BTC", kind=Kind.OPTIONS)
        chain = deribit.Source({}, fetch).options(options)
        option, other = chain.options
        rounded = {part: round(getattr(option, part), 6) for part in ("bid", "ask", "mark")}
        self.assertEqual(replace(option, **rounded), Option(
            market=f"deribit:{name}", side=Side.CALL, strike=100, expiry=EXPIRY / 1000, forward=100, bid=3.908005,
            ask=11.685069, mark=7.806259, coin_bid=0.0398776, coin_ask=0.1192354, coin_mark=0.0796557, iv=0.2, bid_iv=0.1,
            ask_iv=0.3, delta=0.539828, gamma=0.0198476, vega_per_iv_point=0.396953, theta_per_day=-0.0108754,
            open_interest=5, volume_24h=7))
        self.assertEqual(other.market, "deribit:BTC-1JAN28-300-P")
        self.assertEqual((chain.time, chain.index), (START / 1000 - 4, 98), "as old as its oldest price")
        self.assertEqual((chain.terms.contract_size, chain.terms.smallest_trade, chain.terms.quoted_in), (1, 0.1, "BTC"))
        self.assertIn("You buy them with BTC too", chain.terms.pays)
        self.assertCountEqual(self.asked, [
            ("instruments", {"currency": "BTC", "kind": "option"}), ("index_price", {"index_name": "btc_usd"}),
            ("book_summary_by_currency", {"currency": "BTC", "kind": "option"})])
