import unittest

from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import Candle, Rate
from agent_terminal.sources.base import Source

from .fakes import CLOSED_AT, NIGHT, TESLA, market, one_market, terminal

HOUR = 3600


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

    def test_a_payment_sent_twice_is_counted_once(self):
        t = one_market()
        t.sources["bybit"].rates = [Rate(time=NIGHT - hours * 3600, rate=0.0001) for hours in (16, 8, 8)]
        answer = t.history("BTC", funding=True, limit=3)
        self.assertEqual((len(answer["rows"]), answer["funding_hours"], answer["average_yearly_pct"]), (2, 8.0, 10.95))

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

    def test_every_field_oldest_first(self):
        """Every number is different, so none can be mistaken for another."""
        t = one_market()
        t.sources["bybit"].history = lambda asked, interval, limit: [
            Candle(time=NIGHT - HOUR, open=1.0, high=4.0, low=0.5, close=3.0, volume=10.0),
            Candle(time=NIGHT - 60, close=3.5)]
        self.assertEqual(t.history("BTC", "1h", 2), {
            "asked": "2026-12-22T08:22:00Z", "asset": "crypto:BTC", "market": "bybit:BTCUSDT", "unit": "USDT",
            "interval": "1h", "rows": [
                {"time": "2026-12-22T07:22:00Z", "open": 1.0, "high": 4.0, "low": 0.5, "close": 3.0, "volume": 10.0,
                 "complete": True}, {"time": "2026-12-22T08:21:00Z", "close": 3.5, "complete": False}],
            "warnings": ["The last row is still in progress."], "missing": []})

    def test_when_a_row_is_complete_depends_on_its_length(self):
        t = one_market()
        for interval, seconds in (("1m", 60), ("5m", 300), ("15m", 900), ("1h", 3600), ("4h", 14400), ("1d", 86400)):
            t.sources["bybit"].history = lambda asked, interval, limit, seconds=seconds: [
                Candle(time=NIGHT - seconds, close=1.0), Candle(time=NIGHT - seconds + 1, close=1.0)]
            self.assertEqual([row["complete"] for row in t.history("BTC", interval, 2)["rows"]], [True, False], interval)

    def test_says_when_there_are_fewer_rows_than_asked_for(self):
        t = one_market()
        t.sources["bybit"].history = lambda asked, interval, limit: [Candle(time=NIGHT - HOUR, close=1.0)] * (limit > 5)
        self.assertEqual(t.history("BTC", "1h", 9)["warnings"], ["Asked for 9 rows and got 1."])
        self.assertEqual(t.history("BTC", "1h", 1)["warnings"], ["Asked for 1 rows and got 0."])

    def test_refuses_what_it_cant_give(self):
        for given, code, says in (({"interval": "2h"}, "bad_interval", "1m, 5m, 15m, 1h, 4h, 1d"),
                                  ({"limit": 0}, "bad_limit", "between 1 and 1000"),
                                  ({"limit": 1001}, "bad_limit", "between 1 and 1000")):
            with self.assertRaisesRegex(TerminalError, says) as caught:
                one_market().history("BTC", **given)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(len(one_market().history("BTC", limit=1000)["rows"]), 1000)

    def test_a_share_named_on_its_own_isnt_swapped_for_something_else(self):
        t = terminal(shares=(400.0, CLOSED_AT), **TESLA)
        with self.assertRaisesRegex(TerminalError, "doesn't offer price history"):
            t.history("alpaca:TSLA")
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        self.assertIn("doesn't offer price history", t.history("TSLA")["missing"][0]["why"])


class Funding(unittest.TestCase):
    def test_every_field(self):
        t = one_market()
        t.sources["bybit"].rates = [Rate(time=NIGHT - 8 * HOUR, rate=0.0), Rate(time=NIGHT, rate=0.0002)]
        self.assertEqual(t.history("BTC", funding=True, limit=2), {
            "asked": "2026-12-22T08:22:00Z", "asset": "crypto:BTC", "market": "bybit:BTCUSDT", "unit": "rate",
            "funding_hours": 8.0, "average": 0.0001, "average_yearly_pct": 10.95, "highest": 0.0002, "lowest": 0.0,
            "times_buyers_paid": 1, "times_sellers_paid": 0, "rows": [
                {"time": "2026-12-22T00:22:00Z", "rate": 0.0}, {"time": "2026-12-22T08:22:00Z", "rate": 0.0002}],
            "warnings": [], "missing": []})

    def test_one_rate_isnt_enough_to_say_how_often_its_paid(self):
        answer = one_market().history("BTC", funding=True, limit=1)
        self.assertEqual((len(answer["rows"]), "funding_hours" in answer), (1, False))

    def test_it_comes_from_a_perp_even_if_spot_trades_more(self):
        t = terminal(bybit=[market("bybit:SPOT", "crypto:BTC", "spot"), market("bybit:PERP", "crypto:BTC"),
                            market("bybit:SMALL", "crypto:BTC")])
        t.sources["bybit"].prices = {"bybit:SPOT": 100.0, "bybit:PERP": 100.0, "bybit:SMALL": 100.0}
        self.assertEqual(t.history("BTC", funding=True)["market"], "bybit:PERP")

    def test_looking_up_funding_doesnt_change_where_prices_come_from(self):
        t = terminal(bybit=[market("bybit:SPOT", "crypto:BTC", "spot"), market("bybit:PERP", "crypto:BTC"),
                            market("bybit:SMALL", "crypto:BTC")])
        t.sources["bybit"].prices = {"bybit:SPOT": 100.0, "bybit:PERP": 100.0, "bybit:SMALL": 100.0}
        for funding, name in ((True, "bybit:PERP"), (False, "bybit:SPOT"), (True, "bybit:PERP"), (False, "bybit:SPOT")):
            self.assertEqual(t.history("BTC", funding=funding)["market"], name)
        self.assertEqual(watch.add(t, "BTC", 200, None)["market"], "bybit:SPOT")

    def test_rates_an_hour_and_a_half_apart(self):
        t = one_market()
        t.sources["bybit"].rates = [Rate(time=NIGHT - n * 1.5 * HOUR, rate=0.0001) for n in (2, 1, 0)]
        self.assertEqual(t.history("BTC", funding=True, limit=3)["funding_hours"], 1.5)

    def test_spot_alone_gets_the_venues_own_refusal(self):
        t = terminal(coins=[market("coins:BTC", "crypto:BTC", "spot"), market("coins:BTC-2", "crypto:BTC", "spot")])
        t.sources["coins"].prices = {"coins:BTC": 100.0, "coins:BTC-2": 100.0}
        t.sources["coins"].funding = lambda asked, limit: (_ for _ in ()).throw(TerminalError("not_available", "No funding"))
        with self.assertRaisesRegex(TerminalError, "No funding"):
            t.history("BTC", funding=True)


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
