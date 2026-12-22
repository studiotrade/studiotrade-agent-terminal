import unittest

from .fakes import CLOSED_AT, TESLA, market, terminal


class History(unittest.TestCase):
    def test_uses_another_market_when_the_share_has_no_history_and_says_so(self):
        t = terminal(shares=(400.0, CLOSED_AT), bybit=TESLA["bybit"])
        t.sources["bybit"].prices = {"bybit:TSLAUSDT": 396.0}
        answer = t.history("TSLA", "1h", 3)
        self.assertEqual((answer["market"], len(answer["rows"])), ("bybit:TSLAUSDT", 3))
        self.assertIn("It isn't the real share", answer["warnings"][0])
        self.assertEqual(answer["missing"][0]["what"], "history of the real share")

    def test_bundles_are_unpacked_in_both_price_and_volume(self):
        t = terminal(bybit=[market("bybit:1000PEPEUSDT", "crypto:PEPE", units=1000.0)])
        t.sources["bybit"].prices = {"bybit:1000PEPEUSDT": 4.0}
        row = t.history("PEPE", "1h", 1)["rows"][0]
        self.assertEqual((row["close"], row["volume"]), (0.001, 1000.0))

    def test_funding_says_how_often_its_paid(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 5e4}
        self.assertEqual(t.history("BTC", funding=True, limit=3)["funding_hours"], 8)
