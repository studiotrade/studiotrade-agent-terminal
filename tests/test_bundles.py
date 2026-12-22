"""Some tokens trade a thousand at a time. No answer should ever give the price of a bundle."""

import unittest

from agent_terminal import watch

from .fakes import market, terminal


class Bundles(unittest.TestCase):
    def setUp(self):
        self.t = terminal(bybit=[market("bybit:1000PEPEUSDT", "crypto:PEPE", units=1000.0)])
        self.venue = self.t.sources["bybit"]
        self.venue.prices = {"bybit:1000PEPEUSDT": 4.0}
        self.venue.books = {"bybit:1000PEPEUSDT": {"bids": [(3.9, 2.0)], "asks": [(4.1, 2.0)]}}

    def test_price(self):
        row = self.t.price("PEPE")["markets"][0]
        self.assertAlmostEqual(row["price"], 0.004)
        self.assertAlmostEqual(row["ask"], 0.0040004)

    def test_last_seen_price(self):
        self.t.price("PEPE")
        self.venue.down = True
        self.assertAlmostEqual(self.t.price("PEPE")["missing"][0]["last_seen"]["price"], 0.004)

    def test_history(self):
        row = self.t.history("PEPE", "1h", 1)["rows"][0]
        self.assertEqual([row[key] for key in ("open", "high", "low", "close", "volume")], [0.004] * 4 + [1000.0])

    def test_book(self):
        row = self.t.book("PEPE", size=2000)["books"][0]
        self.assertEqual((row["ask"], row["buy"]["filled"], row["buy"]["average"]), (0.0041, True, 0.0041))
        self.assertFalse(self.t.book("PEPE", size=2001)["books"][0]["buy"]["filled"])

    def test_watch(self):
        self.assertAlmostEqual(watch.add(self.t, "PEPE", above=0.005, below=None)["price_now"], 0.004)
        self.venue.prices = {"bybit:1000PEPEUSDT": 6.0}
        self.assertAlmostEqual(watch.wait(self.t, None, 0)["events"][0]["price"], 0.006)
