import unittest

from agent_terminal.errors import TerminalError

from .fakes import NIGHT, market, terminal


class Book(unittest.TestCase):
    def setUp(self):
        self.t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        self.t.sources["bybit"].books = {"bybit:BTCUSDT": {"bids": [[99.0, 1], [98.0, 1]], "asks": [[101.0, 1], [103.0, 1]]}}

    def test_cost_of_a_size(self):
        buy = self.t.book("BTC", size=2)["books"][0]["buy"]
        self.assertEqual((buy["filled"], buy["average"], buy["worst"], buy["cost_pct"]), (True, 102.0, 103.0, 2.0))

    def test_says_which_are_contracts(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")], coins=[market("coins:BTC", "crypto:BTC", "spot")])
        for name in ("bybit", "coins"):
            t.sources[name].books = {t.sources[name].rows[0].id: {"bids": [[99.0, 1]], "asks": [[101.0, 1]]}}
        answer = t.book("BTC", size=1)
        self.assertEqual({row["kind"] for row in answer["books"]}, {"perp", "spot"})
        self.assertIn("you don't own the asset", " ".join(answer["warnings"]))

    def test_says_when_the_book_is_too_thin(self):
        buy = self.t.book("BTC", size=5)["books"][0]["buy"]
        self.assertEqual((buy["filled"], buy["only"]), (False, 2))
        self.assertNotIn("average", buy)

    def test_refuses_nonsense_sizes(self):
        for given in ({"size": 0}, {"usd": -5}, {"size": 1, "usd": 1}):
            with self.assertRaises(TerminalError):
                self.t.book("BTC", **given)

    def test_a_published_figure_has_no_book(self):
        for kind in ("index", "official"):
            t = terminal(other=[market("other:DVOL", "index:BTCDVOL", kind)])
            with self.assertRaisesRegex(TerminalError, "nothing to trade"):
                t.book("DVOL")

    def test_a_real_share_has_no_book_here(self):
        t = terminal(shares=(76.1, NIGHT), bybit=[])
        with self.assertRaisesRegex(TerminalError, "No connected source has an order book"):
            t.book("HYG")
