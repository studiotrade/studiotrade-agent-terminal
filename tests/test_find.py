import unittest

from agent_terminal.errors import TerminalError

from .fakes import market, terminal


class Finding(unittest.TestCase):
    def setUp(self):
        self.t = terminal(bybit=[market("bybit:STXUSDT", "crypto:STX"),
                                 market("bybit:STXXUSDT", "stock:STX", name="Seagate Technology", region="US")])

    def test_asks_which_one_when_a_ticker_means_two_things(self):
        with self.assertRaises(TerminalError) as caught:
            self.t.catalog.resolve("STX")
        self.assertEqual(caught.exception.code, "which_one")
        self.assertEqual({c["asset"] for c in caught.exception.details["choices"]}, {"crypto:STX", "stock:STX"})

    def test_exact_names_and_company_names(self):
        for asked, asset in (("stock:STX", "stock:STX"), ("crypto:stx", "crypto:STX"), ("seagate", "stock:STX"),
                             ("bybit:STXUSDT", "crypto:STX")):
            self.assertEqual(self.t.catalog.resolve(asked)[0], asset, asked)

    def test_the_exact_name_wins(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC", name="Bitcoin"),
                            market("bybit:BCHUSDT", "crypto:BCH", name="Bitcoin Cash"),
                            market("bybit:WULFUSDT", "stock:WULF", words="bitcoin miner")])
        self.assertEqual([found["asset"] for found in t.find("bitcoin")["found"]], ["crypto:BTC"])
        self.assertEqual([found["asset"] for found in t.find("bitcoin miner")["found"]], ["stock:WULF"])

    def test_nothing_found(self):
        with self.assertRaises(TerminalError) as caught:
            self.t.catalog.resolve("NOPE")
        self.assertEqual(caught.exception.code, "not_found")
