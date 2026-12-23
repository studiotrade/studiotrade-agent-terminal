import unittest

from agent_terminal.errors import TerminalError
from agent_terminal.model import Candle, Quote

from .fakes import CLOSED_AT, NIGHT, market, terminal

DAY = 86400


class Ratio(unittest.TestCase):
    """Bitcoin and QQQ both trade on `both`, where futures trade the most, and less on `thin`. `coins` has no QQQ."""

    def setUp(self):
        self.t = terminal(
            coins=[market("coins:BTC", "crypto:BTC", "spot"), *(market(f"coins:X{n}", f"crypto:X{n}") for n in range(9))],
            both=[market("both:BTC-JUN", "crypto:BTC", "future"), market("both:QQQ-JUN", "stock:QQQ", "future"),
                  market("both:BTC", "crypto:BTC"), market("both:QQQ", "stock:QQQ"), market("both:X", "crypto:X")],
            thin=[market("thin:BTC", "crypto:BTC"), market("thin:QQQ", "stock:QQQ")])
        self.t.sources["coins"].prices = {"coins:BTC": 90.0}
        self.t.sources["thin"].prices = {"thin:BTC": 80.0, "thin:QQQ": 10.0}
        self.t.sources["both"].prices = {"both:BTC": 100.0, "both:QQQ": 50.0, "both:BTC-JUN": 10.0, "both:QQQ-JUN": 10.0}

    def closes(self, **closes):
        """The last days' closing prices, newest last. None is a day it didn't trade."""
        self.t.sources["both"].history = lambda asked, interval, limit: [
            Candle(time=NIGHT - DAY * (len(closes[asked.symbol]) - place), close=close)
            for place, close in enumerate(closes[asked.symbol]) if close is not None]

    def test_uses_a_venue_that_has_both(self):
        answer = self.t.ratio("BTC", "QQQ")
        self.assertEqual((answer["top"]["market"], answer["bottom"]["market"]), ("both:BTC", "both:QQQ"))
        self.assertEqual(answer["ratio"], 2.0)
        self.assertIn("They can drift from the real share", answer["warnings"][0])

    def test_when_the_quiet_side_is_the_same_the_busier_market_wins(self):
        t = terminal(both=[market("both:BTC", "crypto:BTC"), market("both:BTC-SMALL", "crypto:BTC", unit="USDC"),
                           market("both:QQQ", "stock:QQQ")])
        venue = t.sources["both"]
        for order in (venue.rows, [venue.rows[1], venue.rows[0], venue.rows[2]]):
            venue.prices = {market.id: 100.0 for market in order}
            traded = {"both:BTC": 7e9, "both:BTC-SMALL": 6e7, "both:QQQ": 1e6}
            venue.quote = lambda asked, traded=traded: Quote(market=asked.id, time=NIGHT, last=100.0,
                                                             volume_24h_usd=traded[asked.id])
            t.catalog.markets = lambda order=order: order
            self.assertEqual(t.ratio("BTC", "QQQ")["top"]["market"], "both:BTC")

    def test_only_divides_prices_from_the_same_moment(self):
        self.closes(BTC=[10.0, 20.0, 60.0], QQQ=[10.0, None, 20.0])
        answer = self.t.ratio("BTC", "QQQ", limit=3)
        self.assertEqual([row["ratio"] for row in answer["rows"]], [1.0, 3.0])
        self.assertIn("Asked for 3 rows, and both had a price at the same moment in 2 of them.", answer["warnings"])

    def test_where_it_sits_in_its_past(self):
        self.closes(BTC=[50.0, 75.0, 75.0, 200.0], QQQ=[50.0] * 4)
        answer = self.t.ratio("BTC", "QQQ", limit=4)
        self.assertEqual([answer[name] for name in ("low", "high", "average", "past_rows_below_now_pct")], [1, 4, 2, 75])

    def test_a_day_that_isnt_over_doesnt_count_as_the_past(self):
        self.t.sources["both"].history = lambda asked, interval, limit: [
            Candle(time=NIGHT - DAY * ago, close=close)
            for ago, close in ((1, 50.0), (0.5, 900.0 if asked.symbol == "BTC" else 1.0))]
        answer = self.t.ratio("BTC", "QQQ", limit=2)
        self.assertEqual((answer["high"], [row["complete"] for row in answer["rows"]]), (1.0, [True, False]))

    def test_says_when_no_venue_has_both(self):
        self.t.sources["coins"].prices["coins:X1"] = 25.0
        answer = self.t.ratio("both:BTC", "X1")
        self.assertEqual((answer["ratio"], answer["warnings"][0]),
                         (4.0, "No venue has both, so this divides both:BTC by coins:X1."))

    def test_an_old_price_comes_with_a_warning(self):
        self.t.sources["both"].ages = {"both:QQQ": 7200}
        self.assertEqual(self.t.ratio("BTC", "QQQ")["warnings"][0], "both:QQQ is old: 2 hours")

    def test_refuses_the_same_thing_twice(self):
        with self.assertRaises(TerminalError) as caught:
            self.t.ratio("both:BTC", "coins:BTC")
        self.assertEqual(caught.exception.code, "same_thing")

    def test_every_field(self):
        self.t.sources["both"].ages = {"both:BTC": 1.26}
        self.closes(BTC=[50.0, 90.0], QQQ=[50.0, 60.0])
        answer = self.t.ratio("BTC", "QQQ", limit=2)
        both = {"kind": "perp", "unit": "USDT"}
        self.assertEqual({name: answer[name] for name in ("top", "bottom", "interval", "rows")}, {
            "top": {"asset": "crypto:BTC", "market": "both:BTC", **both, "price": 100.0, "time": "2026-12-22T08:21:58Z",
                    "age_seconds": 1.3},
            "bottom": {"asset": "stock:QQQ", "market": "both:QQQ", **both, "price": 50.0, "time": "2026-12-22T08:22:00Z",
                       "age_seconds": 0},
            "interval": "1d", "rows": [{"time": "2026-12-20T08:22:00Z", "ratio": 1.0, "complete": True},
                                       {"time": "2026-12-21T08:22:00Z", "ratio": 1.5, "complete": True}]})
        self.assertEqual(answer["warnings"], [
            "This uses contracts that trade around the clock. They can drift from the real share."])

    def test_refuses_what_it_cant_give(self):
        for given, code, says in (({"interval": "2h"}, "bad_interval", "1m, 5m, 15m, 1h, 4h, 1d"),
                                  ({"limit": 1}, "bad_limit", "between 2 and 1000"),
                                  ({"limit": 1001}, "bad_limit", "between 2 and 1000")):
            with self.assertRaisesRegex(TerminalError, says) as caught:
                self.t.ratio("BTC", "QQQ", **given)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(len(self.t.ratio("BTC", "QQQ", "1h", 1000)["rows"]), 1000)

    def test_a_row_is_only_complete_when_both_are(self):
        for late in ("BTC", "QQQ"):
            self.t.sources["both"].history = lambda asked, interval, limit, late=late: [
                Candle(time=NIGHT - 2 * DAY, close=50.0, complete=asked.symbol != late)]
            answer = self.t.ratio("BTC", "QQQ")
            self.assertEqual(([row["complete"] for row in answer["rows"]], "low" in answer), ([False], False), late)

    def test_a_market_without_a_price_is_named(self):
        for change, says in (({"down": True}, "both:BTC has no price right now. Couldn't reach both"),
                             ({"quote": lambda asked: Quote(market=asked.id, time=NIGHT)}, "both:BTC has no price")):
            t = terminal(both=[market("both:BTC", "crypto:BTC"), market("both:QQQ", "stock:QQQ")])
            t.catalog.markets()
            vars(t.sources["both"]).update(change)
            with self.assertRaisesRegex(TerminalError, says) as caught:
                t.ratio("BTC", "QQQ")
            self.assertEqual(caught.exception.code, "no_price")

    def test_a_price_with_no_time_says_so(self):
        self.t.sources["both"].quote = lambda asked: Quote(market=asked.id, time=None, last=100.0,
                                                           volume_24h_usd=9e9)
        answer = self.t.ratio("BTC", "QQQ")
        self.assertEqual((answer["top"]["age_seconds"], answer["warnings"][0]), (None, "both:BTC is old: no time given"))

    def test_says_when_the_two_are_priced_in_different_coins(self):
        for unit, warned in (("USDC", True), ("USDT", False)):
            t = terminal(one=[market("one:BTC", "crypto:BTC")], two=[market("two:ETH", "crypto:ETH", unit=unit)])
            t.sources["one"].prices, t.sources["two"].prices = {"one:BTC": 100.0}, {"two:ETH": 50.0}
            self.assertEqual(t.ratio("BTC", "ETH")["warnings"], [
                "No venue has both, so this divides one:BTC by two:ETH.",
                *["One is priced in USDT and the other in USDC. This counts them as equal."] * warned])

    def test_one_venue_can_price_the_two_in_different_coins(self):
        t = terminal(one=[market("one:BTC", "crypto:BTC"), market("one:ETH", "crypto:ETH", unit="USDC")])
        t.sources["one"].prices = {"one:BTC": 100.0, "one:ETH": 50.0}
        self.assertEqual(t.ratio("BTC", "ETH")["warnings"],
                         ["One is priced in USDT and the other in USDC. This counts them as equal."])

    def test_only_a_share_standing_in_for_the_real_one_can_drift(self):
        """Two coins have no real share to drift from, and the real share can't drift from itself."""
        self.t.sources["both"].prices["both:X"] = 25.0
        self.assertEqual(self.t.ratio("both:BTC", "both:X")["warnings"], [])
        t = terminal(shares=(400.0, NIGHT), bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 100.0}
        t.sources["alpaca"].history = lambda asked, interval, limit: []
        self.assertNotIn("drift", " ".join(t.ratio("BTC", "alpaca:SPY")["warnings"]))

    def test_a_real_share_isnt_used_when_something_trades_around_the_clock(self):
        t = terminal(shares=(400.0, CLOSED_AT), bybit=[market("bybit:BTCUSDT", "crypto:BTC")],
                     other=[market("other:TSLA", "stock:TSLA", region="US")])
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:BTCUSDT": 100.0}, {"other:TSLA": 50.0}
        self.assertEqual(t.ratio("BTC", "TSLA")["bottom"]["market"], "other:TSLA")

    def test_a_pair_that_one_side_never_trades_loses_to_one_where_both_do(self):
        volumes = {"both:BTC": 900.0, "both:QQQ": None, "thin:BTC": 5.0, "thin:QQQ": 4.0}
        for name in ("both", "thin"):
            self.t.sources[name].quote = lambda asked: Quote(market=asked.id, time=NIGHT, last=100.0,
                                                             volume_24h_usd=volumes[asked.id])
        self.assertEqual(self.t.ratio("BTC", "QQQ")["top"]["market"], "thin:BTC")
        self.t.sources["both"].down = True
        self.t.sources["both"].quote = type(self.t.sources["both"]).quote.__get__(self.t.sources["both"])
        volumes["thin:QQQ"] = None
        self.assertEqual(self.t.ratio("BTC", "QQQ")["top"]["market"], "thin:BTC", "a quiet market beats one that's down")

    def test_rows_are_oldest_first_however_many_there_are(self):
        self.closes(BTC=[100.0] * 40, QQQ=[50.0] * 40)
        times = [row["time"] for row in self.t.ratio("BTC", "QQQ", limit=40)["rows"]]
        self.assertEqual((len(times), times), (40, sorted(times)))

    def test_a_past_the_same_as_now_isnt_below_it(self):
        self.closes(BTC=[100.0] * 4, QQQ=[50.0] * 4)
        self.assertEqual(self.t.ratio("BTC", "QQQ", limit=4)["past_rows_below_now_pct"], 0)

    def test_nothing_is_divided_by_a_rate_of_zero(self):
        t = terminal(both=[market("both:BTC", "crypto:BTC"), market("both:BOJ", "rate:BOJ", "official", "percent")])
        t.sources["both"].quote = lambda asked: Quote(market=asked.id, time=NIGHT, last=0.0 if "BOJ" in asked.id else 100.0)
        t.sources["both"].prices = {"both:BTC": 100.0, "both:BOJ": 0.0}
        with self.assertRaises(TerminalError) as caught:
            t.ratio("BTC", "both:BOJ")
        self.assertEqual((caught.exception.code, str(caught.exception)),
                         ("not_available", "both:BOJ is at zero right now, so nothing can be divided by it"))
        answer = t.ratio("both:BOJ", "BTC")
        self.assertEqual((answer["ratio"], answer["top"]["price"]), (0.0, 0.0))

    def test_past_rows_where_the_bottom_was_zero_are_left_out_and_it_says_so(self):
        self.closes(BTC=[100.0, 0.0, 100.0], QQQ=[0.0, 50.0, 50.0])
        answer = self.t.ratio("BTC", "QQQ", limit=3)
        self.assertEqual([row["ratio"] for row in answer["rows"]], [0.0, 2.0])
        self.assertEqual(answer["warnings"][-1], "Past rows left out because both:QQQ was at zero: 1.")
        self.closes(BTC=[100.0, 100.0], QQQ=[50.0, 50.0])
        self.assertNotIn("left out", " ".join(self.t.ratio("BTC", "QQQ", limit=2)["warnings"]))
