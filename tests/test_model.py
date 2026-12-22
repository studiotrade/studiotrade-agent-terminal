import unittest

from agent_terminal.model import Kind, Quote

from .fakes import market


class Model(unittest.TestCase):
    def test_values_need_names_so_their_order_cant_matter(self):
        with self.assertRaises(TypeError):
            Quote("bybit:BTCUSDT", 0.0)

    def test_refuses_what_it_doesnt_know(self):
        self.assertIs(market("bybit:BTCUSDT", "crypto:BTC", kind="perp").kind, Kind.PERP)
        for wrong in ({"kind": "option"}, {"unit": "EUR"}, {"link": "probably"}):
            with self.assertRaises(ValueError, msg=wrong):
                market("bybit:BTCUSDT", "crypto:BTC", **wrong)
