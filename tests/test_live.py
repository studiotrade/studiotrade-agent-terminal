"""The live check has to catch real mistakes and stay quiet about timing, so it's tried on invented options first."""

import unittest
from dataclasses import replace
from unittest import mock

from agent_terminal.greeks import greeks, price
from agent_terminal.model import Chain, Option, Side

from . import live
from .fakes import NIGHT, TERMS, market, terminal

EXPIRY = NIGHT + 7 * 86400
STRIKES = (80, 90, 100, 110, 120)
ASSET = 97.0


def quoted(side, strike, asset=ASSET, in_coin=False):
    """An option priced when the asset was at `asset`."""
    mark = price(side, asset, strike, EXPIRY - NIGHT, 0.6)
    return Option(market=f"other:{strike}-{side}", side=side, strike=strike, expiry=EXPIRY, forward=asset, mark=mark,
                  coin_mark=mark / asset if in_coin else None, iv=0.6)


class LiveCheck(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(live, "SECONDS_BETWEEN_LOOKS", 0))

    def problems(self, chain, later=None, venue="other"):
        """What it reports when the venue gives `chain` first and `later` after that."""
        answers = iter([chain] * (live.LOOKS - 1) + [later or chain])
        listed = market(f"{venue}:options/BTC", "crypto:BTC", "options")
        t = terminal(**{venue: [listed]})
        t.sources[venue].options = lambda asked: Chain(time=NIGHT, index=100.0, terms=TERMS, options=next(answers))
        return " ".join(live.options(t, listed))

    def chain(self, **more):
        return [quoted(side, strike, **more) for strike in STRIKES for side in Side]

    def test_good_prices_are_fine_in_dollars_or_in_the_coin(self):
        for in_coin in (False, True):
            self.assertEqual(self.problems(self.chain(in_coin=in_coin)), "")

    def test_an_asset_price_from_a_moment_later_isnt_a_mistake(self):
        for in_coin in (False, True):
            late = [replace(option, forward=ASSET * 1.003, mark=option.mark * (1.003 if in_coin else 1))
                    for option in self.chain(in_coin=in_coin)]
            self.assertEqual(self.problems(late), "")

    def test_options_repriced_a_moment_apart_arent_a_mistake(self):
        chain = self.chain()
        for number, strike in ((0, 80), (1, 80)):
            chain[number] = replace(quoted(chain[number].side, strike, asset=ASSET * 1.0004), forward=ASSET)
        self.assertEqual(self.problems(chain), "")

    def test_an_option_that_barely_moves_with_the_asset_gets_no_slack(self):
        chain = self.chain()
        chain[1] = replace(chain[1], mark=chain[1].mark + 0.005)
        self.assertIn("1 of 10 don't match", self.problems(chain))

    def test_a_mismatch_has_to_be_there_every_time(self):
        chain = self.chain()
        chain[4] = replace(chain[4], mark=chain[4].mark + 1)
        self.assertEqual(self.problems(chain, later=self.chain()), "")
        elsewhere = [replace(option, forward=ASSET * 1.01) for option in self.chain()]
        self.assertEqual(self.problems(elsewhere, later=self.chain()), "")

    def test_it_never_forgives_more_than_a_twentieth_of_a_percent(self):
        self.assertLessEqual(live.ROUNDING_PCT + live.MOVES_BETWEEN_UPDATES_PCT, 0.05)
        for number in range(len(STRIKES) * 2):
            chain = self.chain()
            chain[number] = replace(chain[number], mark=chain[number].mark + 0.0006 * max(ASSET, chain[number].strike))
            self.assertIn(f"1 of 10 don't match their own volatility, such as {chain[number].market}",
                          self.problems(chain))

    def test_one_wild_price_doesnt_make_the_rest_look_wrong(self):
        chain = self.chain()
        chain[0] = replace(chain[0], mark=chain[0].mark + 5)
        self.assertIn("1 of 10 don't match", self.problems(chain))

    def test_one_wrong_volatility_is_caught(self):
        chain = self.chain()
        chain[4] = replace(chain[4], iv=0.61)
        self.assertIn("1 of 10 don't match", self.problems(chain))

    def test_the_wrong_asset_price_is_caught(self):
        wrong = [replace(option, forward=ASSET * 1.01) for option in self.chain()]
        self.assertIn("10 of 10 are priced over 0.3% away", self.problems(wrong))

    def test_greeks_that_arent_the_venues_are_caught_if_they_stay_that_way(self):
        def sent(chain, times=1.0):
            return [replace(option, market=option.market.replace("other", "bybit"),
                            **{name: value * times for name, value in
                               greeks(option.side, ASSET, option.strike, EXPIRY - NIGHT, 0.6).items() if name != "gamma"})
                    for option in chain]
        right, wrong = sent(self.chain()), sent(self.chain(), 1.05)
        self.assertEqual(self.problems(right, venue="bybit"), "")
        self.assertIn("have a different delta from the venue's", self.problems(wrong, venue="bybit"))
        self.assertEqual(self.problems(wrong, later=right, venue="bybit"), "")

    def test_an_expiry_it_cant_check_is_a_problem_and_not_a_pass(self):
        for chain in ([quoted(Side.CALL, strike) for strike in STRIKES],
                      [quoted(Side.CALL, 100), replace(quoted(Side.PUT, 100), mark=0)]):
            self.assertIn("can't be checked", self.problems(chain))
