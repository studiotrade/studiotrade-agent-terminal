"""Samples are invented, but shaped like the real thing."""

import unittest

from agent_terminal.errors import TerminalError
from agent_terminal.model import Event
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
