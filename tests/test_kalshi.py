"""Samples are invented, but shaped like the real thing."""

import unittest

from agent_terminal.model import Line, Question, from_iso, iso
from agent_terminal.sources import kalshi

ISSUED = "If the price after issuance is ever above that, then the market resolves to Yes."


def bet(ticker="T", rules=ISSUED, **more):
    return {"ticker": ticker, "status": "active", "rules_primary": rules, "rules_secondary": "A quick spike may not count.",
            "yes_sub_title": "Above $50,000.00", "floor_strike": 50000, "open_time": "2026-12-04T18:40:00Z",
            "close_time": "2027-01-01T04:59:59Z", "yes_bid_dollars": "0.2300", "yes_ask_dollars": "0.2400",
            "yes_bid_size_fp": "20.5", "yes_ask_size_fp": "3213.25", **more}


TOUCH, SETTLE, DECISION = "touch", "settle", "decision"
LIKE_BITCOIN = ("BNB", "DOGE", "ETH", "HYPE", "NEAR", "SOL", "TON", "XRP", "ZEC")
LIKE_GOLD = ("BRENT", "COPPER", "NATGAS", "PALLADIUM", "PLATINUM", "SILVER")
LIKE_TEN_YEARS = ("2", "5", "7", "30")
ASKS = {
    "crypto:BTC": {TOUCH: "KXBTCMAXMON KXBTCMINMON KXBTCMAXY KXBTCMINY", SETTLE: "KXBTCD KXBTCY"},
    "commodity:GOLD": {TOUCH: "KXGOLDHIGHM KXGOLDLOWM", SETTLE: "KXGOLDD KXGOLDW KXGOLDMON"},
    "commodity:WTI": {TOUCH: "KXWTIHIGHM KXWTILOWM KXWTIMAX KXWTIMIN", SETTLE: "KXWTI KXWTIW"},
    "yield:US10Y": {TOUCH: "KX10YRDIRHM KX10YRDIRLM", SETTLE: "KXUST10AD KXNOTE10Y"},
    "index:SP500": {TOUCH: "KXINXMAXMON KXINXMINMON KXINXMAXY KXINXMINY", SETTLE: "KXINXU KXINXY"},
    "index:DXY": {TOUCH: "KXDXYHIT"},
    "fx:EURUSD": {SETTLE: "KXEURUSD KXEURUSDAW"},
    "fx:USDJPY": {SETTLE: "KXUSDJPY"},
    "rate:FED": {DECISION: "KXFEDDECISION"},
    "rate:BOJ": {DECISION: "KXCBDECISIONJAPAN"},
    "rate:ECB": {DECISION: "KXCBDECISIONEU"},
    "rate:BOE": {DECISION: "KXCBDECISIONENGLAND"},
}


class Series(unittest.TestCase):
    """A series it doesn't have comes back empty, so a wrong name here would just look like nobody is betting."""

    def asks(self, asset):
        def fetch(url):
            return {"events": [{"title": url.removeprefix(kalshi.API), "markets": [bet()]}]}
        found = {}
        for question in kalshi.Source({}, fetch).questions(asset, []):
            found.setdefault(str(question.pays_on), []).append(question.title)
        return {pays_on: " ".join(titles) for pays_on, titles in found.items()}

    def test_each_asset_is_asked_about_by_its_own_series(self):
        for asset, series in ASKS.items():
            self.assertEqual(self.asks(asset), series)
        for asset, name, others in (("crypto:BTC", "BTC", LIKE_BITCOIN), ("commodity:GOLD", "GOLD", LIKE_GOLD),
                                    ("yield:US10Y", "10", LIKE_TEN_YEARS)):
            for other in others:
                self.assertEqual(self.asks(asset.replace(name, other)),
                                 {pays_on: series.replace(name, other) for pays_on, series in ASKS[asset].items()})


class Kalshi(unittest.TestCase):
    def ask(self, asset, series, *markets):
        self.asked = []

        def fetch(url):
            self.asked.append(url.removeprefix(kalshi.API))
            event = {"title": "How high will it get?", "settlement_sources": [{"name": "CF Benchmarks"}], "markets": markets}
            return {"events": [event] if self.asked[-1] == series else []}
        return kalshi.Source({}, fetch).questions(asset, [])

    def line(self, series="KXBTCMAXMON", **more):
        return self.ask("crypto:BTC", series, bet(**more))[0].lines[0]

    def test_the_series_says_whether_a_touch_counts(self):
        for series, pays_on in (("KXBTCMAXMON", "touch"), ("KXBTCMINY", "touch"), ("KXBTCD", "settle"),
                                ("KXBTCY", "settle")):
            self.assertEqual(self.ask("crypto:BTC", series, bet())[0].pays_on, pays_on, series)

    def test_the_whole_answer(self):
        def fetch(url):
            asked.append(url)
            return {"events": [
                {"title": "How high will it get?", "settlement_sources": [{"name": "CF Benchmarks"}, {"name": "Kalshi"}],
                 "markets": [bet("A"), bet("B", floor_strike=60000, close_time="2027-01-02T04:59:59Z",
                                           yes_bid_dollars="0.0500", yes_ask_dollars="0.0700", yes_bid_size_fp="7.00",
                                           yes_ask_size_fp="8.00")]},
                {"title": "Not open yet"}]}
        asked = []
        found = kalshi.Source({}, fetch).questions("index:DXY", [])
        self.assertEqual(asked, ["https://api.elections.kalshi.com/trade-api/v2/events?status=open&with_nested_markets=true"
                                 "&limit=200&series_ticker=KXDXYHIT"])
        same = {"decided_by": "CF Benchmarks and Kalshi", "rules": ISSUED + "\n\nA quick spike may not count.",
                "counting_since": from_iso("2026-12-04T18:40:00Z")}
        self.assertEqual(found, [Question(
            source="kalshi", title="How high will it get?", pays_on="touch", lines=[
                Line(market="kalshi:A", above=50000, bid=0.23, ask=0.24, bid_size=20.5, ask_size=3213.25,
                     ends=from_iso("2027-01-01T04:59:59Z"), **same),
                Line(market="kalshi:B", above=60000, bid=0.05, ask=0.07, bid_size=7, ask_size=8,
                     ends=from_iso("2027-01-02T04:59:59Z"), **same)])])

    def test_levels(self):
        for strikes, expected in (({}, (50000, None)), ({"floor_strike": None, "cap_strike": 40000}, (None, 40000)),
                                  ({"cap_strike": 54999.99}, (50000, 54999.99))):
            line = self.line(**strikes)
            self.assertEqual((line.above, line.below), expected)

    def test_nobody_there_isnt_a_price(self):
        line = self.line(yes_bid_dollars="0.0000", yes_ask_dollars="1.0000", yes_bid_size_fp="0.00", yes_ask_size_fp="0.00")
        self.assertEqual((line.bid, line.ask, line.bid_size, line.ask_size), (None, None, None, None))
        self.assertIsNone(self.line(yes_ask_dollars="0.0000").ask)

    def test_a_touch_counts_from_when_it_opened_only_if_the_rules_say_so(self):
        for rules in (ISSUED, "Yes if it's above that starting Dec 4, 2026.",
                      "Yes if it's above that after 1:40 PM ET on Dec 4."):
            self.assertEqual(iso(self.line(rules=rules).counting_since), "2026-12-04T18:40:00Z", rules)
        self.assertIsNone(self.line(rules="Yes if it's above that on any day between Dec 1 and Dec 31.").counting_since)
        self.assertIsNone(self.line("KXBTCD").counting_since)

    def test_what_has_already_paid_is_left_out(self):
        self.assertEqual(self.ask("crypto:BTC", "KXBTCMAXMON", bet(status="finalized")), [])

    def test_central_banks(self):
        asked = self.ask("rate:BOJ", "KXCBDECISIONJAPAN", bet(yes_sub_title="Hike 1-25bps", floor_strike=None))[0]
        self.assertEqual((asked.pays_on, asked.lines[0].outcome, asked.lines[0].above), ("decision", "Hike 1-25bps", None))

    def test_its_words_arrive_untouched(self):
        outcomes = ["Hike 25bps", "Hike >25bps"]
        rules = "If there's a Hike of >25bps, then <Yes>.\n[1] https://example.com/?a=b&c=~d"
        asked = self.ask("rate:FED", "KXFEDDECISION", *(bet(yes_sub_title=name, rules=rules) for name in outcomes))[0]
        self.assertEqual([line.outcome for line in asked.lines], outcomes)
        self.assertEqual(asked.lines[0].rules, rules + "\n\nA quick spike may not count.")

    def test_only_asks_about_what_it_lists(self):
        self.assertEqual((self.ask("stock:F", ""), self.asked), (None, []))
