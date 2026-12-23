import unittest

from agent_terminal.errors import TerminalError

from .fakes import NIGHT, market, terminal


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

    def test_the_volatility_index_goes_by_its_short_name(self):
        t = terminal(other=[market("other:B", "index:BTCDVOL", "index"), market("other:E", "index:ETHDVOL", "index")])
        self.assertEqual([t.catalog.resolve(asked)[0] for asked in ("DVOL", "ethdvol")], ["index:BTCDVOL", "index:ETHDVOL"])

    def test_a_market_nobody_explains_doesnt_make_a_ticker_unclear(self):
        t = terminal(bybit=[market("bybit:SOXLUSDT", "stock:SOXL", region="US")],
                     other=[market("other:io:SOXL", "other:SOXL"), market("other:io:OAI", "other:OAI")])
        for asked, asset in (("SOXL", "stock:SOXL"), ("other:SOXL", "other:SOXL"), ("OAI", "other:OAI")):
            self.assertEqual(t.catalog.resolve(asked)[0], asset, asked)
        self.assertEqual({found["asset"] for found in t.find("SOXL")["found"]}, {"stock:SOXL", "other:SOXL"})

    def test_brackets_in_a_name_dont_hide_it(self):
        t = terminal(bybit=[market("bybit:GOOGUSDT", "stock:GOOG", name="Alphabet: (Class C) <GOOG>", region="US")])
        self.assertEqual([t.catalog.resolve(asked)[0] for asked in ("alphabet", "Alphabet Class C")], ["stock:GOOG"] * 2)
        self.assertEqual([found["asset"] for found in t.find("class")["found"]], ["stock:GOOG"])
        self.assertEqual(t.find("???")["found"], [])

    def test_nothing_found(self):
        with self.assertRaises(TerminalError) as caught:
            self.t.catalog.resolve("NOPE")
        self.assertEqual(caught.exception.code, "not_found")

    def test_a_name_that_is_only_mentioned_isnt_an_answer(self):
        t = terminal(bybit=[
            market("bybit:UVXYUSDT", "stock:UVXY", name="ProShares Ultra VIX Short-Term Futures ETF", region="US"),
            market("bybit:SPXUSDT", "crypto:SPX", name="SPX6900"), market("bybit:US500USDT", "index:SP500"),
            market("bybit:CORNUSDT", "crypto:CORN"), market("bybit:ETHUSDT", "crypto:ETH", name="Ethereum"),
            market("bybit:ETHFIUSDT", "crypto:ETHFI", name="ether.fi"),
            market("bybit:MUUSDT", "stock:MU", name="Micron Technology"),
            market("bybit:MUUUSDT", "stock:MUU", name="Direxion Daily Micron Bull 2X")])
        for asked, choices, says in (("VIX", ["stock:UVXY"], "isn't the name of anything"),
                                     ("SPX", ["crypto:SPX", "index:SP500"], "more than one thing"),
                                     ("corn", ["crypto:CORN"], "isn't the name of anything"),
                                     ("ether", ["crypto:ETH", "crypto:ETHFI"], "isn't the name of anything")):
            with self.subTest(asked), self.assertRaises(TerminalError) as caught:
                t.catalog.resolve(asked)
            self.assertEqual(sorted(c["asset"] for c in caught.exception.details["choices"]), choices)
            self.assertIn(says, str(caught.exception))
        self.assertIn("only mention it", t.find("VIX")["warnings"][0])
        self.assertEqual(t.find("micron")["warnings"], [])
        for asked, asset in (("micron", "stock:MU"), ("crypto:corn", "crypto:CORN"), ("CORNUSDT", "crypto:CORN"),
                             ("S&P 500", "index:SP500"), ("UVXY", "stock:UVXY")):
            self.assertEqual(t.catalog.resolve(asked)[0], asset, asked)


class SharesNobodyLists(unittest.TestCase):
    """HYG trades in New York and nowhere else here. TYPO doesn't trade at all."""

    def setUp(self):
        self.t = terminal(shares=(76.1, NIGHT), bybit=[
            market("bybit:TSLAUSDT", "stock:TSLA", name="Tesla Inc", region="US"), market("bybit:CATUSDT", "crypto:CAT"),
            market("bybit:UVXYUSDT", "stock:UVXY", name="ProShares Ultra VIX Short-Term Futures ETF", region="US")])

    def refused(self, asked):
        with self.assertRaises(TerminalError) as caught:
            self.t.catalog.resolve(asked)
        return caught.exception.code

    def test_any_us_share_has_a_price(self):
        for asked in ("HYG", "hyg", "stock:HYG", "alpaca:HYG", "BRK.B"):
            answer = self.t.price(asked)
            self.assertEqual((answer["real"]["price"], answer["markets"]), (76.1, []), asked)
        self.assertEqual([m["market"] for m in self.t.find("HYG")["found"][0]["markets"]], ["alpaca:HYG"])

    def test_a_typo_isnt_a_share(self):
        for asked in ("TYPO", "stock:TYPO", "nosuchticker", "crypto:HYG"):
            self.assertEqual(self.refused(asked), "not_found", asked)
        self.assertEqual(self.t.find("TYPO")["found"], [])

    def test_what_is_listed_comes_first(self):
        self.assertEqual(self.t.catalog.resolve("CAT")[0], "crypto:CAT")
        self.assertEqual(self.refused("VIX"), "which_one")

    def test_an_outage_isnt_called_a_typo(self):
        self.t.sources["alpaca"].down = True
        self.assertEqual(self.refused("HYG"), "unreachable")

    def test_without_a_key_it_isnt_asked(self):
        self.t.sources["alpaca"].key = False
        self.assertEqual(self.refused("HYG"), "not_found")
