"""Samples are invented, but worded like the real thing."""

import unittest

from agent_terminal.model import from_iso, iso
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

    def test_which_way_a_touch_goes(self):
        self.assertEqual(self.levels("hit-price", bet("↑ 50,000"), bet("↓ $0.015", "Will it dip to that?"), bet("$1")),
                         [(50000, None), (None, 0.015), (1, None)])

    def test_a_touch_that_doesnt_say_which_way_is_left_out(self):
        self.assertEqual(self.levels("hit-price", bet("$1000", "Will Monero hit $1000?"), bet("", "Will it reach $5?")), [])

    def test_where_a_price_ends(self):
        self.assertEqual(self.levels("multi-strikes", bet("36,000"), bet("<$315"), bet("$315-$320"), bet(">$360")),
                         [(36000, None), (None, 315), (315, 320), (360, None)])

    def test_a_level_that_was_hit_and_opened_again_only_counts_from_then(self):
        first, again = self.ask("crypto:BTC", "hit-price", event(
            "What price will Bitcoin hit in December?", bet("↑ 60,000"),
            bet("↑ 50,000", rules=AGAIN, created="2026-12-10T17:17:01Z")))[::-1]
        self.assertEqual([(line.above, iso(line.counting_since)) for line in first.lines + again.lines],
                         [(60000, None), (50000, "2026-12-10T17:17:01Z")])
        self.assertEqual((first.rules, again.rules), (FIRST_DAY, AGAIN))

    def test_a_market_made_early_starts_with_its_own_month_or_week(self):
        rules = "Yes if, at any point after market creation and during the period, it is that high."
        for title, start in (("What will Gold hit in December 2026?", "2026-12-01T05:00:00Z"),
                             ("What will Gold hit Week of December 21 2026?", "2026-12-21T05:00:00Z"),
                             ("What will Gold hit in 2026?", "2026-11-25T00:00:00Z")):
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
                                   ("", "How high will 10-year Treasury yield go?", "yield:US10Y"),
                                   ("", "Fed Decision in January?", "rate:FED"),
                                   (BINANCE + "ETH_BTC", "", None), ("https://www.coingecko.com/en/nft/milady", "", None)):
            self.assertEqual(polymarket._asset(event(title, bet("1"), page=page)), asset, page or title)

    def test_the_rules_say_who_decides_when_nothing_else_does(self):
        asked = self.ask("crypto:WLFI", "hit-price", event("", bet("↑ 1", rules=f"See {BINANCE}WLFI_USDT for it."), page=""))
        self.assertEqual(asked[0].decided_by, "binance.com/en/trade/WLFI_USDT")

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
            self.assertEqual(asked[0].ends, from_iso(expected))

    def test_what_the_fed_might_do(self):
        meeting = event("Fed Decision in January?", bet("50+ bps decrease"), bet("No change"))
        asked = self.ask("rate:FED", "fed-rates", meeting)
        self.assertEqual((asked[0].pays_on, [line.outcome for line in asked[0].lines]),
                         ("decision", ["50+ bps decrease", "No change"]))

    def test_its_words_arrive_untouched(self):
        rules = "Yes if it's <2.5% & >1%.\nSee https://example.com/?a=b#c"
        asked = self.ask("rate:FED", "fed-rates", event("Fed Decision in January? (>25)", bet(">25 bps", rules=rules)))[0]
        self.assertEqual((asked.title, asked.lines[0].outcome, asked.rules),
                         ("Fed Decision in January? (>25)", ">25 bps", rules))

    def test_nobody_buying_isnt_a_price_of_zero(self):
        asked = self.ask("crypto:BTC", "hit-price", event("", bet("↑ 1", bestBid=0, bestAsk=0.01)))
        self.assertEqual((asked[0].lines[0].bid, asked[0].lines[0].ask), (None, 0.01))
