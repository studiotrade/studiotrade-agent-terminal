import unittest
from unittest import mock

from agent_terminal.dollars import Dollars
from agent_terminal.errors import TerminalError
from agent_terminal.model import Book as Orders

from .fakes import NIGHT, market, terminal


class Book(unittest.TestCase):
    def setUp(self):
        self.t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        self.t.sources["bybit"].books = {"bybit:BTCUSDT": {"bids": [[99.0, 1], [98.0, 1]], "asks": [[101.0, 1], [103.0, 1]]}}

    def test_cost_of_a_size(self):
        buy = self.t.book("BTC", size=2)["books"][0]["buy"]
        self.assertEqual((buy["filled"], buy["average"], buy["worst"], buy["cost_pct"]), (True, 102.0, 103.0, 2.0))
        sell = self.t.book("BTC", size=2)["books"][0]["sell"]
        self.assertEqual((sell["filled"], sell["average"], sell["worst"], sell["cost_pct"]), (True, 98.5, 98.0, 1.5))

    def test_says_which_are_contracts(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")], coins=[market("coins:BTC", "crypto:BTC", "spot")])
        for name in ("bybit", "coins"):
            t.sources[name].books = {t.sources[name].rows[0].id: {"bids": [[99.0, 1]], "asks": [[101.0, 1]]}}
        answer = t.book("BTC", size=1)
        self.assertEqual({row["kind"] for row in answer["books"]}, {"perp", "spot"})
        self.assertIn("you don't own the asset", " ".join(answer["warnings"]))

    def test_says_when_the_book_is_too_thin(self):
        buy = self.t.book("BTC", size=5)["books"][0]["buy"]
        self.assertEqual((buy["filled"], buy["size"], buy["only"], buy["only_usd"]), (False, 5, 2, 204))
        self.assertIn("The 2 best prices we can see don't hold enough", buy["why"])
        self.assertNotIn("average", buy)

    def test_refuses_nonsense_sizes(self):
        for given in ({"size": 0}, {"usd": -5}, {"size": 1, "usd": 1}):
            with self.assertRaises(TerminalError):
                self.t.book("BTC", **given)

    def test_a_very_small_size_is_fine(self):
        self.assertEqual(self.t.book("BTC", size=0.5)["books"][0]["buy"]["average"], 101.0)
        self.assertEqual(self.t.book("BTC", usd=0.5)["books"][0]["buy"]["size"], 0.004950495050)

    def test_dollars_buy_and_sell_exactly_that_many_dollars(self):
        """The sizes differ, because buying costs more than selling brings in."""
        row = self.t.book("BTC", usd=152.5)["books"][0]
        self.assertEqual([(row[side]["filled"], row[side]["size"], row[side]["worst"]) for side in ("buy", "sell")],
                         [(True, 1.5, 103.0), (True, 1.545918367, 98.0)])
        for side in ("buy", "sell"):
            self.assertAlmostEqual(row[side]["size"] * row[side]["average_usd"], 152.5, 5)

    def test_dollars_are_dollars_when_the_market_trades_in_usdt(self):
        self.t.sources["bybit"].books = {"bybit:BTCUSDT": {"bids": [[99.0, 9]], "asks": [[100.0, 9]]}}
        with mock.patch.object(Dollars, "worth", lambda self, unit: 0.5):
            buy = self.t.book("BTC", usd=100)["books"][0]["buy"]
            thin = self.t.book("BTC", usd=5000)["books"][0]["buy"]
        self.assertEqual((thin["only"], thin["only_usd"]), (9, 450))
        self.assertEqual((buy["size"], buy["average"], buy["average_usd"]), (2, 100, 50))

    def test_when_the_book_cant_take_that_many_dollars_it_says_how_many_it_can(self):
        buy = self.t.book("BTC", usd=500)["books"][0]["buy"]
        self.assertEqual((buy["filled"], buy["usd"], buy["only"], buy["only_usd"]), (False, 500, 2, 204))
        self.assertNotIn("size", buy)

    def test_a_published_figure_has_no_book(self):
        for kind in ("index", "official"):
            t = terminal(other=[market("other:DVOL", "index:BTCDVOL", kind)])
            with self.assertRaisesRegex(TerminalError, "nothing to trade"):
                t.book("DVOL")

    def test_a_real_share_has_no_book_here(self):
        t = terminal(shares=(76.1, NIGHT), bybit=[])
        with self.assertRaisesRegex(TerminalError, "No connected source has an order book"):
            t.book("HYG")


class ManyBooks(unittest.TestCase):
    """The same coin on three venues. `cheap` has the best price but hardly anything for sale at it."""

    def setUp(self):
        self.t = terminal(cheap=[market("cheap:BTC", "crypto:BTC", "spot", "USD")],
                          deep=[market("deep:BTC", "crypto:BTC", "spot", "USD")],
                          dear=[market("dear:BTC", "crypto:BTC", "spot", "USD")])
        for name, price, size in (("cheap", 100.0, 1), ("deep", 101.0, 50), ("dear", 102.0, 50)):
            self.t.sources[name].books = {f"{name}:BTC": {"bids": [[price - 1, size]], "asks": [[price, size]]}}

    def test_one_that_cant_fill_it_never_comes_first(self):
        for size, order in ((1, ["cheap:BTC", "deep:BTC", "dear:BTC"]), (2, ["deep:BTC", "dear:BTC", "cheap:BTC"])):
            for given in ({"size": size}, {"usd": size * 99}):
                answer = self.t.book("BTC", **given)
                self.assertEqual([row["market"] for row in answer["books"]], order, given)
                self.assertIn("Cheapest to buy comes first", " ".join(answer["warnings"]))

    def test_when_none_can_fill_it_they_all_say_so(self):
        self.assertEqual({row["buy"]["filled"] for row in self.t.book("BTC", size=1e9)["books"]}, {False})

    def test_without_a_size_nothing_is_called_the_cheapest(self):
        self.assertEqual(self.t.book("BTC")["warnings"], [])

    @staticmethod
    def priced_at(bid, ask):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        t.sources["bybit"].books = {"bybit:BTCUSDT": {"bids": [[bid, 1.0]], "asks": [[ask, 1.0]]}}
        return t.book("BTC")

    def test_a_best_price_of_zero_isnt_a_price(self):
        self.assertEqual(self.priced_at(0.5, 0.5)["books"][0]["bid"], 0.5)
        for bid, ask in ((0.0, 1.0), (1.0, 0.0), (-1.0, 1.0)):
            answer = self.priced_at(bid, ask)
            self.assertEqual((answer["books"], answer["missing"]), ([], [
                {"what": "order book on bybit:BTCUSDT", "why": "The best price on one side isn't above zero"}]))

    def test_a_venue_that_fails_is_named_and_the_others_still_answer(self):
        def fail(asked):
            raise TerminalError("unreachable", "Couldn't reach cheap")
        self.t.sources["cheap"].book = fail
        self.t.sources["deep"].books["deep:BTC"]["asks"] = []
        answer = self.t.book("BTC", size=1)
        self.assertEqual([row["market"] for row in answer["books"]], ["dear:BTC"])
        self.assertEqual(answer["missing"], [{"what": "order book on cheap:BTC", "why": "Couldn't reach cheap"},
                                             {"what": "order book on deep:BTC", "why": "One side is empty"}])
        failing = {row["source"]: row.get("problem", "") for row in self.t.status()["sources"]}
        self.assertIn("Couldn't reach cheap", failing["cheap"])
        self.assertEqual(failing["dear"], "")

    def test_an_old_book_comes_with_a_warning(self):
        self.t.sources["deep"].book = lambda asked: Orders(time=NIGHT - 120, bids=[(100.0, 9)], asks=[(101.0, 9)])
        answer = self.t.book("BTC")
        self.assertEqual({row["market"]: row["age_seconds"] for row in answer["books"]},
                         {"cheap:BTC": 0, "deep:BTC": 120, "dear:BTC": 0})
        self.assertEqual(answer["warnings"], ["deep:BTC is old: 2 minutes"])

    def test_one_priced_like_something_else_comes_with_a_warning(self):
        self.t.sources["dear"].books = {"dear:BTC": {"bids": [[3.0, 1]], "asks": [[3.1, 1]]}}
        self.assertIn("dear:BTC is -97% from the middle price. It may not track the same thing.",
                      self.t.book("BTC")["warnings"])

    def test_only_a_mix_says_some_are_contracts(self):
        self.assertNotIn("you don't own the asset", " ".join(self.t.book("BTC", size=1)["warnings"]))


    def test_a_venue_that_answers_again_isnt_still_called_broken(self):
        usual = self.t.sources["cheap"].book
        self.t.sources["cheap"].book = lambda asked: (_ for _ in ()).throw(TerminalError("unreachable", "No luck"))
        for ready in (False, True):
            self.t.book("BTC")
            self.assertEqual(self.t.status()["sources"][0]["ready"], ready)
            self.t.sources["cheap"].book = usual


class WhatIsWaiting(unittest.TestCase):
    """The middle is 100, so half a percent either way is 99.5 to 100.5."""

    def row(self, bids, asks):
        t = terminal(bybit=[market("bybit:BTCUSDC", "crypto:BTC", "spot", "USDC")])
        t.sources["bybit"].books = {"bybit:BTCUSDC": {"bids": bids, "asks": asks}}
        return t.book("BTC")["books"][0]

    def test_every_field(self):
        self.assertEqual(self.row([[99.9, 10], [99.6, 5], [99.0, 100]], [[100.1, 10], [100.4, 20], [101.0, 100]]), {
            "market": "bybit:BTCUSDC", "kind": "spot", "unit": "USDC", "time": "2026-12-22T08:22:00Z", "age_seconds": 0,
            "bid": 99.9, "ask": 100.1, "spread_pct": 0.2, "buy_within_half_pct_usd": 3009, "sell_within_half_pct_usd": 1497})

    def test_says_when_the_venue_may_be_hiding_more(self):
        deep, shallow = [[99.9, 10], [99.0, 1]], [[100.1, 10]]
        self.assertIn("there may be more", self.row(deep, shallow)["note"])
        self.assertNotIn("note", self.row(deep, [*shallow, [101.0, 1]]))


    def test_orders_most_of_a_percent_away_arent_near(self):
        row = self.row([[99.9, 10], [99.4, 5], [99.0, 1]], [[100.1, 10], [100.7, 20], [101.0, 1]])
        self.assertEqual((row["buy_within_half_pct_usd"], row["sell_within_half_pct_usd"]), (1001, 999))

    def test_how_old_it_is_and_what_its_of(self):
        t = terminal(bybit=[market("bybit:BTCUSDC", "crypto:BTC", "spot", "USDC")])
        t.sources["bybit"].book = lambda asked: Orders(time=NIGHT - 12.34, bids=[(99.0, 1.0)], asks=[(101.0, 1.0)])
        answer = t.book("BTC")
        self.assertEqual((answer["asset"], answer["books"][0]["age_seconds"]), ("crypto:BTC", 12.3))


class Futures(unittest.TestCase):
    """A dated future costs something else on purpose, so it's only shown when it's the one that was asked for."""

    def test_left_out_unless_its_named(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC"), market("bybit:BTC-MAR", "crypto:BTC", "future")])
        t.sources["bybit"].books = {name: {"bids": [[99.0, 1]], "asks": [[101.0, 1]]}
                                    for name in ("bybit:BTCUSDT", "bybit:BTC-MAR")}
        for asked, shown in (("BTC", "bybit:BTCUSDT"), ("bybit:BTC-MAR", "bybit:BTC-MAR")):
            self.assertEqual([row["market"] for row in t.book(asked)["books"]], [shown])

    def test_a_published_figure_beside_a_perp_doesnt_hide_its_book(self):
        t = terminal(bybit=[market("bybit:US10Y", "yield:US10Y"), market("bybit:OFFICIAL", "yield:US10Y", "official")])
        t.sources["bybit"].books = {"bybit:US10Y": {"bids": [[4.9, 1]], "asks": [[5.1, 1]]}}
        self.assertEqual([row["market"] for row in t.book("10Y")["books"]], ["bybit:US10Y"])


class Refusals(unittest.TestCase):
    def test_every_refusal_has_a_code_a_program_can_read(self):
        t = terminal(shares=(76.1, NIGHT), bybit=[market("bybit:BTCUSDT", "crypto:BTC"),
                                                  market("bybit:DVOL", "index:BTCDVOL", "index")])
        for asked, given, code in (("BTC", {"size": 0}, "bad_size"), ("BTC", {"usd": 0}, "bad_size"),
                                   ("BTC", {"size": 1, "usd": 1}, "bad_size"), ("DVOL", {}, "not_available"),
                                   ("HYG", {}, "not_available")):
            with self.subTest(asked, given=given), self.assertRaises(TerminalError) as caught:
                t.book(asked, **given)
            self.assertEqual(caught.exception.code, code)
