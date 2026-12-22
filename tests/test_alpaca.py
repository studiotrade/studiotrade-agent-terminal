import os
import unittest
from unittest import mock

from agent_terminal.errors import TerminalError
from agent_terminal.sources import alpaca


class Alpaca(unittest.TestCase):
    def test_refuses_a_key_that_can_trade_real_money(self):
        with mock.patch.dict(os.environ, {"ALPACA_KEY": "", "ALPACA_SECRET": ""}):
            fetch = mock.Mock()
            source = alpaca.Source({"key": "AKEXAMPLE", "secret": "invented"}, fetch)
            self.assertIn("refused", source.problem())
            with self.assertRaises(TerminalError):
                source._get("TSLA/snapshot")
            fetch.assert_not_called()
            self.assertIsNone(alpaca.Source({"key": "PKEXAMPLE", "secret": "invented"}).problem())
