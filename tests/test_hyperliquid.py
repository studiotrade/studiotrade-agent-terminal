"""Samples are invented, but shaped like the real thing."""

import unittest
from collections import Counter
from types import MappingProxyType
from unittest import mock

from agent_terminal.errors import TerminalError
from agent_terminal.model import Candle, Line, Market, Question, Quote, Rate, from_iso, iso
from agent_terminal.sources import hyperliquid

from .fakes import market

TOKENS = [("USDC", None), ("UBTC", "Unit Bitcoin"), ("UNI", "Uniswap"), ("FAKE", "Bitcoin"), ("USDH", "USDH"),
          ("TRUST", "Unit Trust")]
PAIRS = [([1, 0], "50000"), ([2, 0], "10001"), ([3, 0], "9999"), ([1, 4], "50000"), ([5, 0], "50000")]
SPOT = [{"tokens": [{"index": index, "name": name, "fullName": full} for index, (name, full) in enumerate(TOKENS)],
         "universe": [{"tokens": pair, "name": f"@{number}"} for number, (pair, _) in enumerate(PAIRS)]
         + [{"tokens": [3, 0], "name": "NEVER/TRADED"}]},
        [{"coin": f"@{number}", "dayNtlVlm": volume, "markPx": "7"} for number, (_, volume) in enumerate(PAIRS)]]


class Hyperliquid(unittest.TestCase):
    LABELS = MappingProxyType({
        "xyz:TSLA": {"category": "stocks", "keywords": ["tesla", "ev maker"]},
        "xyz:CL": {"category": "commodities", "displayName": "OIL2"},
        "xyz:BRKB": {"category": "stock", "displayName": "BRK.B"}, "xyz:F": {"category": "stocks", "displayName": "Ford"},
        "xyz:SPX": {"category": "indices"},
        "xyz:EUR": {"category": "fx"}, "io:JPY": {"category": "FX"}, "io:10Y": {"category": "rates"},
        "io:DOGE": {"category": "crypto"}, "io:MYSTERY": None})

    def source(self, annotation):
        self.asked = []

        def fetch(url, body):
            self.asked.append((url, body))
            return {"perpConciseAnnotations": [[name, label] for name, label in self.LABELS.items() if label],
                    "allPerpMetas": [{"universe": [{"name": "BTC"}, {"name": "kPEPE"},
                                                   {"name": "GONE", "isDelisted": True}]},
                                     {"universe": [{"name": name} for name in self.LABELS]}],
                    "spotMetaAndAssetCtxs": SPOT, "perpAnnotation": annotation}[body["type"]]
        return hyperliquid.Source({}, fetch)

    def test_what_each_market_tracks(self):
        found = {m.symbol: (m.asset, m.units) for m in self.source(None).markets() if m.kind == "perp"}
        self.assertEqual(found, {
            "BTC": ("crypto:BTC", 1), "kPEPE": ("crypto:PEPE", 1000), "xyz:TSLA": ("stock:TSLA", 1),
            "xyz:CL": ("commodity:WTI", 1), "xyz:BRKB": ("stock:BRK.B", 1), "xyz:F": ("stock:F", 1),
            "xyz:SPX": ("index:SP500", 1), "xyz:EUR": ("fx:EURUSD", 1), "io:JPY": ("fx:USDJPY", 1),
            "io:10Y": ("yield:US10Y", 1), "io:DOGE": ("crypto:DOGE", 1), "io:MYSTERY": ("other:MYSTERY", 1)})

    def test_everything_it_says_about_a_market(self):
        found = {m.id: m for m in self.source(None).markets()}
        same = {"source": "hyperliquid", "link": "ticker_only"}
        for expected in (
                Market(id="hyperliquid:BTC", symbol="BTC", asset="crypto:BTC", kind="perp", unit="USD", **same),
                Market(id="hyperliquid:xyz:TSLA", symbol="xyz:TSLA", asset="stock:TSLA", kind="perp", unit="USD",
                       words="tesla ev maker", **same),
                Market(id="hyperliquid:io:MYSTERY", symbol="io:MYSTERY", asset="other:MYSTERY", kind="perp", unit="USD",
                       **same),
                Market(id="hyperliquid:spot/UBTC", symbol="@0", asset="crypto:BTC", kind="spot", unit="USDC",
                       words="Unit Bitcoin", **same)):
            self.assertEqual(found[expected.id], expected)
        self.assertEqual({url for url, _ in self.asked}, {"https://api.hyperliquid.xyz/info"})

    def test_spot_is_only_what_people_trade_for_usdc(self):
        found = {m.id: (m.symbol, m.asset) for m in self.source(None).markets() if m.kind == "spot"}
        self.assertEqual(found, {"hyperliquid:spot/UBTC": ("@0", "crypto:BTC"), "hyperliquid:spot/UNI": ("@1", "crypto:UNI"),
                                 "hyperliquid:spot/TRUST": ("@4", "crypto:TRUST")})

    def test_spot_has_no_funding(self):
        def fetch(url, body):
            return {"spotMetaAndAssetCtxs": SPOT, "l2Book": {"time": 1000, "levels": [[], []]}}[body["type"]]
        source, spot = hyperliquid.Source({}, fetch), market("hyperliquid:@0", "crypto:BTC", "spot", "USDC")
        quote = source.quote(spot)
        self.assertEqual((quote.mark, quote.volume_24h_usd, quote.funding_rate, quote.funding_hours), (7, 50000, None, None))
        with self.assertRaisesRegex(TerminalError, "doesn't offer funding for"):
            source.funding(spot, 5)

    def test_confirmed_only_when_the_venue_names_the_share(self):
        for annotation, expected in (
                ({"description": "Tracks 1 share of Tesla (Nasdaq: TSLA)"}, ("confirmed", "US")),
                ({"description": "Tracks Tesla"}, ("ticker_only", "")), ({"description": None}, ("ticker_only", "")),
                ({"description": "Tracks Ford (NYSE: F)"}, ("ticker_only", "")), (None, ("ticker_only", ""))):
            tesla = self.source(annotation).confirm(market("hyperliquid:xyz:TSLA", "stock:TSLA"))
            self.assertEqual((tesla.link, tesla.region), expected, annotation)
            self.assertEqual([body for _, body in self.asked], [{"type": "perpAnnotation", "coin": "xyz:TSLA"}])

    def test_only_shares_are_looked_up(self):
        source = self.source({"description": "Tracks oil (NYSE: CL)"})
        for listed in (market("hyperliquid:BTC", "crypto:BTC"), market("hyperliquid:xyz:CL", "commodity:WTI")):
            self.assertEqual((source.confirm(listed), listed.link, self.asked), (listed, "ticker_only", []))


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
        self.assertEqual([(line.rules, iso(line.ends), line.decided_by) for line in touch.lines],
                         [(TOUCH.format(level), "2027-01-01T00:00:00Z", "BTC-USDC perp mark") for level in (50000, 40000)])
        self.assertEqual((touch.pays_on, settle.pays_on, iso(settle.lines[0].ends), settle.lines[0].above,
                          settle.lines[0].bid), ("touch", "settle", "2026-12-25T08:00:00Z", 44000, None))
        self.assertEqual((iso(daily.lines[0].ends), daily.lines[0].above), ("2026-12-23T06:15:00Z", 45100))

    def test_one_that_has_ended_isnt_asked_about(self):
        self.assertNotIn("#170", BOOKS, "its orders are gone, so asking would fail")
        self.assertEqual(len(self.source.questions("crypto:BTC", [self.bitcoin])), 3)
        self.source.now = lambda: from_iso("2026-12-22T11:59:00Z")
        with self.assertRaises(KeyError):
            self.source.questions("crypto:BTC", [self.bitcoin])

    def test_without_a_price_it_doesnt_guess_which_side_a_touch_is_on(self):
        self.mark = None
        with self.assertRaises(TerminalError) as caught:
            self.source.questions("crypto:BTC", [self.bitcoin])
        self.assertEqual(caught.exception.code, "no_price")

    def test_doesnt_ask_about_things_it_doesnt_list(self):
        self.assertEqual((self.source.questions("stock:F", []), self.asked), (None, {}))


class WhatItSends(unittest.TestCase):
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

    def test_a_market_missing_from_its_numbers_has_none(self):
        source = self.source(metaAndAssetCtxs=[{"universe": [{"name": "OTHER"}]}, [{"markPx": "1"}]],
                             l2Book={"time": 5000, "levels": [[], []]})
        self.assertEqual(source.quote(self.bitcoin), Quote(market="hyperliquid:BTC", time=5, funding_hours=1))

    def test_a_question_about_a_share_someone_else_lists(self):
        """The share's own name has a colon in it, and colons also split names from values in the terms."""
        ends, day = from_iso("2026-12-25T08:00:00Z"), "time:20261225-0800"
        touch, settle = f"perp:xyz:TSLA|target:300|{day}|Reviewed", f"perp:xyz:TSLA|threshold:310|{day}"
        books = {"#70": (5000, "0.3", "0.4"), "#80": (4000, "0.5", "0.6"), "#90": (3000, "0.7", "0.8")}

        def fetch(url, body):
            self.asked.append(body)
            if body["type"] == "l2Book":
                time, bid, ask = books[body["coin"]]
                return {"time": time, "levels": [[{"px": bid, "sz": "11"}], [{"px": ask, "sz": "12"}]]}
            return {"metaAndAssetCtxs": [{"universe": [{"name": "xyz:TSLA"}]}, [{"markPx": "305"}]],
                    "outcomeMeta": {"outcomes": [
                        {"outcome": 7, "name": "template:priceTouch", "description": touch},
                        {"outcome": 8, "name": "template:priceTouch", "description": touch.replace("300", "320")},
                        {"outcome": 9, "name": "template:binaryPrice", "description": settle}]}}[body["type"]]
        source = hyperliquid.Source({}, fetch)
        source.now = lambda: ends - 1
        same = {"ends": ends, "decided_by": "xyz:TSLA perp mark", "bid_size": 11, "ask_size": 12}
        self.assertEqual(source.questions("stock:TSLA", [self.tesla]), [
            Question(source="hyperliquid", title="xyz:TSLA touches", pays_on="touch", lines=[
                Line(market="hyperliquid:#70", below=300, bid=0.3, ask=0.4, time=5, rules=touch, **same),
                Line(market="hyperliquid:#80", above=320, bid=0.5, ask=0.6, time=4, rules=touch.replace("300", "320"),
                     **same)]),
            Question(source="hyperliquid", title="xyz:TSLA ends above", pays_on="settle", lines=[
                Line(market="hyperliquid:#90", above=310, bid=0.7, ask=0.8, time=3, rules=settle, **same)])])
        self.assertEqual([body for body in self.asked if body["type"] == "metaAndAssetCtxs"],
                         [{"type": "metaAndAssetCtxs", "dex": "xyz"}])

    def test_a_line_on_where_it_ends_doesnt_need_the_price_now(self):
        source = self.source(l2Book={"time": 4000, "levels": [[], []]}, outcomeMeta={"outcomes": [
            {"outcome": 9, "name": "template:binaryPrice", "description": "perp:BTC|threshold:310|time:20261225-0800"}]})
        self.assertEqual([question.pays_on for question in source.questions("crypto:BTC", [self.bitcoin])], ["settle"])

    def test_past_prices(self):
        rows = [{"t": 1000 * time, "o": "1", "h": "4", "l": "0.5", "c": "3", "v": "10"} for time in (2700, 3600, 7200)]
        past = self.source(candleSnapshot=rows).history(self.bitcoin, "1h", 2)
        self.assertEqual(past, [Candle(time=time, open=1, high=4, low=0.5, close=3, volume=10) for time in (3600, 7200)])
        self.assertEqual(self.asked[0]["req"],
                         {"coin": "BTC", "interval": "1h", "startTime": 2_800_000, "endTime": 10_000_000})

    def test_each_length_of_candle_goes_back_far_enough(self):
        source = self.source(candleSnapshot=[])
        for interval, seconds in (("1m", 60), ("5m", 300), ("15m", 900), ("1h", 3600), ("4h", 14400), ("1d", 86400)):
            source.history(self.bitcoin, interval, 3)
            asked = self.asked.pop()["req"]
            self.assertEqual((asked["interval"], asked["endTime"] - asked["startTime"]), (interval, 3000 * seconds))

    def test_past_funding(self):
        rows = [{"time": 5_000_000, "fundingRate": "0.0001"}, {"time": 8_600_000, "fundingRate": "-0.0002"}]
        self.assertEqual(self.source(fundingHistory=rows).funding(self.bitcoin, 2),
                         [Rate(time=5000, rate=0.0001), Rate(time=8600, rate=-0.0002)])
        self.assertEqual(self.asked, [
            {"type": "fundingHistory", "coin": "BTC", "startTime": 2_800_000, "endTime": 10_000_000}])

    def test_past_funding_has_no_holes_though_it_only_gives_the_oldest_500_at_a_time(self):
        now = 3600 * 5000

        def fetch(url, body):
            hours = range(-(-body["startTime"] // 3_600_000), body["endTime"] // 3_600_000 + 1)
            return [{"time": hour * 3_600_000, "fundingRate": "0.0001"} for hour in hours][:500]
        source = hyperliquid.Source({}, fetch)
        source.now = lambda: now
        self.assertEqual([rate.time for rate in source.funding(self.bitcoin, 900)],
                         [3600 * hour for hour in range(4101, 5001)])
