"""Samples are invented, but shaped like the real thing."""

import unittest
from dataclasses import replace
from types import MappingProxyType
from urllib.parse import parse_qsl

from agent_terminal.errors import TerminalError
from agent_terminal.model import Book, Candle, Event, Kind, Option, Quote, Rate, Side
from agent_terminal.sources import bybit

from .fakes import market, terminal


def listing(**more):
    return {"status": "Trading", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", **more}


def loan(coin, hourly, borrowable=True, most="1000000"):
    return {"currency": coin, "hourlyBorrowRate": hourly, "borrowable": borrowable, "maxBorrowingAmount": most}


class Bybit(unittest.TestCase):
    def source(self, option_coins=(), lending=None, **rows):
        def fetch(url):
            if url.startswith(bybit.BORROWING):
                levels = [{"vipLevel": "VIP-1", "list": [loan("USDT", "0.000001")]}, {"vipLevel": "No VIP", "list": lending}]
                return {"retCode": 0, "time": 1000, "result": {"vipCoinList": levels} if lending else None}
            if "option-base-coins" in url:
                return {"retCode": 0, "result": {"list": [{"baseCoin": coin, "quoteCoin": "USDT", "hasSymbol": has}
                                                          for coin, has in option_coins]}}
            name = "tickers" if "/tickers" in url else url.split("category=")[1].split("&")[0]
            return {"retCode": 0, "time": 1000, "result": {"list": list(rows.get(name, ()))}}
        return bybit.Source({}, fetch)

    def markets(self, linear=(), spot=(), option_coins=()):
        return {m.id: m for m in self.source(option_coins, linear=linear, spot=spot).markets()}

    def test_what_each_market_tracks(self):
        found = self.markets(
            [listing(symbol="STXUSDT", baseCoin="STX"),
             listing(symbol="STXXUSDT", baseCoin="STXX", symbolType="stock", underlyingTicker="STX", marketRegion="US"),
             listing(symbol="1000PEPEUSDT", baseCoin="1000PEPE"), listing(symbol="1INCHUSDT", baseCoin="1INCH"),
             listing(symbol="XAUUSDT", baseCoin="XAU", symbolType="commodity"),
             listing(symbol="OLDUSDT", baseCoin="OLD", status="Closed"),
             listing(symbol="BTCEUR", baseCoin="BTC", quoteCoin="EUR")],
            [listing(symbol="TSLAXUSDT", baseCoin="TSLAX", symbolType="xstocks", xstockMultiplier="1.002"),
             listing(symbol="STXUSDT", baseCoin="STX", xstockMultiplier="1")])
        self.assertEqual({id: (m.asset, m.kind, m.units) for id, m in found.items()}, {
            "bybit:STXUSDT": ("crypto:STX", "perp", 1), "bybit:STXXUSDT": ("stock:STX", "perp", 1),
            "bybit:1000PEPEUSDT": ("crypto:PEPE", "perp", 1000), "bybit:1INCHUSDT": ("crypto:1INCH", "perp", 1),
            "bybit:XAUUSDT": ("commodity:GOLD", "perp", 1), "bybit:spot/TSLAXUSDT": ("stock:TSLA", "token", 1.002),
            "bybit:spot/STXUSDT": ("crypto:STX", "spot", 1)})

    def test_open_interest_counts_each_contract_once(self):
        row = dict.fromkeys(("bid1Price", "ask1Price", "lastPrice"), "2") | {"openInterestValue": "20",
                                                                               "singleOpenInterestValue": "10"}
        quote = self.source(tickers=[row]).quote(market("bybit:BTCUSDT", "crypto:BTC"))
        self.assertEqual(quote.open_interest_usd, 10)

    def test_an_error_inside_a_good_answer_is_still_an_error(self):
        with self.assertRaises(TerminalError):
            bybit.Source({}, lambda url: {"retCode": 10001, "retMsg": "bad"}).markets()

    def test_options_are_on_whatever_the_perp_tracks(self):
        found = self.markets([listing(symbol="STXXUSDT", baseCoin="STXX", symbolType="stock", underlyingTicker="STX",
                                      marketRegion="US"), listing(symbol="SOONUSDT", baseCoin="SOON")],
                             option_coins=[("STXX", 1), ("SOON", 0)])
        options = found["bybit:options/STXX"]
        self.assertEqual((options.asset, options.kind, options.region, options.link),
                         ("stock:STX", "options", "US", "confirmed"))
        self.assertNotIn("bybit:options/SOON", found)

    def test_expired_options_are_left_out_and_zero_means_nobody_is_there(self):
        quote = dict.fromkeys(("bid1Price", "bid1Size", "bid1Iv", "openInterest", "volume24h"), "0") | dict.fromkeys(
            ("ask1Price", "ask1Size", "ask1Iv", "markPrice", "markIv", "delta", "gamma", "vega", "theta"), "0.5") | {
            "underlyingPrice": "390", "indexPrice": "389"}
        source = self.source(
            tickers=[{**quote, "symbol": "TSLA-8JAN27-382.5-P-USDT"}, {**quote, "symbol": "TSLA-21DEC26-390-C-USDT"}],
            option=[{"symbol": "TSLA-8JAN27-382.5-P-USDT", "status": "Trading", "optionsType": "Put", "quoteCoin": "USDT",
                     "deliveryTime": "1799442000000", "lotSizeFilter": {"minOrderQty": "1"}}])
        chain = source.options(market("bybit:options/TSLA", "stock:TSLA", "options"))
        self.assertEqual([(o.side, o.strike, o.expiry, o.bid, o.bid_iv, o.ask, o.open_interest) for o in chain.options],
                         [("put", 382.5, 1799442000, None, None, 0.5, 0)])
        self.assertIn("options on the perp", chain.terms.underlying)
        self.assertIn("BTC itself", source.options(market("bybit:options/BTC", "crypto:BTC", "options")).terms.underlying)
        oil = source.options(market("bybit:options/CL", "commodity:OIL", "options"))
        self.assertIn("options on the perp", oil.terms.underlying)
        self.assertEqual((chain.index, chain.terms.contract_size, chain.terms.smallest_trade), (389, 1, 1))

    def test_splits_and_dividends(self):
        split = {"baseCoin": "TSLA", "actionType": "ReverseSplit", "status": "SUCCESS", "effectiveTime": 5000,
                 "details": {"splitFactor": "10", "splitType": "REVERSE"}}
        dividend = {"baseCoin": "TSLA", "actionType": "Dividend", "status": "WAITING", "effectiveTime": 6000,
                    "details": {"dividendAmountPerShare": "0.25", "dividendCurrency": "USD",
                                "installmentAmountPerShare": "5"}}
        source = self.source(linear=[split], option=[dividend])
        asked, fetch = [], source.fetch
        source.fetch = lambda url: asked.append(url) or fetch(url)
        perp, options = market("bybit:TSLAUSDT", "stock:TSLA"), market("bybit:options/TSLA", "stock:TSLA", "options")
        options.symbol = "TSLA"
        self.assertEqual(source.events(perp), [Event(what="reverse_split", time=5.0, done=True, amount=10.0)])
        self.assertEqual(source.events(options), [Event(what="dividend", time=6.0, done=False, amount=0.25, currency="USD")])
        self.assertTrue(all(url.endswith("baseCoin=TSLA") for url in asked), asked)

    def test_what_it_costs_to_borrow_as_a_yearly_rate_for_an_ordinary_account(self):
        source = self.source(lending=[loan("USDT", "0.000004"), loan("BYUSDT", "", False)])
        self.assertEqual([(m.id, m.asset, m.kind, m.unit) for m in source.markets()],
                         [("bybit:borrow/USDT", "borrow:USDT", "loan", "percent")])
        quote = source.quote(source.markets()[0])
        self.assertEqual((round(quote.price, 6), quote.time), (3.504, 1))
        self.assertIn("The most you can borrow is 1,000,000 USDT.", quote.note)

    def test_a_coin_it_stopped_lending_has_no_rate(self):
        listed = self.source(lending=[loan("USDT", "0.000004")]).markets()[0]
        for lending in (None, [loan("USDT", "", False)], [loan("USDT", "0.000004", False)]):
            with self.assertRaisesRegex(TerminalError, "isn't lending USDT"):
                self.source(lending=lending).quote(listed)

    def test_a_loan_has_no_history_or_order_book(self):
        source = self.source(lending=[loan("BTC", "0.000004")])
        listed = source.markets()[0]
        for ask in (lambda: source.history(listed, "1d", 5), lambda: source.book(listed), lambda: source.funding(listed, 5)):
            with self.assertRaises(TerminalError):
                ask()

    def test_what_a_coin_costs_to_borrow_is_never_given_as_its_price(self):
        t = terminal()
        t.sources["bybit"] = self.source(lending=[loan("HOODX", "0.000004")])
        with self.assertRaises(TerminalError) as caught:
            t.price("HOODX")
        self.assertEqual(caught.exception.code, "which_one")
        self.assertEqual(t.price("borrow:hoodx")["markets"][0]["kind"], "loan")
        with self.assertRaises(TerminalError):
            t.book("borrow:HOODX")


class WhatItSends(unittest.TestCase):
    """Every number lands in the right place, and we ask for the right thing."""

    PERP = market("bybit:BTCUSDT", "crypto:BTC")
    SPOT = replace(PERP, id="bybit:spot/BTCUSDT", kind=Kind.SPOT)
    ON_PERPS = MappingProxyType({"category": "linear", "symbol": "BTCUSDT"})

    def source(self, **pages):
        """Each page is named by how its address ends."""
        self.asked = []

        def fetch(url):
            path, query = url.split("?")
            self.asked.append(dict(parse_qsl(query)))
            return {"retCode": 0, "time": 5000, "result": pages[path.split("/")[-1].replace("-", "_")]}
        return bybit.Source({}, fetch)

    def test_a_price(self):
        row = {"bid1Price": "99", "ask1Price": "101", "lastPrice": "100", "markPrice": "100.5", "fundingRate": "-0.0001",
               "fundingIntervalHour": "4", "turnover24h": "7000", "singleOpenInterestValue": "900"}
        source = self.source(tickers={"list": [row]})
        self.assertEqual(source.quote(self.PERP), Quote(
            market="bybit:BTCUSDT", time=5, bid=99, ask=101, last=100, mark=100.5, funding_rate=-0.0001, funding_hours=4,
            volume_24h_usd=7000, open_interest_usd=900))
        spot = source.quote(self.SPOT)
        self.assertEqual((spot.funding_rate, spot.funding_hours), (None, None), "only perps have funding")
        self.assertEqual(self.asked, [self.ON_PERPS, {"category": "spot", "symbol": "BTCUSDT"}])

    def test_what_it_leaves_out_stays_missing(self):
        row = {"bid1Price": "", "ask1Price": "", "lastPrice": "100"}
        quote = self.source(tickers={"list": [row]}).quote(self.PERP)
        self.assertEqual(quote, Quote(market="bybit:BTCUSDT", time=5, last=100))

    def test_past_prices_oldest_first(self):
        rows = [["120000", "5", "8", "4", "6", "70", "0"], ["60000", "1", "4", "0.5", "3", "10", "0"]]
        past = self.source(kline={"list": rows}).history(self.PERP, "4h", 2)
        self.assertEqual(past, [Candle(time=60, open=1, high=4, low=0.5, close=3, volume=10),
                                Candle(time=120, open=5, high=8, low=4, close=6, volume=70)])
        self.assertEqual(self.asked, [{**self.ON_PERPS, "interval": "240", "limit": "2"}])

    def test_past_funding_oldest_first(self):
        rows = [{"fundingRateTimestamp": "7200000", "fundingRate": "-0.0002"},
                {"fundingRateTimestamp": "3600000", "fundingRate": "0.0001"}]
        source = self.source(history={"list": rows})
        source.now = lambda: 8000
        self.assertEqual(source.funding(self.PERP, 2), [Rate(time=3600, rate=0.0001), Rate(time=7200, rate=-0.0002)])
        self.assertEqual(self.asked, [{**self.ON_PERPS, "limit": "2", "endTime": "8000000"}])

    def test_the_order_book(self):
        book = self.source(orderbook={"ts": 7000, "b": [["99", "2"]], "a": [["101", "3"], ["102", "4"]]}).book(self.PERP)
        self.assertEqual(book, Book(time=7, bids=[(99, 2)], asks=[(101, 3), (102, 4)]))

    def test_lists_come_in_pages(self):
        pages = {"": ("two", "BTC"), "two": ("", "ETH")}

        def fetch(url):
            asked = dict(parse_qsl(url.split("?")[1], keep_blank_values=True))
            more, coin = pages[asked["cursor"]] if asked.get("category") == "linear" else ("", None)
            rows = [listing(symbol=f"{coin}USDT", baseCoin=coin)] if coin else []
            return {"retCode": 0, "time": 0, "result": {"list": rows, "nextPageCursor": more}}
        self.assertEqual([m.id for m in bybit.Source({}, fetch).markets()], ["bybit:BTCUSDT", "bybit:ETHUSDT"])

    def test_an_option(self):
        """Every number is different, so none can be mistaken for another."""
        name = "BTC-8JAN27-50000-C-USDT"
        numbers = {"bid1Price": "1", "ask1Price": "2", "bid1Size": "3", "ask1Size": "4", "markPrice": "5", "markIv": "0.6",
                   "bid1Iv": "0.7", "ask1Iv": "0.8", "delta": "0.9", "gamma": "0.1", "vega": "11", "theta": "-12",
                   "openInterest": "13", "volume24h": "14", "underlyingPrice": "15", "indexPrice": "16"}
        listed = {"symbol": name, "status": "Trading", "optionsType": "Call", "quoteCoin": "USDT",
                  "deliveryTime": "1799442000000", "lotSizeFilter": {"minOrderQty": "0.01"}}
        chain = self.source(tickers={"list": [{**numbers, "symbol": name}]}, instruments_info={"list": [listed]}).options(
            market("bybit:options/BTC", "crypto:BTC", "options"))
        self.assertEqual(chain.options, [Option(
            market=f"bybit:{name}", side=Side.CALL, strike=50000, expiry=1799442000, forward=15, bid=1, ask=2, bid_size=3,
            ask_size=4, mark=5, iv=0.6, bid_iv=0.7, ask_iv=0.8, delta=0.9, gamma=0.1, vega_per_iv_point=11,
            theta_per_day=-12, open_interest=13, volume_24h=14)])
        self.assertEqual((chain.time, chain.index, chain.terms.smallest_trade, chain.terms.quoted_in), (5, 16, 0.01, "USDT"))
