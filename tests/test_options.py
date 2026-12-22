import unittest
from dataclasses import asdict

from agent_terminal.errors import TerminalError
from agent_terminal.model import Option, Side, from_iso

from .fakes import NIGHT, TERMS, market, terminal

CHRISTMAS, JANUARY = from_iso("2026-12-25T08:00:00Z"), from_iso("2027-01-29T08:00:00Z")


def contract(side, strike, delta, iv, expiry=CHRISTMAS, bid=1.0, ask=1.02, **more):
    return Option(market=f"bybit:{strike}{side}", side=Side(side), strike=strike, expiry=expiry, forward=101.0,
                  bid=bid, ask=ask, mark=1.01, iv=iv, delta=delta, open_interest=2.0, **more)


class Options(unittest.TestCase):
    def setUp(self):
        self.t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC"),
                                 market("bybit:options/BTC", "crypto:BTC", "options")])
        self.venue = self.t.sources["bybit"]
        self.venue.prices = {"bybit:BTCUSDT": 100.0}
        self.list([contract("put", 90.0, -0.24, 0.8), contract("put", 100.0, -0.48, 0.6), contract("call", 100.0, 0.52, 0.6),
                   contract("call", 110.0, 0.26, 0.5), contract("put", 100.0, -0.5, 0.7, JANUARY),
                   contract("call", 120.0, 0.05, 0.4, JANUARY),
                   contract("call", 100.0, 0.5, 0.7, expiry=NIGHT - 1)])

    def list(self, contracts):
        self.venue.contracts = {"bybit:options/BTC": contracts}

    def test_every_expiry_at_a_glance(self):
        first, second = self.t.options("BTC")["options"][0]["expiries"]
        self.assertEqual((first["expiry"], first["days"], first["strikes"], first["open_interest"]),
                         ("2026-12-25T08:00:00Z", 2.98, 3, 8.0))
        self.assertEqual((first["atm_strike"], first["atm_iv"], first["atm_straddle_pct_of_index"],
                          first["put_minus_call_iv_at_25_delta"]),
                         (100.0, 0.6, 2.02, 0.3))
        self.assertNotIn("atm_strike", second, "no strike has both a call and a put")
        self.assertNotIn("put_minus_call_iv_at_25_delta", second, "nothing is near a delta of 0.25")

    def test_every_answer_says_what_a_contract_is(self):
        for expiry in (None, "2026-12-25"):
            self.assertEqual(self.t.options("BTC", expiry=expiry)["options"][0]["terms"], asdict(TERMS))

    def test_unknown_open_interest_stays_unknown(self):
        self.list([contract("put", 100.0, -0.5, 0.6)])
        self.venue.contracts["bybit:options/BTC"][0].open_interest = None
        row = self.t.options("BTC")["options"][0]["expiries"][0]
        self.assertEqual((row["open_interest"], row["volume_24h"]), (None, None))

    def test_one_expiry_shows_the_nearest_strikes_and_counts_the_rest(self):
        row = self.t.options("BTC", expiry="2026-12-25", strikes=1)["options"][0]
        self.assertEqual([strike["strike"] for strike in row["chain"]], [100.0])
        self.assertEqual((set(row["chain"][0]) - {"strike"}, row["strikes_left_out"]), ({"call", "put"}, 2))
        row = self.t.options("BTC", expiry="2026-12-25", strikes=1, around=92.0)["options"][0]
        self.assertEqual([strike["strike"] for strike in row["chain"]], [90.0])

    def test_says_when_a_venue_leaves_out_the_sizes(self):
        missing = self.t.options("BTC", expiry="2026-12-25")["missing"]
        self.assertEqual([item["why"] for item in missing], ["bybit leaves that out of its full list"])
        self.list([contract("put", 100.0, -0.5, 0.6, bid_size=3.0)])
        self.assertEqual(self.t.options("BTC", expiry="2026-12-25")["missing"], [])

    def test_a_wrong_expiry_gets_the_real_ones(self):
        with self.assertRaises(TerminalError) as caught:
            self.t.options("BTC", expiry="2026-12-26")
        self.assertEqual((caught.exception.code, caught.exception.details["choices"]),
                         ("which_expiry", ["2026-12-25", "2027-01-29"]))

    def test_says_when_its_hard_to_trade(self):
        self.list([contract("put", 100.0, -0.5, 0.6, bid=None), contract("call", 100.0, 0.5, 0.6, bid=1.0, ask=1.5)])
        warnings = " ".join(self.t.options("BTC", expiry="2026-12-25")["warnings"])
        self.assertIn("1 of the 2 contracts", warnings)
        self.assertIn("typically 40%", warnings)

    def test_old_and_unreachable(self):
        self.venue.ages = {"bybit:options/BTC": 600}
        self.assertEqual(self.t.options("BTC")["warnings"], ["bybit:options/BTC is old: 10 minutes"])
        self.venue.down = True
        self.assertEqual(self.t.options("BTC", expiry="2026-12-25")["missing"],
                         [{"what": "options on bybit:options/BTC", "why": "Couldn't reach bybit"}])

    def test_options_never_mix_with_prices(self):
        self.assertEqual([row["market"] for row in self.t.price("BTC")["markets"]], ["bybit:BTCUSDT"])
        with self.assertRaises(TerminalError) as caught:
            self.t.price("bybit:options/BTC")
        self.assertEqual(caught.exception.code, "use_options")

    def test_no_options_says_what_has_them(self):
        t = terminal(bybit=[market("bybit:XAUUSDT", "commodity:GOLD"), market("bybit:options/BTC", "crypto:BTC", "options")])
        with self.assertRaises(TerminalError) as caught:
            t.options("commodity:GOLD")
        self.assertEqual((caught.exception.code, caught.exception.details["choices"]), ("no_options", ["crypto:BTC"]))
