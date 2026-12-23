"""Some tokens trade a thousand at a time. No answer should ever give the price of a bundle."""

import unittest
from dataclasses import replace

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

    def test_a_last_trade_or_a_mark_is_for_one_too(self):
        quote = self.venue.quote
        for given in ({"last": 5.0}, {"mark": 5.0}):
            self.venue.quote = lambda market, given=given: replace(quote(market), bid=None, ask=None, **given)
            self.assertEqual(self.t.price("PEPE")["markets"][0]["price"], 0.005, given)

    def test_a_book_with_nobody_on_one_side_has_no_price(self):
        for side in ("bids", "asks"):
            self.setUp()
            self.venue.books["bybit:1000PEPEUSDT"][side] = []
            answer = self.t.book("PEPE")
            self.assertEqual((answer["books"], [gap["why"] for gap in answer["missing"]]), ([], ["One side is empty"]))

    def test_options_on_a_bundle_are_refused(self):
        t = terminal(bybit=[market("bybit:options/PEPE", "crypto:PEPE", kind="options", units=1000.0)])
        t.sources["bybit"].contracts = {"bybit:options/PEPE": []}
        why = t.options("PEPE")["missing"][0]["why"]
        self.assertIn("priced in bundles", why)

    def test_a_venue_is_asked_about_odds_only_on_its_own_markets_for_one(self):
        t = terminal(bybit=[market("bybit:PEPE", "crypto:PEPE"), market("bybit:1000PEPE", "crypto:PEPE", units=1000.0)],
                     other=[market("other:PEPE", "crypto:PEPE")])
        asked = {}
        for name in ("bybit", "other"):
            t.sources[name].questions = lambda asset, markets, name=name: asked.update({name: [m.id for m in markets]}) or []
        t.odds("PEPE")
        self.assertEqual(asked, {"bybit": ["bybit:PEPE"], "other": ["other:PEPE"]})


class SharesPerToken(unittest.TestCase):
    """A tokenized share grows as its dividends are reinvested, and venues only say how much it's worth today."""

    WARNING = ("Past prices on {} are for one share, worked out from today's {} shares per token. Dividends raise that "
               "number and splits change it, so older prices here can be off, usually a little too low.")

    def setUp(self):
        self.t = terminal(bybit=[
            market("bybit:spot/MCDX", "stock:MCD", "token", units=1.0261358586171303),
            market("bybit:spot/NVDAX", "stock:NVDA", "token", units=1.0028),
            market("bybit:spot/TSLAX", "stock:TSLA", "token"),
            market("bybit:1000PEPE", "crypto:PEPE", units=1000.0)])
        self.t.sources["bybit"].prices = {row.id: 300.0 for row in self.t.sources["bybit"].rows}

    def test_past_prices_say_the_number_of_shares_is_todays(self):
        self.assertEqual(self.t.history("bybit:spot/MCDX", "1h", 3)["warnings"],
                         [self.WARNING.format("bybit:spot/MCDX", "1.02614")])

    def test_so_does_a_ratio_for_each_side(self):
        warnings = self.t.ratio("MCD", "NVDA", "1h", 3)["warnings"]
        for name, units in (("bybit:spot/MCDX", "1.02614"), ("bybit:spot/NVDAX", "1.0028")):
            self.assertIn(self.WARNING.format(name, units), warnings)

    def test_one_share_per_token_or_a_bundle_that_never_changes_needs_no_warning(self):
        for name in ("bybit:spot/TSLAX", "PEPE"):
            self.assertEqual(self.t.history(name, "1h", 3)["warnings"], [], name)
