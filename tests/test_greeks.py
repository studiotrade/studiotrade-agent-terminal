import unittest

from agent_terminal.greeks import YEAR, greeks, price, volatility
from agent_terminal.model import Side


class Greeks(unittest.TestCase):
    def test_a_known_answer(self):
        """A year to go, at the money, 20% volatility: a standard example."""
        self.assertAlmostEqual(price(Side.CALL, 100, 100, YEAR, 0.2), 7.9656, 4)
        found = greeks(Side.CALL, 100, 100, YEAR, 0.2)
        for name, expected in {"delta": 0.53983, "gamma": 0.019848, "vega_per_iv_point": 0.39695,
                               "theta_per_day": -0.010875}.items():
            self.assertAlmostEqual(found[name], expected, 5, name)

    def test_the_greeks_are_how_much_the_price_moves(self):
        for side in Side:
            for strike in (80, 100, 130):
                def at(forward=100.0, days=30.0, iv=0.6, side=side, strike=strike):
                    return price(side, forward, strike, days * 86400, iv)
                found = greeks(side, 100, strike, 30 * 86400, 0.6)
                with self.subTest(side=side, strike=strike):
                    self.assertAlmostEqual(found["delta"], (at(forward=100.01) - at(forward=99.99)) / 0.02, 4)
                    self.assertAlmostEqual(found["gamma"], (at(forward=100.1) - 2 * at() + at(forward=99.9)) / 0.01, 4)
                    self.assertAlmostEqual(found["vega_per_iv_point"], (at(iv=0.605) - at(iv=0.595)), 4)
                    self.assertAlmostEqual(found["theta_per_day"], (at(days=29.99) - at(days=30.01)) / 0.02, 4)

    def test_theta_on_the_last_day_is_only_the_time_left(self):
        whole, half = (greeks(Side.CALL, 100, 100, seconds, 0.6)["theta_per_day"] for seconds in (86400, 43200))
        self.assertAlmostEqual(half, whole * 2 ** 0.5 / 2, 4)

    def test_volatility_undoes_the_price(self):
        for side in Side:
            for iv in (0.05, 0.6, 3.0):
                self.assertAlmostEqual(volatility(side, 100, 105, YEAR / 12, price(side, 100, 105, YEAR / 12, iv)), iv, 4)

    def test_no_volatility_explains_a_price_below_what_its_already_worth(self):
        self.assertIsNone(volatility(Side.CALL, 100, 50, YEAR, 49.9))
        self.assertIsNone(volatility(Side.PUT, 100, 50, YEAR, 0.0))

    def test_theta_before_the_last_day_is_for_a_whole_day(self):
        """With a day and a half left it's still a day's worth: price * volatility / (2 * sqrt(time)) / 365 at the money."""
        self.assertAlmostEqual(greeks(Side.CALL, 100, 100, 129600, 0.6)["theta_per_day"], -0.5114, 4)

    def test_very_calm_and_very_wild_options_have_a_volatility(self):
        day = YEAR / 365
        for iv in (0.002, 15.0):
            self.assertAlmostEqual(volatility(Side.CALL, 100, 100, day, price(Side.CALL, 100, 100, day, iv)), iv, 3)
