"""Samples are invented, but worded like the real thing."""

import unittest

from agent_terminal.model import Line, Question, from_iso, iso
from agent_terminal.sources import polymarket

BINANCE, PYTH = "https://www.binance.com/en/trade/", "https://pythdata.app/explore/"
FIRST_DAY = "Yes if any candle during the month specified in the title is that high."
AGAIN = "Yes if any candle from the creation of this market through the last day is that high."


def bet(name, question="Will it reach that?", rules=FIRST_DAY, created="2026-12-01T05:07:00.5Z", **more):
    return {"slug": name, "groupItemTitle": name, "question": question, "description": rules, "createdAt": created,
            "updatedAt": "2026-12-22T13:00:00Z", "closed": False, "acceptingOrders": True, "bestBid": 0.24, "bestAsk": 0.26,
            "volume24hr": 100.5, **more}


def event(title, *markets, page=BINANCE + "BTC_USDT", ends="2027-01-01T05:00:00Z"):
    return {"title": title, "endDate": ends, "resolutionSource": page, "markets": list(markets)}


class Polymarket(unittest.TestCase):
    def ask(self, asset, tag, *events):
        pages = {polymarket.API + tag: {"events": events}}
        return polymarket.Source({}, lambda url: pages.get(url, {"events": []})).questions(asset, [])

    def levels(self, tag, *markets, title="What price will Bitcoin hit in December?"):
        found = self.ask("crypto:BTC", tag, event(title, *markets))
        return [(line.above, line.below) for asked in found for line in asked.lines]

    def test_the_whole_answer(self):
        """Other assets come in the same lists, and only the one asked about is passed on."""
        lower = bet("↓ 40,000", "Will it dip to that?", bestBid=0.05, bestAsk=0.07, volume24hr=7.5,
                    updatedAt="2026-12-22T12:00:00Z")
        at_the_end = bet("45,000", rules=AGAIN, bestBid=0.5, bestAsk=0.6, volume24hr=None)
        pages = {"hit-price": [event("What price will Ethereum hit in December?", bet("↑ 9,000"), page=BINANCE + "ETH_USDT"),
                               event("What price will Bitcoin hit in December?", bet("↑ 50,000"), lower)],
                 "multi-strikes": [event("Bitcoin above what on December 31?", at_the_end)]}
        listed = "https://gamma-api.polymarket.com/events/keyset?closed=false&limit=200&tag_slug="
        found = polymarket.Source({}, lambda url: {"events": pages[url.removeprefix(listed)]}).questions("crypto:BTC", [])
        same = {"ends": from_iso("2027-01-01T05:00:00Z"), "decided_by": "binance.com/en/trade/BTC_USDT"}
        noon, one = from_iso("2026-12-22T12:00:00Z"), from_iso("2026-12-22T13:00:00Z")
        self.assertEqual(found, [
            Question(source="polymarket", title="What price will Bitcoin hit in December?", pays_on="touch", lines=[
                Line(market="polymarket:↑ 50,000", above=50000, bid=0.24, ask=0.26, volume_24h_usd=100.5, time=one,
                     rules=FIRST_DAY, **same),
                Line(market="polymarket:↓ 40,000", below=40000, bid=0.05, ask=0.07, volume_24h_usd=7.5, time=noon,
                     rules=FIRST_DAY, **same)]),
            Question(source="polymarket", title="Bitcoin above what on December 31?", pays_on="settle", lines=[
                Line(market="polymarket:45,000", above=45000, bid=0.5, ask=0.6, time=one, rules=AGAIN, **same)])])

    def test_how_high_or_how_low_a_yield_goes(self):
        """These are filed with what the Fed might do, and only the title says which way."""
        for way, level in (("high", (4.5, None)), ("low", (None, 4.5))):
            title = f"How {way} will 10-year Treasury yield go in December?"
            asked = self.ask("yield:US10Y", "fed-rates", event(title, bet("4.5%", "Will it be 4.5%?"), page=""))
            self.assertEqual([(line.above, line.below) for line in asked[0].lines], [level])
            self.assertEqual((asked[0].pays_on, asked[0].lines[0].decided_by), ("touch", ""))

    def test_which_way_a_touch_goes(self):
        self.assertEqual(self.levels("hit-price", bet("↑ 50,000"), bet("↓ $0.015", "Will it dip to that?"), bet("$1")),
                         [(50000, None), (None, 0.015), (1, None)])

    def test_a_touch_that_doesnt_say_which_way_is_left_out(self):
        self.assertEqual(self.levels("hit-price", bet("$1000", "Will Monero hit $1000?"), bet("", "Will it reach $5?"),
                                     bet("a", "Will it reach $5?", groupItemTitle=None)), [])

    def test_where_a_price_ends(self):
        self.assertEqual(self.levels("multi-strikes", bet("36,000"), bet("<$315"), bet("$315-$320"), bet(">$360")),
                         [(36000, None), (None, 315), (315, 320), (360, None)])
        self.assertEqual(self.levels("multi-strikes", bet("Other"), bet("1, 2 or 3")), [])

    def test_a_level_that_was_hit_and_opened_again_only_counts_from_then(self):
        first, again = self.ask("crypto:BTC", "hit-price", event(
            "What price will Bitcoin hit in December?", bet("↑ 60,000"),
            bet("↑ 50,000", rules=AGAIN, created="2026-12-10T17:17:01Z")))
        self.assertEqual([(line.above, iso(line.counting_since)) for line in first.lines + again.lines],
                         [(60000, None), (50000, "2026-12-10T17:17:01Z")])
        self.assertEqual((first.lines[0].rules, again.lines[0].rules), (FIRST_DAY, AGAIN))

    def test_a_market_made_early_starts_with_its_own_month_or_week(self):
        rules = "After Market Creation and during the period, yes if it is ever that high."
        for title, start in (("What will Gold hit in December 2026?", "2026-12-01T05:00:00Z"),
                             ("What will Gold hit Week of December 21 2026?", "2026-12-21T05:00:00Z"),
                             ("What will Gold hit in 2026?", "2026-11-25T00:00:00Z"),
                             ("What will Gold hit in Q4 2026?", "2026-11-25T00:00:00Z")):
            made = bet("↑ $4,000", rules=rules, created="2026-11-25T00:00:00Z")
            asked = self.ask("commodity:GOLD", "hit-price", event(title, made, page=PYTH + "Metal.XAU%2FUSD"))
            self.assertEqual(iso(asked[0].lines[0].counting_since), start, title)

    def test_what_each_one_is_about(self):
        for page, title, asset in ((BINANCE + "BTC_USDT", "", "crypto:BTC"),
                                   ("https://www.binance.com/en/futures/xmrusdt", "", "crypto:XMR"),
                                   ("https://www.bybit.com/en/trade/spot/SUI/USDT", "", "crypto:SUI"),
                                   (PYTH + "Equity.US.NVDA%2FUSD", "", "stock:NVDA"),
                                   (PYTH + "Metal.XAG%2FUSD", "", "commodity:SILVER"),
                                   ("https://app.pyth.com/explore/FX.USDXY", "", "index:DXY"),
                                   ("https://app.pyth.com/explore?search=Commodities.HN", "Gas (NG)", "commodity:NATGAS"),
                                   ("https://app.pyth.com/explore?search=Commodities.HN", "Gas", None),
                                   ("https://www.coingecko.com/en/coins/monero", "Monero (XMR)", None),
                                   ("", "How high will 10-year Treasury yield go?", "yield:US10Y"),
                                   ("", "Fed Decision in January?", "rate:FED"),
                                   (BINANCE + "ETH_BTC", "", None), ("https://www.coingecko.com/en/nft/milady", "", None)):
            self.assertEqual(polymarket._asset(event(title, bet("1"), page=page)), asset, page or title)

    def test_the_rules_say_who_decides_when_nothing_else_does(self):
        page = BINANCE + "WLFI_USDT"
        for said in ({"rules": f"See {page} for it."}, {"resolutionSource": page}):
            asked = self.ask("crypto:WLFI", "hit-price", event("", bet("↑ 1", **said), page=""))
            self.assertEqual(asked[0].lines[0].decided_by, "binance.com/en/trade/WLFI_USDT")

    def test_closed_markets_are_left_out(self):
        self.assertEqual(self.levels("hit-price", bet("↑ 1", closed=True), bet("↑ 2", acceptingOrders=False)), [])

    def test_reads_every_page(self):
        pages = {"hit-price": {"events": [event("", bet("↑ 1"))], "next_cursor": "two"},
                 "hit-price&after_cursor=two": {"events": [event("", bet("↑ 2"))]}, "multi-strikes": {"events": []}}
        asked = polymarket.Source({}, lambda url: pages[url.removeprefix(polymarket.API)]).questions("crypto:BTC", [])
        self.assertEqual([question.lines[0].above for question in asked], [1, 2])

    def test_a_date_without_a_time_runs_to_the_end_of_that_day_in_new_york(self):
        for ends, expected in (("2026-12-31T00:00:00Z", "2027-01-01T05:00:00Z"),
                               ("2026-12-25T17:00:00Z", "2026-12-25T17:00:00Z")):
            asked = self.ask("crypto:BTC", "hit-price", event("", bet("↑ 1"), ends=ends))
            self.assertEqual(asked[0].lines[0].ends, from_iso(expected))

    def test_a_day_when_the_clocks_change_ends_at_midnight_in_new_york_too(self):
        """One is 23 hours long and the other is 25."""
        for ends, expected in (("2026-03-08T00:00:00Z", "2026-03-09T04:00:00Z"),
                               ("2026-11-01T00:00:00Z", "2026-11-02T05:00:00Z")):
            self.assertEqual(iso(polymarket._end(ends)), expected)

    def test_what_the_fed_might_do(self):
        meeting = event("Fed Decision in January?", bet("50+ bps decrease"), bet("No change"),
                        bet("a", groupItemTitle=None))
        asked = self.ask("rate:FED", "fed-rates", meeting)
        self.assertEqual((asked[0].pays_on, [line.outcome for line in asked[0].lines]),
                         ("decision", ["50+ bps decrease", "No change"]))

    def test_its_words_arrive_untouched(self):
        rules = "Yes if it's <2.5% & >1%.\nSee https://example.com/?a=b#c"
        asked = self.ask("rate:FED", "fed-rates", event("Fed Decision in January? (>25)", bet(">25 bps", rules=rules)))[0]
        self.assertEqual((asked.title, asked.lines[0].outcome, asked.lines[0].rules),
                         ("Fed Decision in January? (>25)", ">25 bps", rules))

    def test_nobody_buying_or_selling_isnt_a_price_of_zero(self):
        for bid, ask, expected in ((0, 0.01, (None, 0.01)), (0.99, 0, (0.99, None)), (None, None, (None, None))):
            asked = self.ask("crypto:BTC", "hit-price", event("", bet("↑ 1", bestBid=bid, bestAsk=ask)))
            self.assertEqual((asked[0].lines[0].bid, asked[0].lines[0].ask), expected)
