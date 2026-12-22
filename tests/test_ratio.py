import unittest

from agent_terminal.errors import TerminalError
from agent_terminal.model import Candle, Quote

from .fakes import NIGHT, market, terminal

DAY = 86400


class Ratio(unittest.TestCase):
    """Bitcoin and QQQ both trade on `both`, and less on `thin`. The futures on `both` trade the most of all."""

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
