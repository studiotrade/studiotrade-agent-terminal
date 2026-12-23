import unittest

from agent_terminal.errors import TerminalError
from agent_terminal.model import Quote, from_iso

from .fakes import CLOSED_AT, MIDDAY, NIGHT, TESLA, market, terminal


class Price(unittest.TestCase):
    def test_the_tesla_question(self):
        """A live perp on a Sunday, against a share that last traded on Friday evening, has to come with a warning."""
        t = terminal(from_iso("2026-12-20T16:00:00Z"), shares=(400.0, from_iso("2026-12-19T00:59:00Z")), **TESLA)
        t.sources["bybit"].prices = {"bybit:TSLAUSDT": 396.0}
        t.sources["other"].prices = {"other:TSLA": 398.0}
        answer = t.price("TSLA")
        self.assertEqual((answer["real"]["price"], answer["real"]["session"]), (400.0, "closed"))
        self.assertEqual([row["vs_real_pct"] for row in answer["markets"]], [-1.0, -0.5])
        self.assertIn("The US market is closed. The real share price is 2 days old", " ".join(answer["warnings"]))
        self.assertIn("2026-12-21T14:30:00Z", " ".join(answer["warnings"]))

    def test_open_interest_is_shown_where_there_is_any(self):
        t = terminal(**TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        t.sources["bybit"].open_interest = {"bybit:TSLAUSDT": 1234.6}
        self.assertEqual([row.get("open_interest_usd") for row in t.price("TSLA")["markets"]], [1235, None])

    def test_a_wide_market_comes_with_a_warning(self):
        t = terminal(**TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        t.sources["other"].half_gap = 0.02
        wide = [warning for warning in t.price("TSLA")["warnings"] if "between buyers and sellers" in warning]
        self.assertEqual(wide, ["other:TSLA has a 4.1% gap between buyers and sellers, so its price is a guess."])

    def test_no_closed_warning_when_the_market_is_open(self):
        t = terminal(MIDDAY, shares=(400.0, MIDDAY - 3), **TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        self.assertEqual(t.price("TSLA")["warnings"],
                         ["USDT is counted as one dollar, because no source has a price for it right now."])

    def test_says_when_the_real_share_is_missing(self):
        t = terminal(shares=(400.0, CLOSED_AT, False), **TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        answer = t.price("TSLA")
        self.assertNotIn("real", answer)
        self.assertEqual(answer["missing"], [{"what": "the real share price", "why": "Needs a key"}])
        self.assertIn("There's no real share price here to compare with", answer["warnings"][0])

    def test_after_hours_isnt_called_closed(self):
        evening = from_iso("2026-12-22T23:00:00Z")
        for key, says in ((True, "The real share price is 15 minutes old"), (False, "no real share price here")):
            t = terminal(evening, shares=(400.0, evening - 900, key), **TESLA)
            t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
            answer = t.price("TSLA")
            self.assertIn("after-hours trading is on", answer["warnings"][0])
            self.assertIn(says, answer["warnings"][0])
            self.assertEqual(answer.get("real", {}).get("session"), "after_hours" if key else None)

    def test_a_share_that_trades_overnight_isnt_called_closed(self):
        """What Tesla did at 3:46 am on 23 December 2026: its last trade was fifteen minutes old, as it always is."""
        night = from_iso("2026-12-23T08:46:26Z")
        t = terminal(night, shares=(390.51, night - 900, True), **TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 390.5}, {"other:TSLA": 390.3}
        answer = t.price("TSLA")
        self.assertEqual(answer["real"]["session"], "overnight")
        self.assertEqual(answer["warnings"][0], (
            "Regular US trading is closed, but overnight trading is on, so some real shares are moving. The real share "
            "price is 15 minutes old, so gaps against it may be out of date. "
            "Regular trading opens at 2026-12-23T14:30:00Z."))

    def test_says_when_theres_nothing_real_to_compare_with(self):
        listed = {"bybit:XAUUSDT": "commodity:GOLD", "bybit:US500USDT": "index:SP500", "bybit:BTCUSDT": "crypto:BTC",
                  "bybit:EURUSDT": "fx:EURUSD"}
        t = terminal(bybit=[*(market(id, asset) for id, asset in listed.items()),
                            market("bybit:DVOL", "index:DVOL", "index")])
        t.sources["bybit"].prices = dict.fromkeys([*listed, "bybit:DVOL"], 100.0)
        for asset, missing in (("commodity:GOLD", 1), ("index:SP500", 1), ("fx:EURUSD", 1), ("crypto:BTC", 0),
                               ("index:DVOL", 0)):
            found = [entry["what"] for entry in t.price(asset)["missing"]]
            self.assertEqual(found, [f"the real price behind {asset}"] * missing)
        self.assertIn("which futures month", t.price("gold")["missing"][0]["why"])

    def test_doesnt_suggest_a_us_key_for_a_korean_share(self):
        t = terminal(shares=(400.0, CLOSED_AT, False), bybit=[market("bybit:HYNIXUSDT", "stock:000660", region="KR")])
        t.sources["bybit"].prices = {"bybit:HYNIXUSDT": 800.0}
        answer = t.price("000660")
        self.assertEqual(answer["missing"][0]["why"], "No connected source covers KR shares.")
        self.assertEqual(answer["warnings"], [], "New York's hours don't matter to it")

    def test_one_venue_down_doesnt_hide_the_others(self):
        t = terminal(**TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        t.price("TSLA")
        t.sources["other"].down = True
        answer = t.price("TSLA")
        self.assertEqual([row["market"] for row in answer["markets"]], ["bybit:TSLAUSDT"])
        gone = answer["missing"][0]
        self.assertEqual((gone["what"], gone["last_seen"]["price"]), ("price on other:TSLA", 398.0))

    def test_a_venue_missing_from_the_start_is_reported_and_tried_again(self):
        t = terminal(**TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        t.sources["other"].down = True
        self.assertIn("markets on other", str(t.price("TSLA")["missing"]))
        t.sources["other"].down = False
        t.clock.now += 61
        self.assertEqual(len(t.price("TSLA")["markets"]), 2)

    def test_old_price_is_flagged(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        t.sources["bybit"].prices, t.sources["bybit"].ages = {"bybit:BTCUSDT": 5e4}, {"bybit:BTCUSDT": 600}
        self.assertEqual(t.price("BTC")["warnings"], ["bybit:BTCUSDT is old: 10 minutes"])

    def test_same_ticker_different_thing(self):
        """Two tokens can share a ticker. Prices that far apart need a warning, even with only two to compare."""
        t = terminal(bybit=[market("bybit:PRLUSDT", "crypto:PRL")], other=[market("other:PRL", "crypto:PRL")])
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:PRLUSDT": 0.05}, {"other:PRL": 1.4}
        answer = t.price("PRL")
        self.assertIn("may not track the same thing", answer["warnings"][0])
        self.assertEqual({row["link"] for row in answer["markets"]}, {"ticker_only"})
        t.sources["other"].prices = {"other:PRL": 0.0501}
        self.assertEqual({row["link"] for row in t.price("PRL")["markets"]}, {"ticker_and_price"})


def quoted(*quotes, now=NIGHT, asset="crypto:BTC", kinds=None, unit="USD", **more):
    """A terminal where one venue gives exactly these quotes. Any not named in `kinds` is a perp."""
    t = terminal(now, venue=[market(quote.market, asset, (kinds or {}).get(quote.market, "perp"), unit, **more)
                             for quote in quotes])
    answers = {quote.market: quote for quote in quotes}
    t.sources["venue"].quote = lambda asked: answers[asked.id]
    return t


def last(name, price, volume=None, time=NIGHT):
    return Quote(market=f"venue:{name}", time=time, last=price, volume_24h_usd=volume)


class WholeAnswer(unittest.TestCase):
    """Every number is different, so none can be mistaken for another."""

    def test_every_field_busiest_market_first(self):
        perp = Quote(market="venue:PERP", time=NIGHT - 1.26, bid=99.9, ask=100.1, last=100.2, mark=100.05,
                     funding_rate=0.0001, funding_hours=8, volume_24h_usd=5000.4, open_interest_usd=700.6, note="A note.")
        t = quoted(last("QUIET", 97.0), perp, last("BUSY", 101.0, 9e6), name="Bitcoin")
        answer = t.price("BTC")
        self.assertEqual((answer["asset"], answer["name"], answer["missing"], answer["warnings"]),
                         ("crypto:BTC", "Bitcoin", [], []))
        busy, whole, quiet = answer["markets"]
        self.assertEqual(whole, {
            "market": "venue:PERP", "kind": "perp", "price": 100.0, "bid": 99.9, "ask": 100.1, "last": 100.2, "mark": 100.05,
            "unit": "USD", "time": "2026-12-22T08:21:58Z", "time_from": "exchange", "age_seconds": 1.3,
            "link": "ticker_and_price", "funding_rate": 0.0001, "funding_hours": 8, "funding_yearly_pct": 10.95,
            "volume_24h_usd": 5000, "open_interest_usd": 701, "note": "A note.", "vs_median_pct": 0.0})
        self.assertEqual((busy["market"], busy["vs_median_pct"], busy["link"]), ("venue:BUSY", 1.0, "ticker_and_price"))
        self.assertEqual(quiet, {
            "market": "venue:QUIET", "kind": "perp", "price": 97.0, "last": 97.0, "unit": "USD",
            "time": "2026-12-22T08:22:00Z", "time_from": "exchange", "age_seconds": 0, "link": "ticker_only",
            "vs_median_pct": -3.0})

    def test_a_figure_of_zero_is_compared_like_any_other(self):
        """A percentage of nothing means nothing."""
        no_percentage = ["The middle price is zero, so how far apart these are can't be given as a percentage."]
        far = ["venue:A and venue:B are 100% apart. They may not track the same thing."]
        below = ["venue:A and venue:B are 200% apart. They may not track the same thing."]
        for prices, warnings in (([0.0], []), ([1.0, -1.0], below), ([0.0, 0.0], []), ([0.0, 5.0], far), ([5.0, 0.0], far),
                                 ([0.0, 0.0, 0.0], []), ([0.0, 0.0, 5.0], no_percentage)):
            quotes = [last(name, price) for name, price in zip("ABC", prices, strict=False)]
            kinds = {quote.market: "index" for quote in quotes}
            answer = quoted(*quotes, asset="index:X", kinds=kinds).price("index:X")
            self.assertEqual(([row["price"] for row in answer["markets"]], answer["warnings"]), (prices, warnings))
            self.assertEqual({row["link"] for row in answer["markets"]}, {"ticker_only"}, prices)

    def test_a_figure_at_zero_is_far_from_an_official_one_that_isnt(self):
        kinds = {"venue:OFFICIAL": "official", "venue:A": "index"}
        answer = quoted(last("OFFICIAL", 4.0), last("A", 0.0), asset="index:X", kinds=kinds).price("index:X")
        self.assertEqual(answer["markets"][0]["vs_real_pct"], -100)
        self.assertEqual(answer["warnings"],
                         ["venue:A is -100% from the official figure. It may not track the same thing."])

    def test_a_figure_is_compared_with_the_others_when_the_official_one_is_zero(self):
        kinds = {"venue:OFFICIAL": "official", **{f"venue:{name}": "index" for name in "ABC"}}
        answer = quoted(last("OFFICIAL", 0.0), last("A", 5.0), last("B", 5.0), last("C", 9.0), asset="index:X",
                        kinds=kinds).price("index:X")
        self.assertEqual(answer["warnings"], ["venue:C is +80% from the middle price. It may not track the same thing."])

    def test_rates_are_compared_in_points_even_at_zero_or_below(self):
        """From -0.5% to -0.6% is down a tenth of a point. As a percentage it would look like 20% up."""
        for asset in ("rate:FED", "borrow:USDT"):
            for official, rate, points in ((0.0, 0.25, 0.25), (-0.5, -0.6, -0.1), (4.0, 0.0, -4)):
                kinds = {"venue:OFFICIAL": "official", "venue:A": "loan"}
                quotes = last("OFFICIAL", official), last("A", rate)
                answer = quoted(*quotes, asset=asset, kinds=kinds, unit="percent").price(asset)
                self.assertEqual(answer["markets"][0]["vs_official_points"], points)
                self.assertEqual((answer["warnings"], "vs_real_pct" in answer["markets"][0]), ([], False))
        rates = {"A": -0.5, "B": 0.0, "C": 0.1}
        answer = quoted(*(last(*rate) for rate in rates.items()), asset="borrow:USDT", unit="percent",
                        kinds={f"venue:{name}": "loan" for name in rates}).price("borrow:USDT")
        self.assertEqual([row["vs_median_points"] for row in answer["markets"]], [-0.5, 0.0, 0.1])
        self.assertEqual(answer["warnings"], [])

    def test_a_bundle_says_how_many_it_holds(self):
        self.assertEqual(quoted(last("A", 4.0), units=1000.0).price("BTC")["markets"][0]["units"], 1000)

    def test_two_markets_arent_enough_for_a_middle(self):
        answer = quoted(last("A", 100.0), last("B", 101.0)).price("BTC")
        self.assertNotIn("name", answer)
        self.assertFalse([name for row in answer["markets"] for name in row if name.startswith("vs_")])

    def test_yields_without_an_official_figure_are_compared_in_points(self):
        answer = quoted(last("A", 5.0), last("B", 5.12), last("C", 4.7), asset="yield:US10Y").price("10Y")
        self.assertEqual({row["market"]: row["vs_median_points"] for row in answer["markets"]},
                         {"venue:A": 0, "venue:B": 0.12, "venue:C": -0.3})
        self.assertNotIn("The official yield", " ".join(answer["warnings"]))

    def test_a_price_with_no_time_says_so(self):
        answer = quoted(last("A", 100.0, time=None)).price("BTC")
        self.assertEqual((answer["markets"][0]["time"], answer["markets"][0]["age_seconds"]), (None, None))
        self.assertEqual(answer["warnings"], ["venue:A is old: no time given"])

    def test_a_venue_with_its_clock_ahead_isnt_from_the_future(self):
        self.assertEqual(quoted(last("A", 100.0, time=NIGHT + 3)).price("BTC")["markets"][0]["age_seconds"], 0)

    def test_one_side_alone_isnt_a_wide_market(self):
        answer = quoted(Quote(market="venue:A", time=NIGHT, bid=50.0, last=100.0)).price("BTC")
        self.assertEqual((answer["markets"][0]["price"], answer["warnings"]), (100.0, []))

    def test_when_a_price_counts_as_old_or_wide(self):
        for age, warned in ((60, False), (61, True)):
            self.assertEqual(bool(quoted(last("A", 1.0, time=NIGHT - age)).price("BTC")["warnings"]), warned, age)
        for ask, warned in ((100.9, False), (101.1, True)):
            wide = Quote(market="venue:A", time=NIGHT, bid=100.0, ask=ask)
            self.assertEqual(bool(quoted(wide).price("BTC")["warnings"]), warned, ask)


    def test_a_seller_with_no_buyer_isnt_a_wide_market(self):
        answer = quoted(Quote(market="venue:A", time=NIGHT, ask=150.0, last=100.0)).price("BTC")
        self.assertEqual((answer["markets"][0]["price"], answer["warnings"]), (100.0, []))

    def test_funding_that_doesnt_say_how_often_has_no_yearly_figure(self):
        row = quoted(Quote(market="venue:A", time=NIGHT, last=100.0, funding_rate=0.0001)).price("BTC")["markets"][0]
        self.assertEqual((row["funding_rate"], row["funding_hours"], "funding_yearly_pct" in row), (0.0001, None, False))

    def test_one_perp_on_a_yield_has_nothing_to_be_compared_with(self):
        answer = quoted(last("A", 5.0), asset="yield:US10Y").price("10Y")
        self.assertFalse([name for name in answer["markets"][0] if name.startswith("vs_")])

    def test_a_price_only_vouches_for_a_market_when_theres_another_to_compare(self):
        def links(*quotes, **more):
            return [row["link"] for row in quoted(*quotes, **more).price("BTC")["markets"]]
        self.assertEqual(links(last("A", 100.0)), ["ticker_only"])
        self.assertEqual(links(last("A", 100.0), last("B", 101.0)), ["ticker_and_price"] * 2)
        self.assertEqual(links(last("A", 100.0), last("B", 101.0), link="confirmed"), ["confirmed"] * 2)


class DatedFutures(unittest.TestCase):
    def setUp(self):
        self.t = quoted(last("BTC", 100.0), last("MAR", 103.0), last("JUN", 106.0),
                        kinds={"venue:MAR": "future", "venue:JUN": "future"})

    def shown(self, *asked):
        answer = self.t.price(*asked)
        return {row["market"] for row in answer["markets"]}, answer["missing"]

    def test_left_out_unless_asked_for_and_the_answer_says_so(self):
        self.assertEqual(self.shown("BTC"), ({"venue:BTC"}, [
            {"what": "2 dated futures", "why": "Left out. Ask with futures on to include them."}]))
        self.assertEqual(self.shown("BTC", True), ({"venue:BTC", "venue:MAR", "venue:JUN"}, []))
        self.assertEqual(self.shown("venue:MAR"), ({"venue:MAR"}, []))


    def test_one_future_beside_one_perp_is_left_out_too(self):
        t = quoted(last("BTC", 100.0), last("MAR", 103.0), kinds={"venue:MAR": "future"})
        self.assertEqual([row["market"] for row in t.price("BTC")["markets"]], ["venue:BTC"])


class OddOnesOut(unittest.TestCase):
    """Anything over 10% away from the rest may be something else with the same name."""

    def warnings(self, *prices, asset="crypto:BTC"):
        return [text for text in quoted(*(last(f"M{place}", price) for place, price in enumerate(prices)), asset=asset)
                .price(asset)["warnings"] if "same thing" in text]

    def test_against_the_middle_price(self):
        self.assertEqual(self.warnings(100.0, 100.0, 85.0, 109.0, 120.0), [
            "venue:M2 is -15% from the middle price. It may not track the same thing.",
            "venue:M4 is +20% from the middle price. It may not track the same thing."])

    def test_with_only_two_neither_is_the_odd_one(self):
        self.assertEqual(self.warnings(120.0, 100.0),
                         ["venue:M0 and venue:M1 are 20% apart. They may not track the same thing."])
        self.assertEqual(self.warnings(109.0, 100.0), [])

    def test_against_the_real_share_when_there_is_one(self):
        t = terminal(MIDDAY, shares=(400.0, MIDDAY), **TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 300.0}, {"other:TSLA": 401.0}
        self.assertIn("bybit:TSLAUSDT is -25% from the real share. It may not track the same thing.",
                      t.price("TSLA")["warnings"])


class RealShare(unittest.TestCase):
    def tesla(self, now=MIDDAY, **more):
        t = terminal(now, **{**TESLA, **more})
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        return t

    def test_an_old_price_in_an_open_market_comes_with_a_warning(self):
        for age, warned in ((900, False), (960, True)):
            warnings = self.tesla(shares=(400.0, MIDDAY - age)).price("TSLA")["warnings"]
            self.assertEqual("The real share price is 16 minutes old although the market is open." in warnings, warned, age)

    def test_when_the_real_source_fails_its_reported_once_and_with_its_reason(self):
        t = self.tesla(shares=(400.0, MIDDAY))
        t.sources["alpaca"].down = True
        self.assertEqual(t.price("TSLA")["missing"], [{"what": "price on alpaca:TSLA", "why": "Couldn't reach alpaca"}])

    def test_why_theres_no_real_price_depends_on_where_its_listed(self):
        for region, why in (("US", "No connected source has it."), ("", "No connected source covers these shares.")):
            t = self.tesla(bybit=[market("bybit:TSLAUSDT", "stock:TSLA", region=region)])
            self.assertEqual(t.price("TSLA")["missing"], [{"what": "the real share price", "why": why}])

    def test_one_market_knowing_where_its_listed_is_enough(self):
        t = self.tesla(shares=(400.0, MIDDAY), bybit=[market("bybit:TSLAUSDT", "stock:TSLA")],
                       other=[market("other:TSLA", "stock:TSLA", unit="USD", region="US")])
        real = t.price("TSLA")["real"]
        self.assertEqual((real["price"], real["session"]), (400.0, "regular"))

    def test_an_old_share_price_isnt_called_a_figure(self):
        t = self.tesla(NIGHT, shares=(400.0, NIGHT - 6 * 86400))
        self.assertNotIn("This figure", " ".join(t.price("TSLA")["warnings"]))


class PublishedFigures(unittest.TestCase):
    def test_a_figure_older_than_a_long_weekend_comes_with_a_warning(self):
        for days, warned in ((5, False), (6, True)):
            t = quoted(last("RATE", 4.25, time=NIGHT - days * 86400), asset="rate:FED", kinds={"venue:RATE": "official"},
                       unit="percent")
            self.assertEqual(t.price("fed")["warnings"],
                             ["This figure is 6 days old. Anything decided since then isn't in it."] * warned)

    def test_the_official_yield_says_how_old_it_is_beside_a_perp(self):
        t = quoted(last("PERP", 5.0), last("REAL", 4.9, time=NIGHT - 7200), asset="yield:US10Y",
                   kinds={"venue:REAL": "official"})
        self.assertIn("The official yield is 2 hours old", " ".join(t.price("10Y")["warnings"]))
        self.assertEqual(t.price("venue:REAL")["warnings"], [], "there's nothing to compare it with")

    def test_what_a_coin_is_worth_doesnt_matter_to_a_yield(self):
        t = quoted(last("PERP", 5.0), last("REAL", 4.9), asset="yield:US10Y", kinds={"venue:REAL": "official"}, unit="USDT")
        self.assertNotIn("USDT", " ".join(t.price("10Y")["warnings"]))

    def test_nothing_real_is_missing_when_it_isnt_or_nothing_is_traded(self):
        for kinds, missing in (({"venue:B": "official"}, 0), ({"venue:B": "index"}, 1),
                               ({"venue:A": "index", "venue:B": "index"}, 0)):
            t = quoted(last("A", 100.0), last("B", 100.0), asset="index:SP500", kinds=kinds)
            self.assertEqual(len(t.price("SPX")["missing"]), missing, kinds)


class Busiest(unittest.TestCase):
    """History needs one market, so naming an asset means the one with the most trading."""

    def setUp(self):
        self.volumes = {"venue:SMALL": 10.0, "venue:BIG": 500.0, "venue:NONE": None, "venue:MAR": 9e9}
        self.t = quoted(*(last(name.split(":")[1], 100.0) for name in self.volumes), kinds={"venue:MAR": "future"})
        self.t.sources["venue"].quote = lambda asked: last(asked.symbol, 100.0, self.volumes[asked.id])
        self.t.sources["venue"].prices = dict.fromkeys(self.volumes, 100.0)

    def used(self):
        return self.t.history("BTC", limit=1)["market"]

    def test_its_the_most_traded_but_never_a_dated_future(self):
        self.assertEqual(self.used(), "venue:BIG")

    def test_it_stays_the_same_for_an_hour(self):
        self.used()
        self.volumes["venue:SMALL"] = 900.0
        self.t.clock.now += 3599
        self.assertEqual(self.used(), "venue:BIG")
        self.t.clock.now += 2
        self.assertEqual(self.used(), "venue:SMALL")

    def test_when_nothing_has_a_price_it_says_so_and_why(self):
        self.t.sources["venue"].quote = lambda asked: Quote(market=asked.id, time=NIGHT)
        self.t.broken = [{"source": "mine", "problem": "It broke"}]
        with self.assertRaisesRegex(TerminalError, "No market for crypto:BTC has a price right now") as caught:
            self.used()
        self.assertEqual((caught.exception.code, caught.exception.details["problems"]), ("no_price", self.t.broken))
