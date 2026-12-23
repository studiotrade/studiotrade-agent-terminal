"""USDT trades at 0.99 dollars here, so anything priced in it is 1% cheaper than it looks."""

import unittest

from .fakes import CLOSED_AT, TESLA, market, terminal


class Dollars(unittest.TestCase):
    def setUp(self):
        self.t = terminal(shares=(396.0, CLOSED_AT), **TESLA, coins=[
            market("coins:USDT-USDC", "crypto:USDT", "spot", "USDC"), market("coins:USDT", "crypto:USDT", "spot", "USD"),
            market("coins:USDT-THIN", "crypto:USDT", "spot", "USD"), market("coins:BTC", "crypto:BTC", "spot", "USD"),
            market("coins:BTC-T", "crypto:BTC", "spot", "USDT"), market("coins:BTC-C", "crypto:BTC", "spot", "USDC")])
        self.t.sources["bybit"].prices = {"bybit:TSLAUSDT": 400.0}
        self.t.sources["other"].prices = {"other:TSLA": 396.0}
        self.coins = self.t.sources["coins"]
        self.coins.prices = {"coins:USDT": 0.99, "coins:USDT-THIN": 0.5, "coins:USDT-USDC": 0.7}
        self.coins.books = {"coins:BTC": self.asks(100.5), "coins:BTC-T": self.asks(101.0), "coins:BTC-C": self.asks(102.0)}

    @staticmethod
    def asks(price):
        return {"bids": [[price - 1, 1000]], "asks": [[price, 1000]]}

    def test_the_gap_to_the_real_share_is_in_dollars_and_the_venues_price_is_untouched(self):
        answer = self.t.price("TSLA")
        rows = {row["market"]: row for row in answer["markets"]}
        self.assertEqual((rows["bybit:TSLAUSDT"]["price"], rows["bybit:TSLAUSDT"]["price_usd"]), (400.0, 396.0))
        self.assertEqual([row["vs_real_pct"] for row in rows.values()], [0.0, 0.0])
        self.assertNotIn("price_usd", rows["other:TSLA"])
        self.assertIn("USDT is worth $0.9900 right now, and comparisons use that.", answer["warnings"])

    def test_the_cheapest_place_to_buy_is_the_cheapest_in_dollars(self):
        answer = self.t.book("BTC", size=1)
        self.assertEqual([(row["market"], row["buy"]["average"], row["buy"]["average_usd"]) for row in answer["books"]],
                         [("coins:BTC-T", 101.0, 99.99), ("coins:BTC", 100.5, 100.5), ("coins:BTC-C", 102.0, 102.0)])
        self.assertIn("USDC is counted as one dollar.", answer["warnings"][-1])

    def test_an_amount_in_dollars_buys_more_with_a_cheaper_coin(self):
        self.coins.books = {name: self.asks(100.5) for name in self.coins.books}
        sizes = {row["market"]: row["buy"]["size"] for row in self.t.book("BTC", usd=99)["books"]}
        self.assertEqual((sizes["coins:BTC"], round(sizes["coins:BTC-T"], 6)), (0.99, 1.0))

    def test_without_a_price_it_counts_as_a_dollar_and_says_so(self):
        self.coins.down = True
        answer = self.t.price("TSLA")
        self.assertEqual([row["vs_real_pct"] for row in answer["markets"]], [1.01, 0.0])
        self.assertIn("USDT is counted as one dollar, because no source has a price for it right now.", answer["warnings"])

    def test_it_isnt_asked_about_when_nothing_is_priced_in_it(self):
        self.assertNotIn("USDT", " ".join(self.t.book("coins:BTC", size=1)["warnings"]))
        self.assertIsNone(self.t.store.load("usdt"))

    def test_what_is_waiting_in_the_book_is_in_dollars(self):
        rows = {row["market"]: row["buy_within_half_pct_usd"] for row in self.t.book("BTC")["books"]}
        self.assertEqual((rows["coins:BTC-T"], rows["coins:BTC-C"]), (99990, 102000))
