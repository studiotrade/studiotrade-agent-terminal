import unittest
from dataclasses import asdict, replace

from agent_terminal.errors import TerminalError
from agent_terminal.model import Chain, Option, Side, from_iso

from .fakes import MIDDAY, NIGHT, TERMS, market, terminal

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

    def test_a_gap_of_fifteen_percent_is_wide(self):
        self.list([contract("put", 100.0, -0.5, 0.6, bid=1.0, ask=1.162)])
        self.assertIn("is typically 15% of the option's price", self.t.options("BTC", expiry="2026-12-25")["warnings"][0])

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

    def test_the_whole_answer_for_every_expiry(self):
        self.list([contract("put", 90.0, -0.24, 0.8, volume_24h=3.0), contract("put", 100.0, -0.48, 0.61),
                   contract("call", 100.0, 0.52, 0.6, volume_24h=4.0), contract("call", 110.0, 0.26, 0.5)])
        self.venue.ages = {"bybit:options/BTC": 12.34}
        self.assertEqual(self.t.options("BTC"), {
            "asked": "2026-12-22T08:22:00Z", "asset": "crypto:BTC", "options": [{
                "market": "bybit:options/BTC", "unit": "USDT", "terms": asdict(TERMS), "time": "2026-12-22T08:21:47Z",
                "age_seconds": 12.3, "index": 100.0, "expiries": [{
                    "expiry": "2026-12-25T08:00:00Z", "days": 2.98, "forward": 101.0, "atm_strike": 100.0, "atm_iv": 0.6,
                    "atm_straddle_pct_of_index": 2.02, "put_minus_call_iv_at_25_delta": 0.3, "strikes": 3,
                    "open_interest": 8.0, "volume_24h": 7.0}]}],
            "warnings": [], "missing": []})

    def test_the_whole_answer_for_one_expiry(self):
        full = Option(market="bybit:C", side=Side.CALL, strike=100.0, expiry=CHRISTMAS, forward=101.0, bid=1.0, ask=1.02,
                      bid_size=3.0, ask_size=4.0, mark=1.01, coin_bid=0.01, coin_ask=0.0102, coin_mark=0.0101, iv=0.6,
                      bid_iv=0.59, ask_iv=0.61, delta=0.52, gamma=0.07, vega_per_iv_point=0.08, theta_per_day=-0.09,
                      open_interest=2.0, volume_24h=5.0)
        self.list([full, contract("put", 90.0, -0.05, 0.9)])
        row = self.t.options("BTC", expiry="2026-12-25", strikes=1)["options"][0]
        self.assertEqual((row["expiry"], row["strikes"], row["strikes_left_out"]), ("2026-12-25T08:00:00Z", 2, 1))
        self.assertEqual(row["chain"], [{"strike": 100.0, "call": {
            "market": "bybit:C", "coin_bid": 0.01, "coin_ask": 0.0102, "coin_mark": 0.0101, "bid": 1.0, "ask": 1.02,
            "mark": 1.01, "iv": 0.6, "bid_iv": 0.59, "ask_iv": 0.61, "delta": 0.52, "gamma": 0.07, "vega_per_iv_point": 0.08,
            "theta_per_day": -0.09, "bid_size": 3.0, "ask_size": 4.0, "open_interest": 2.0, "volume_24h": 5.0}}])
        row = self.t.options("BTC", expiry="2026-12-25")["options"][0]
        self.assertNotIn("strikes_left_out", row)
        self.assertIsNone(row["chain"][0]["put"]["gamma"])

    def test_at_the_money_is_the_nearest_strike_with_both_sides(self):
        self.list([contract(side, strike, None, iv) for strike, iv in ((80.0, 0.9), (100.0, 0.6), (130.0, 0.7))
                   for side in ("put", "call")] + [contract("call", 101.0, None, 0.1)])
        row = self.t.options("BTC")["options"][0]["expiries"][0]
        self.assertEqual((row["atm_strike"], row["atm_iv"]), (100.0, 0.6))

    def test_no_straddle_without_every_number_it_needs(self):
        call, put = contract("call", 100.0, 0.5, 0.6), contract("put", 100.0, -0.5, 0.6)
        for index, pair in ((None, [call, put]), (100.0, [replace(call, mark=None), put]),
                            (100.0, [call, replace(put, mark=None)])):
            self.venue.options = lambda market, index=index, pair=pair: Chain(
                time=NIGHT, index=index, terms=TERMS, options=pair)
            row = self.t.options("BTC")["options"][0]
            self.assertEqual(row["index"], index)
            self.assertNotIn("atm_straddle_pct_of_index", row["expiries"][0])
            self.assertEqual(row["expiries"][0]["atm_iv"], 0.6)

    def test_the_skew_is_between_the_options_nearest_a_quarter_delta(self):
        def skew(*contracts):
            self.list(list(contracts))
            return self.t.options("BTC")["options"][0]["expiries"][0].get("put_minus_call_iv_at_25_delta")

        put, call = contract("put", 90.0, -0.24, 0.8), contract("call", 110.0, 0.26, 0.5)
        self.assertEqual(skew(contract("put", 70.0, -0.05, 2.0), contract("call", 140.0, 0.04, 3.0), put, call,
                              contract("put", 91.0, None, 4.0), contract("put", 92.0, -0.25, None)), 0.3)
        self.assertEqual(skew(replace(put, delta=-0.15), call), 0.3)
        self.assertIsNone(skew(replace(put, delta=-0.4), call))
        self.assertIsNone(skew(put, replace(call, delta=0.4)))

    def test_how_many_strikes_you_can_ask_for(self):
        for count in (1, 500):
            self.assertEqual(len(self.t.options("BTC", strikes=count)["options"]), 1)
        for count in (0, 501):
            with self.assertRaises(TerminalError) as caught:
                self.t.options("BTC", strikes=count)
            self.assertEqual((caught.exception.code, str(caught.exception)),
                             ("bad_strikes", "Ask for between 1 and 500 strikes"))

    def test_nothing_listed_isnt_the_same_as_nothing_on_that_day(self):
        self.t = terminal(bybit=[market("bybit:options/BTC", "crypto:BTC", "options")],
                          other=[market("other:options/BTC", "crypto:BTC", "options")])
        self.t.sources["bybit"].contracts = {"bybit:options/BTC": [contract("put", 100.0, -0.5, 0.6, bid_size=1.0)]}
        for listed, why in (([contract("put", 100.0, -0.5, 0.6, JANUARY)], "None for this expiry"),
                            ([contract("put", 100.0, -0.5, 0.6, NIGHT)], "None listed")):
            self.t.sources["other"].contracts = {"other:options/BTC": listed}
            self.assertEqual(self.t.options("BTC", expiry="2026-12-25")["missing"],
                             [{"what": "options on other:options/BTC", "why": why}])

    def test_a_venue_whose_clock_runs_fast_isnt_from_the_future(self):
        self.venue.ages = {"bybit:options/BTC": -5}
        self.assertEqual(self.t.options("BTC")["options"][0]["age_seconds"], 0)

    def test_expiries_are_in_order(self):
        months = [f"2027-0{month}-26" for month in (7, 3, 5, 1, 6, 2, 4)]
        self.list([contract("put", 100.0, -0.5, 0.6, from_iso(f"{day}T08:00:00Z")) for day in months])
        self.assertEqual([row["expiry"][:10] for row in self.t.options("BTC")["options"][0]["expiries"]], sorted(months))
        with self.assertRaises(TerminalError) as caught:
            self.t.options("BTC", expiry="2026-12-26")
        self.assertEqual(caught.exception.details["choices"], sorted(months))

    def test_one_side_of_the_sizes_is_enough(self):
        for size in ("bid_size", "ask_size"):
            self.list([contract("put", 100.0, -0.5, 0.6, **{size: 3.0}), contract("call", 100.0, 0.5, 0.6)])
            self.assertEqual(self.t.options("BTC", expiry="2026-12-25")["missing"], [])
        self.list([contract("put", 100.0, -0.5, 0.6)])
        self.assertEqual(self.t.options("BTC", expiry="2026-12-25")["missing"],
                         [{"what": "how many contracts are on offer at each price on bybit:options/BTC",
                           "why": "bybit leaves that out of its full list"}])

    def test_warnings_are_only_for_what_is_wrong(self):
        fine = contract("put", 100.0, -0.5, 0.6), contract("call", 100.0, 0.5, 0.6)
        nobody = "1 of the 1 contracts shown on bybit:options/BTC have no buyers or no sellers right now."
        for contracts, warnings in ((fine, []), ([replace(fine[0], ask=None)], [nobody]),
                                    ([replace(fine[0], bid=None)], [nobody])):
            self.list(list(contracts))
            self.assertEqual(self.t.options("BTC", expiry="2026-12-25")["warnings"], warnings)

    def test_a_venue_that_answers_again_isnt_still_called_broken(self):
        self.t.catalog.markets()
        for down in (True, False):
            self.venue.down = down
            self.t.options("BTC")
            self.assertEqual(self.t.status()["sources"][0]["ready"], not down)


class OptionsOnShares(unittest.TestCase):
    def ask(self, now):
        t = terminal(now, bybit=[market("bybit:options/TSLA", "stock:TSLA", "options", region="US")],
                     other=[market("other:options/TSLA", "stock:TSLA", "options")])
        for name in ("bybit", "other"):
            t.sources[name].contracts = {f"{name}:options/TSLA": [contract("put", 100.0, -0.5, 0.6)]}
        return t.options("TSLA")["warnings"]

    def test_says_when_the_share_itself_isnt_trading(self):
        self.assertEqual(self.ask(MIDDAY), [])
        self.assertEqual(self.ask(NIGHT), [
            "Regular US trading is closed, but overnight trading is on, so some real shares are moving. "
            "Regular trading opens at 2026-12-22T14:30:00Z."])
