"""Samples are invented, but shaped like the real thing."""

import unittest
from collections import Counter
from unittest import mock

from agent_terminal.errors import TerminalError
from agent_terminal.model import Candle, Quote, Rate, from_iso, iso
from agent_terminal.sources import hyperliquid

from .fakes import market

TOKENS = [("USDC", None), ("UBTC", "Unit Bitcoin"), ("UNI", "Uniswap"), ("FAKE", "Bitcoin"), ("USDH", "USDH")]
PAIRS = [([1, 0], "50000"), ([2, 0], "20000"), ([3, 0], "9000"), ([1, 4], "50000")]
SPOT = [{"tokens": [{"index": index, "name": name, "fullName": full} for index, (name, full) in enumerate(TOKENS)],
         "universe": [{"tokens": pair, "name": f"@{number}"} for number, (pair, _) in enumerate(PAIRS)]},
        [{"coin": f"@{number}", "dayNtlVlm": volume, "markPx": "7"} for number, (_, volume) in enumerate(PAIRS)]]


class Hyperliquid(unittest.TestCase):
    def source(self, note):
        def fetch(url, body):
            return {"perpConciseAnnotations": [["xyz:TSLA", {"category": "stocks", "keywords": ["tesla"]}],
                                               ["xyz:CL", {"category": "commodities"}]],
                    "allPerpMetas": [{"universe": [{"name": "BTC"}, {"name": "kPEPE"},
                                                   {"name": "GONE", "isDelisted": True}]},
                                     {"universe": [{"name": "xyz:TSLA"}, {"name": "xyz:CL"}, {"name": "io:MYSTERY"}]}],
                    "spotMetaAndAssetCtxs": SPOT, "perpAnnotation": {"description": note}}[body["type"]]
        return hyperliquid.Source({}, fetch)

    def test_what_each_market_tracks(self):
        found = {m.symbol: (m.asset, m.units) for m in self.source("").markets() if m.kind == "perp"}
        self.assertEqual(found, {"BTC": ("crypto:BTC", 1), "kPEPE": ("crypto:PEPE", 1000), "xyz:TSLA": ("stock:TSLA", 1),
                                 "xyz:CL": ("commodity:WTI", 1), "io:MYSTERY": ("other:MYSTERY", 1)})

    def test_spot_is_only_what_people_trade_for_usdc(self):
        found = {m.id: (m.symbol, m.asset) for m in self.source("").markets() if m.kind == "spot"}
        self.assertEqual(found, {"hyperliquid:spot/UBTC": ("@0", "crypto:BTC"),
                                 "hyperliquid:spot/UNI": ("@1", "crypto:UNI")})

    def test_spot_has_no_funding(self):
        def fetch(url, body):
            return {"spotMetaAndAssetCtxs": SPOT, "l2Book": {"time": 1000, "levels": [[], []]}}[body["type"]]
        source, spot = hyperliquid.Source({}, fetch), market("hyperliquid:@0", "crypto:BTC", "spot", "USDC")
        quote = source.quote(spot)
        self.assertEqual((quote.mark, quote.volume_24h_usd, quote.funding_rate, quote.funding_hours), (7, 50000, None, None))
        self.assertRaises(TerminalError, source.funding, spot, 5)

    def test_confirmed_only_when_the_venue_names_the_share(self):
        for note, expected in (("Tracks 1 share of Tesla (Nasdaq: TSLA)", "confirmed"), ("Tracks Tesla", "ticker_only"),
                               ("Tracks Ford (NYSE: F)", "ticker_only")):
            source = self.source(note)
            tesla = next(m for m in source.markets() if m.symbol == "xyz:TSLA")
            self.assertEqual(source.confirm(tesla).link, expected, note)


BOOKS = {"#100": ([["0.24", "80"]], [["0.26", "60"]]), "#110": ([["0.3", "5"]], [["0.32", "5"]]),
         "#120": ([], [["0.6", "9"]]), "#130": ([["0.4", "1"]], [["0.5", "1"]])}
TOUCH = "perp:BTC|priceDescription:BTC-USDC perp mark|seconds:3|target:{}|time:20270101-0000"


class OpenInterest(unittest.TestCase):
    def quote(self, **numbers):
        def fetch(url, body):
            return {"metaAndAssetCtxs": [{"universe": [{"name": "BTC"}]}, [numbers]],
                    "l2Book": {"time": 1000, "levels": [[], []]}}[body["type"]]
        return hyperliquid.Source({}, fetch).quote(market("hyperliquid:BTC", "crypto:BTC"))

    def test_counts_each_contract_once(self):
        self.assertEqual(self.quote(openInterest="10", markPx="3").open_interest_usd, 15)

    def test_missing_stays_missing(self):
        self.assertIsNone(self.quote(openInterest="10").open_interest_usd)
        self.assertIsNone(self.quote(markPx="3").open_interest_usd)


class Questions(unittest.TestCase):
    def setUp(self):
        self.asked, self.mark = Counter(), "45000"
        listed = [("template:priceTouch", TOUCH.format(50000)), ("template:priceTouch", TOUCH.format(40000)),
                  ("template:binaryPrice", "perp:BTC|priceDescription:the BTC trade|threshold:44000|time:20261225-0800"),
                  ("Recurring", "class:priceBinary|underlying:BTC|expiry:20261223-0615|targetPrice:45100|period:1d"),
                  ("template:binaryPrice", TOUCH.format(9).replace("BTC", "ETH")), ("Team wins", "sport:Basketball"),
                  ("template:scalarPrice", "high:46000|low:44000|perp:BTC|time:20261225-0800"),
                  ("Recurring", "class:priceBinary|underlying:BTC|expiry:20261222-1200|targetPrice:45100|period:15m")]

        def fetch(url, body):
            self.asked[body["type"]] += 1
            return {"outcomeMeta": lambda: {"outcomes": [{"outcome": n, "name": name, "description": text}
                                                         for n, (name, text) in enumerate(listed, 10)]},
                    "metaAndAssetCtxs": lambda: [{"universe": [{"name": "BTC"}]}, [{"markPx": self.mark}]],
                    "l2Book": lambda: {"time": 1000, "levels": [[{"px": p, "sz": s} for p, s in side]
                                                                for side in BOOKS[body["coin"]]]}}[body["type"]]()
        self.source = hyperliquid.Source({}, fetch)
        self.source.now = lambda: from_iso("2026-12-22T12:00:00Z")
        self.bitcoin = market("hyperliquid:BTC", "crypto:BTC", unit="USD")

    def test_groups_the_lines_and_reads_their_terms(self):
        touch, settle, daily = self.source.questions("crypto:BTC", [self.bitcoin])
        self.assertEqual([(line.market, line.above, line.below, line.bid, line.ask) for line in touch.lines],
                         [("hyperliquid:#100", 50000, None, 0.24, 0.26), ("hyperliquid:#110", None, 40000, 0.3, 0.32)])
        self.assertEqual((touch.pays_on, iso(touch.ends), touch.decided_by),
                         ("touch", "2027-01-01T00:00:00Z", "BTC-USDC perp mark"))
        self.assertEqual((settle.pays_on, iso(settle.ends), settle.lines[0].above, settle.lines[0].bid),
                         ("settle", "2026-12-25T08:00:00Z", 44000, None))
        self.assertEqual(touch.rules, TOUCH.format(50000))
        self.assertEqual((iso(daily.ends), daily.lines[0].above), ("2026-12-23T06:15:00Z", 45100))

    def test_one_that_has_ended_isnt_asked_about(self):
        self.assertNotIn("#170", BOOKS, "its orders are gone, so asking would fail")
        self.assertEqual(len(self.source.questions("crypto:BTC", [self.bitcoin])), 3)
        self.source.now = lambda: from_iso("2026-12-22T11:59:00Z")
        with self.assertRaises(KeyError):
            self.source.questions("crypto:BTC", [self.bitcoin])

    def test_without_a_price_it_doesnt_guess_which_side_a_touch_is_on(self):
        self.mark = None
        with self.assertRaises(TerminalError):
            self.source.questions("crypto:BTC", [self.bitcoin])

    def test_doesnt_ask_about_things_it_doesnt_list(self):
        self.assertEqual((self.source.questions("stock:F", []), self.asked), ([], {}))


class WhatItSends(unittest.TestCase):
    """Every number lands in the right place, and we ask for the right thing."""

    def setUp(self):
        self.asked = []
        self.bitcoin, self.tesla = market("hyperliquid:BTC", "crypto:BTC"), market("hyperliquid:xyz:TSLA", "stock:TSLA")
        self.enterContext(mock.patch.object(hyperliquid.time, "time", return_value=10_000.0))

    def source(self, **pages):
        def fetch(url, body):
            self.asked.append(body)
            return pages[body["type"]]
        made = hyperliquid.Source({}, fetch)
        made.now = lambda: 10_000.0
        return made

    def test_a_price(self):
        for listed, venue in ((self.bitcoin, {}), (self.tesla, {"dex": "xyz"})):
            numbers = {"openInterest": "10", "markPx": "100.5", "funding": "-0.0001", "dayNtlVlm": "7000"}
            source = self.source(
                metaAndAssetCtxs=[{"universe": [{"name": "OTHER"}, {"name": listed.symbol}]}, [{"markPx": "1"}, numbers]],
                l2Book={"time": 5000, "levels": [[{"px": "99", "sz": "2"}], [{"px": "101", "sz": "3"}]]})
            self.asked.clear()
            self.assertEqual(source.quote(listed), Quote(
                market=listed.id, time=5, bid=99, ask=101, mark=100.5, funding_rate=-0.0001, funding_hours=1,
                volume_24h_usd=7000, open_interest_usd=502.5))
            self.assertEqual(self.asked, [{"type": "metaAndAssetCtxs", **venue}, {"type": "l2Book", "coin": listed.symbol}])

    def test_past_prices(self):
        rows = [{"t": 1000 * time, "o": "1", "h": "4", "l": "0.5", "c": "3", "v": "10"} for time in (2700, 3600, 7200)]
        past = self.source(candleSnapshot=rows).history(self.bitcoin, "1h", 2)
        self.assertEqual(past, [Candle(time=time, open=1, high=4, low=0.5, close=3, volume=10) for time in (3600, 7200)])
        self.assertEqual(self.asked[0]["req"],
                         {"coin": "BTC", "interval": "1h", "startTime": 2_800_000, "endTime": 10_000_000})

    def test_past_funding(self):
        rows = [{"time": 5_000_000, "fundingRate": "0.0001"}, {"time": 8_600_000, "fundingRate": "-0.0002"}]
        self.assertEqual(self.source(fundingHistory=rows).funding(self.bitcoin, 2),
                         [Rate(time=5000, rate=0.0001), Rate(time=8600, rate=-0.0002)])
        self.assertEqual(self.asked, [
            {"type": "fundingHistory", "coin": "BTC", "startTime": 2_800_000, "endTime": 10_000_000}])
