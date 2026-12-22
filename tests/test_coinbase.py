"""Samples are invented, but shaped like the real thing."""

import unittest
from unittest import mock

from agent_terminal.model import Candle
from agent_terminal.sources import coinbase


class Coinbase(unittest.TestCase):
    def test_history_is_put_in_order(self):
        rows = [[120, 1, 4, 2, 3, 9], [60, 1, 5, 2, 3, 9]]  # time, low, high, open, close, volume; newest first
        source = coinbase.Source({}, lambda url: rows)
        self.assertEqual(source.history(mock.Mock(symbol="BTC-USD"), "1m", 5)[0],
                         Candle(time=60, open=2, high=5, low=1, close=3, volume=9))
