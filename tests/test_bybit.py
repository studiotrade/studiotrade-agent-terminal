"""Samples are invented, but shaped like the real thing."""

import unittest
from dataclasses import replace
from types import MappingProxyType
from urllib.parse import parse_qsl

from agent_terminal.errors import TerminalError
from agent_terminal.model import Book, Candle, Event, Kind, Market, Option, Quote, Rate, Side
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
            if url.split("?")[0] == f"{bybit.API}option-base-coins":
                return {"retCode": 0, "result": {"list": [{"baseCoin": coin, "quoteCoin": quoted, "hasSymbol": has}
                                                          for coin, has, quoted in option_coins]}}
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
             listing(symbol="SPYUSDT", baseCoin="SPY", symbolType="ETF", underlyingTicker="SPY"),
             listing(symbol="EURUSDT", baseCoin="EUR", symbolType="forex"),
             listing(symbol="100TENUSDT", baseCoin="100TEN", symbolType="stock"),
             listing(symbol="BTCUSDT-26MAR27", baseCoin="BTC", contractType="LinearFutures"),
             listing(symbol="OLDUSDT", baseCoin="OLD", status="Closed"),
             listing(symbol="BTCEUR", baseCoin="BTC", quoteCoin="EUR")],
            [listing(symbol="TSLAXUSDT", baseCoin="TSLAX", symbolType="xstocks", xstockMultiplier="1.002"),
             listing(symbol="NEWXUSDT", baseCoin="NEWX", symbolType="xstocks", xstockMultiplier=""),
             listing(symbol="STXUSDT", baseCoin="STX", xstockMultiplier="1")])
        self.assertEqual({id: (m.asset, m.kind, m.units) for id, m in found.items()}, {
            "bybit:STXUSDT": ("crypto:STX", "perp", 1), "bybit:STXXUSDT": ("stock:STX", "perp", 1),
            "bybit:1000PEPEUSDT": ("crypto:PEPE", "perp", 1000), "bybit:1INCHUSDT": ("crypto:1INCH", "perp", 1),
            "bybit:XAUUSDT": ("commodity:GOLD", "perp", 1), "bybit:SPYUSDT": ("stock:SPY", "perp", 1),
            "bybit:EURUSDT": ("fx:EURUSD", "perp", 1), "bybit:100TENUSDT": ("stock:100TEN", "perp", 1),
            "bybit:BTCUSDT-26MAR27": ("crypto:BTC", "future", 1), "bybit:spot/TSLAXUSDT": ("stock:TSLA", "token", 1.002),
            "bybit:spot/NEWXUSDT": ("stock:NEW", "token", 1), "bybit:spot/STXUSDT": ("crypto:STX", "spot", 1)})

    def test_everything_it_says_about_a_market(self):
        """A share is only confirmed when Bybit names the ticker."""
        found = self.markets(
            [listing(symbol="TSLAUSDT", baseCoin="TSLA", symbolType="stock", underlyingTicker="TSLA", marketRegion="US",
                     fullName="Tesla Inc"),
             listing(symbol="FUSDT", baseCoin="F", symbolType="stock"),
             listing(symbol="BTCUSDC", baseCoin="BTC", quoteCoin="USDC"),
             listing(symbol="XAUUSDT", baseCoin="XAU", symbolType="commodity")],
            [listing(symbol="TSLAXUSDT", baseCoin="TSLAX", symbolType="xstocks", xstockMultiplier="1.002"),
             listing(symbol="BTCUSDC", baseCoin="BTC", quoteCoin="USDC")], [("TSLA", 1, "USDT")])
        tesla = {"source": "bybit", "asset": "stock:TSLA", "unit": "USDT", "region": "US"}
        bitcoin = {"source": "bybit", "asset": "crypto:BTC", "unit": "USDC", "link": "ticker_only", "symbol": "BTCUSDC"}
        self.assertCountEqual(found.values(), [
            Market(id="bybit:TSLAUSDT", symbol="TSLAUSDT", kind="perp", name="Tesla Inc", link="confirmed", **tesla),
            Market(id="bybit:FUSDT", symbol="FUSDT", source="bybit", asset="stock:F", kind="perp", unit="USDT",
                   link="ticker_only"),
            Market(id="bybit:BTCUSDC", kind="perp", **bitcoin),
            Market(id="bybit:XAUUSDT", symbol="XAUUSDT", source="bybit", asset="commodity:GOLD", kind="perp", unit="USDT",
                   link="confirmed"),
            Market(id="bybit:options/TSLA", symbol="TSLA", kind="options", name="Tesla Inc", link="confirmed", **tesla),
            Market(id="bybit:spot/TSLAXUSDT", symbol="TSLAXUSDT", kind="token", units=1.002, link="ticker_only", **tesla),
            Market(id="bybit:spot/BTCUSDC", kind="spot", **bitcoin)])

    def test_open_interest_counts_each_contract_once(self):
        row = dict.fromkeys(("bid1Price", "ask1Price", "lastPrice"), "2") | {"openInterestValue": "20",
                                                                               "singleOpenInterestValue": "10"}
        quote = self.source(tickers=[row]).quote(market("bybit:BTCUSDT", "crypto:BTC"))
        self.assertEqual(quote.open_interest_usd, 10)

    def test_an_error_inside_a_good_answer_is_still_an_error(self):
        with self.assertRaisesRegex(TerminalError, "Bybit said: bad symbol") as caught:
            bybit.Source({}, lambda url: {"retCode": 10001, "retMsg": "bad symbol"}).markets()
        self.assertEqual(caught.exception.code, "source_error")

    def test_options_are_on_whatever_the_perp_tracks(self):
        found = self.markets([listing(symbol="STXXUSDT", baseCoin="STXX", symbolType="stock", underlyingTicker="STX",
                                      marketRegion="US"), listing(symbol="SOONUSDT", baseCoin="SOON"),
                              listing(symbol="COINUSDT", baseCoin="COIN")],
                             option_coins=[("STXX", 1, "USDT"), ("SOON", 0, "USDT"), ("COIN", 1, "BTC"),
                                           ("NOPERP", 1, "USDT")])
        options = found["bybit:options/STXX"]
        self.assertEqual((options.asset, options.kind, options.region, options.link),
                         ("stock:STX", "options", "US", "confirmed"))
        self.assertEqual([name for name in found if "options" in name], ["bybit:options/STXX"])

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
        forward = {**split, "actionType": "ForwardSplit", "status": "WAITING", "details": {"splitFactor": "3"}}
        source = self.source(linear=[split, forward], option=[dividend])
        asked, fetch = [], source.fetch
        source.fetch = lambda url: asked.append(url) or fetch(url)
        perp, options = market("bybit:TSLAUSDT", "stock:TSLA"), market("bybit:options/TSLA", "stock:TSLA", "options")
        options.symbol = "TSLA"
        self.assertEqual(source.events(perp), [Event(what="reverse_split", time=5.0, done=True, amount=10.0),
                                               Event(what="split", time=5.0, done=False, amount=3.0)])
        self.assertEqual(source.events(options), [Event(what="dividend", time=6.0, done=False, amount=0.25, currency="USD")])
        self.assertEqual(asked, [f"{bybit.API}corporate-action?category={category}&baseCoin=TSLA"
                                 for category in ("linear", "option")])

    def test_what_it_costs_to_borrow_as_a_yearly_rate_for_an_ordinary_account(self):
        source = self.source(lending=[loan("USDT", "0.000004"), loan("BYUSDT", "", False)])
        self.assertEqual(source.markets(), [Market(id="bybit:borrow/USDT", source="bybit", symbol="borrow/USDT",
                                                   asset="borrow:USDT", kind="loan", unit="percent", link="confirmed",
                                                   name="Borrowing USDT")])
        quote = source.quote(source.markets()[0])
        self.assertEqual((round(quote.price, 6), quote.time), (3.504, 1))
        self.assertTrue(quote.note.endswith(" The most you can borrow is 1,000,000 USDT."), quote.note)
        unsaid = self.source(lending=[loan("USDT", "0.000004", most="")]).quote(source.markets()[0])
        self.assertTrue(unsaid.note.endswith("charged every hour."), unsaid.note)

    def test_a_coin_it_stopped_lending_has_no_rate(self):
        listed = self.source(lending=[loan("USDT", "0.000004")]).markets()[0]
        for lending in (None, [loan("USDT", "", False)], [loan("USDT", "0.000004", False)]):
            with self.assertRaisesRegex(TerminalError, "isn't lending USDT") as caught:
                self.source(lending=lending).quote(listed)
            self.assertEqual(caught.exception.code, "no_price")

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
        self.assertEqual(quote, Quote(market="bybit:BTCUSDT", time=None, time_from="last_trade", last=100))

    def test_it_doesnt_say_when_the_last_trade_was_so_a_price_from_one_has_no_time(self):
        row = {"bid1Price": "99", "ask1Price": "101", "lastPrice": "100", "markPrice": "100.5"}
        for change, price, time, time_from in (
                ({"bid1Price": ""}, 100, None, "last_trade"), ({"ask1Price": "0"}, 100, None, "last_trade"),
                ({"bid1Price": "", "lastPrice": ""}, 100.5, 5, "exchange")):
            quote = self.source(tickers={"list": [{**row, **change}]}).quote(self.PERP)
            self.assertEqual((quote.price, quote.time, quote.time_from), (price, time, time_from), change)

    def test_past_prices_oldest_first(self):
        rows = [["120000", "5", "8", "4", "6", "70", "0"], ["60000", "1", "4", "0.5", "3", "10", "0"]]
        past = self.source(kline={"list": rows}).history(self.PERP, "4h", 2)
        self.assertEqual(past, [Candle(time=60, open=1, high=4, low=0.5, close=3, volume=10),
                                Candle(time=120, open=5, high=8, low=4, close=6, volume=70)])
        self.assertEqual(self.asked, [{**self.ON_PERPS, "interval": "240", "limit": "2"}])

    def test_the_length_of_candle_it_asks_for(self):
        source = self.source(kline={"list": []})
        for interval, theirs in (("1m", "1"), ("5m", "5"), ("15m", "15"), ("1h", "60"), ("4h", "240"), ("1d", "D")):
            source.history(self.PERP, interval, 2)
            self.assertEqual(self.asked.pop()["interval"], theirs)

    def test_past_funding_oldest_first(self):
        rows = [{"fundingRateTimestamp": "7200000", "fundingRate": "-0.0002"},
                {"fundingRateTimestamp": "3600000", "fundingRate": "0.0001"}]
        source = self.source(history={"list": rows})
        source.now = lambda: 8000
        self.assertEqual(source.funding(self.PERP, 2), [Rate(time=3600, rate=0.0001), Rate(time=7200, rate=-0.0002)])
        self.assertEqual(self.asked, [{**self.ON_PERPS, "limit": "2", "endTime": "8000000"}])

    def test_only_perps_have_funding(self):
        with self.assertRaisesRegex(TerminalError, "doesn't offer funding for"):
            self.source(history={"list": []}).funding(self.SPOT, 2)

    def test_past_funding_never_asks_for_more_than_it_gives_at_a_time(self):
        now = 8 * 3600 * 1000

        def fetch(url):
            asked = {name: int(value) for name, value in parse_qsl(url.split("?")[1]) if value.isdigit()}
            if asked["limit"] > 200:
                return {"retCode": 10001, "retMsg": "limit is too big"}
            newest = asked["endTime"] // 28_800_000
            return {"retCode": 0, "result": {"list": [{"fundingRateTimestamp": str(28_800_000 * n), "fundingRate": "0.1"}
                                                      for n in range(newest, newest - asked["limit"], -1)]}}
        source = bybit.Source({}, fetch)
        source.now = lambda: now
        self.assertEqual([rate.time for rate in source.funding(self.PERP, 450)], [28_800 * n for n in range(551, 1001)])

    def test_a_payment_sent_twice_doesnt_take_the_place_of_an_older_one(self):
        paid = [{"fundingRateTimestamp": str(28_800_000 * n), "fundingRate": "0.1"}
                for n in (1000, 1000, *range(999, 900, -1))]

        def fetch(url):
            asked = dict(parse_qsl(url.split("?")[1]))
            older = [row for row in paid if int(row["fundingRateTimestamp"]) <= int(asked["endTime"])]
            return {"retCode": 0, "result": {"list": older[:int(asked["limit"])]}}
        source = bybit.Source({}, fetch)
        source.now = lambda: 28_800 * 1000
        self.assertEqual([rate.time for rate in source.funding(self.PERP, 3)], [28_800 * n for n in (998, 999, 1000)])

    def test_who_and_what_it_asks_about_borrowing(self):
        source = self.source(data={"vipCoinList": [{"vipLevel": "No VIP", "list": [loan("ETH", "0.000004")]}]})
        source.quote(market("bybit:borrow/ETH", "borrow:ETH", "loan", "percent"))
        self.assertEqual(self.asked, [{"vipLevel": "No VIP", "currency": "ETH"}])

    def test_the_order_book(self):
        book = self.source(orderbook={"ts": 7000, "b": [["99", "2"]], "a": [["101", "3"], ["102", "4"]]}).book(self.PERP)
        self.assertEqual(book, Book(time=7, bids=[(99, 2)], asks=[(101, 3), (102, 4)]))
        self.assertEqual(self.asked, [{**self.ON_PERPS, "limit": "1000"}])

    def test_lists_come_in_pages(self):
        pages = {"": ("two", "BTC"), "two": ("", "ETH")}

        def fetch(url):
            asked = dict(parse_qsl(url.split("?")[1], keep_blank_values=True))
            self.assertEqual(asked.get("limit", "1000"), "1000", "the most it gives at a time")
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
        other = {**listed, "symbol": "BTC-8JAN27-60000-C-USDT", "lotSizeFilter": {"minOrderQty": "0.1"}}
        options = replace(self.PERP, id="bybit:options/BTC", symbol="BTC", kind=Kind.OPTIONS)
        chain = self.source(tickers={"list": [{**numbers, "symbol": name}]},
                            instruments_info={"list": [listed, other]}).options(options)
        self.assertEqual(chain.options, [Option(
            market=f"bybit:{name}", side=Side.CALL, strike=50000, expiry=1799442000, forward=15, bid=1, ask=2, bid_size=3,
            ask_size=4, mark=5, iv=0.6, bid_iv=0.7, ask_iv=0.8, delta=0.9, gamma=0.1, vega_per_iv_point=11,
            theta_per_day=-12, open_interest=13, volume_24h=14)])
        self.assertEqual((chain.time, chain.index, chain.terms.smallest_trade, chain.terms.quoted_in), (5, 16, 0.01, "USDT"))
        self.assertEqual(self.asked, [{"category": "option", "limit": "1000", "baseCoin": "BTC"},
                                      {"category": "option", "baseCoin": "BTC"}])

    def test_no_options_is_an_empty_list(self):
        chain = self.source(tickers={"list": []}, instruments_info={"list": []}).options(
            market("bybit:options/BTC", "crypto:BTC", "options"))
        self.assertEqual((chain.options, chain.index), ([], None))
