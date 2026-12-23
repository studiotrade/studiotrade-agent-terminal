import unittest

from agent_terminal.model import Rate
from agent_terminal.sources.base import Source

from .fakes import CLOSED_AT, TESLA, market, one_market, terminal


class History(unittest.TestCase):
    def test_uses_another_market_when_the_share_has_no_history_and_says_so(self):
        t = terminal(shares=(400.0, CLOSED_AT), bybit=TESLA["bybit"])
        t.sources["bybit"].prices = {"bybit:TSLAUSDT": 396.0}
        answer = t.history("TSLA", "1h", 3)
        self.assertEqual((answer["market"], len(answer["rows"])), ("bybit:TSLAUSDT", 3))
        self.assertIn("It isn't the real share", answer["warnings"][0])
        self.assertEqual(answer["missing"][0]["what"], "history of the real share")

    def test_funding_says_how_often_its_paid(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 5e4}
        self.assertEqual(t.history("BTC", funding=True, limit=3)["funding_hours"], 8)

    def test_what_funding_adds_up_to_in_a_year_even_if_it_started_being_paid_more_often(self):
        t = one_market()
        t.sources["bybit"].rates = [Rate(time=3600 * hour, rate=rate) for hour, rate in
                                    ((0, 0.0004), (8, 0.0004), (16, -0.0001), (17, 0.0001), (18, 0.0002))]
        answer = t.history("BTC", funding=True, limit=9)
        self.assertEqual((answer["average"], answer["highest"], answer["lowest"]), (0.0002, 0.0004, -0.0001))
        self.assertEqual((answer["times_buyers_paid"], answer["times_sellers_paid"]), (4, 1))
        self.assertAlmostEqual(answer["average_yearly_pct"], 0.001 / 19 * 8760 * 100, 2)
        self.assertEqual(answer["warnings"], ["Asked for 9 rows and got 5. That's all bybit has for it."])

    def test_a_long_history_of_a_share_mentions_dividends(self):
        t = one_market()
        t.sources["bybit"].about_history = "No dividends."
        self.assertEqual(["No dividends." in t.history("BTC", limit=rows)["warnings"] for rows in (24, 24 * 31 + 2)],
                         [False, True])


class FurtherBack(unittest.TestCase):
    """Each venue only gives so many funding rates at a time."""

    def read(self, limit, have=1000, at_most=200):
        now, asked = 1_000_000_000, []

        def ask(end):
            asked.append(end)
            return [Rate(time=now - 3600 * n, rate=n) for n in range(have - 1, -1, -1) if now - 3600 * n <= end][-at_most:]
        source = Source({})
        source.now = lambda: now
        return [rate.rate for rate in source.back_through(ask, limit)], len(asked)

    def test_keeps_asking_until_there_are_enough(self):
        self.assertEqual(self.read(450), (list(range(449, -1, -1)), 3))

    def test_stops_when_there_are_none_left(self):
        self.assertEqual(self.read(1000, have=250), (list(range(249, -1, -1)), 3))
