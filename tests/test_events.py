import unittest

from agent_terminal.errors import TerminalError
from agent_terminal.model import Event, Happening, from_iso

from .fakes import CLOSED_AT, NIGHT, TESLA, market, terminal
from .test_options import contract

PERP, OPTIONS = "bybit:TSLAUSDT", "bybit:options/TSLA"
HOUR = 3600


class Events(unittest.TestCase):
    def setUp(self):
        self.t = terminal(bybit=[*TESLA["bybit"], market(OPTIONS, "stock:TSLA", "options", region="US")],
                          shares=(1000.0, CLOSED_AT))
        self.venue = self.t.sources["bybit"]
        self.venue.prices = {PERP: 100.0}
        self.venue.contracts = {OPTIONS: [contract("put", 100.0, -0.5, 0.6)]}

    def list(self, id, what, time, amount, done=False, **more):
        self.venue.happened = {id: [Event(what=what, time=time, done=done, amount=amount, **more)]}

    def options(self):
        answer = self.t.options("TSLA")
        return " ".join(answer["warnings"]), [item["what"] for item in answer["missing"]]

    def test_a_coming_split_says_contracts_can_be_renamed(self):
        self.list(OPTIONS, Happening.SPLIT, NIGHT + HOUR, 4.0)
        self.assertIn(f"A 4-for-1 split on {OPTIONS} is due at 2026-12-22T09:22:00Z. The price will change by 4 times",
                      self.options()[0])
        self.assertNotIn("split", " ".join(self.t.price("TSLA")["warnings"]), "it's only listed for the options")

    def test_a_split_that_has_started_isnt_due(self):
        self.list(OPTIONS, Happening.REVERSE_SPLIT, NIGHT - HOUR, 10.0)
        self.assertIn(f"A 1-for-10 reverse split on {OPTIONS} is under way", self.options()[0])

    def test_a_split_the_real_share_hasnt_caught_up_with(self):
        for time, stale in ((NIGHT - HOUR, True), (CLOSED_AT - HOUR, False)):
            self.list(PERP, Happening.SPLIT, time, 10.0, done=True)
            warnings = " ".join(self.t.price("TSLA")["warnings"])
            self.assertIn(f"{PERP} had a 10-for-1 split", warnings)
            self.assertIn("10 times out", warnings)
            self.assertEqual("the gap between them means nothing yet" in warnings, stale)

    def test_dividends(self):
        self.assertIn(f"dividends coming up on {OPTIONS}", self.options()[1], "an empty list proves nothing")
        self.list(OPTIONS, Happening.DIVIDEND, from_iso("2026-12-28T00:00:00Z"), 0.25, currency="USD")
        warnings, missing = self.options()
        self.assertIn(f"A dividend of 0.25 USD a share on {OPTIONS} is due at 2026-12-28", warnings)
        self.assertNotIn(f"dividends coming up on {OPTIONS}", missing)
        self.list(OPTIONS, Happening.DIVIDEND, NIGHT - HOUR, 0.25, done=True, currency="USD")
        self.assertNotIn("dividend of", self.options()[0], "it's already in the price")

    def test_says_when_the_list_cant_be_read(self):
        def broken(market):
            raise TerminalError("unreachable", "Couldn't reach bybit")
        self.venue.events = broken
        self.assertIn(f"splits and dividends on {OPTIONS}", self.options()[1])
        answer = self.t.price("TSLA")
        self.assertEqual(answer["markets"][0]["price"], 100.0, "a price is still a price")
        self.assertIn({"what": f"splits and dividends on {PERP}", "why": "Couldn't reach bybit"}, answer["missing"])

    def test_a_token_of_a_share_isnt_a_contract_so_its_not_asked_about(self):
        t = terminal(bybit=[market("bybit:spot/TSLAX", "stock:TSLA", "token", region="US")])
        t.sources["bybit"].prices = {"bybit:spot/TSLAX": 100.0}
        t.sources["bybit"].happened = {"bybit:spot/TSLAX": [Event(what=Happening.SPLIT, time=NIGHT, done=False, amount=4.0)]}
        self.assertNotIn("split", " ".join(t.price("TSLA")["warnings"]))

    def test_a_split_without_a_real_price_to_compare_says_nothing_about_a_gap(self):
        self.t.sources["alpaca"].down = True
        self.list(PERP, Happening.SPLIT, NIGHT - HOUR, 10.0, done=True)
        self.assertEqual(self.t.price("TSLA")["warnings"][0], f"{PERP} had a 10-for-1 split at 2026-12-22T07:22:00Z. "
                                                              "Any level noted before then is 10 times out.")

    def test_why_no_dividend_is_listed(self):
        missing = next(item for item in self.t.options("TSLA")["missing"] if "dividends coming up" in item["what"])
        self.assertIn("bybit lists none", missing["why"])

    def test_a_dividend_already_paid_leaves_no_empty_warning(self):
        before = self.t.price("TSLA")["warnings"]
        self.list(PERP, Happening.DIVIDEND, NIGHT - HOUR, 0.25, done=True, currency="USD")
        self.assertEqual(self.t.price("TSLA")["warnings"], before)

    def test_a_market_with_no_price_isnt_asked_about(self):
        self.t.catalog.markets()
        self.venue.down = True
        self.list(PERP, Happening.SPLIT, NIGHT - HOUR, 10.0, done=True)
        self.assertNotIn("split", " ".join(self.t.price("TSLA")["warnings"]))
