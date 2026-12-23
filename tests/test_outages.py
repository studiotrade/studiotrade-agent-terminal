"""When a source can't be reached, nothing should look like it's fine or like it doesn't exist."""

import unittest

from agent_terminal.errors import TerminalError

from .fakes import market, one_market, terminal


class Outages(unittest.TestCase):
    def state(self, t):
        return next(row for row in t.status()["sources"] if row["source"] == "bybit")

    def test_status_says_what_failed_last_time_until_it_works_again(self):
        t = one_market()
        t.price("BTC")
        self.assertTrue(self.state(t)["ready"])
        t.sources["bybit"].down = True
        t.price("BTC")
        self.assertFalse(self.state(t)["ready"])
        self.assertIn("The last time it was asked, at ", self.state(t)["problem"])
        t.sources["bybit"].down = False
        t.price("BTC")
        self.assertEqual((self.state(t)["ready"], "problem" in self.state(t)), (True, False))

    def test_a_market_that_doesnt_exist_isnt_an_outage(self):
        t = one_market()
        t.note("bybit", TerminalError("not_found", "It answered 404."))
        self.assertTrue(self.state(t)["ready"])

    def test_not_found_says_who_didnt_answer(self):
        def fail():
            raise TerminalError("unreachable", "Couldn't reach it.")
        t = one_market()
        t.sources["bybit"].markets = fail
        with self.assertRaises(TerminalError) as caught:
            t.price("BTC")
        self.assertIn("It may still exist, because these didn't answer: bybit", str(caught.exception))
        with self.assertRaises(TerminalError) as caught:
            one_market().price("NOPE")
        self.assertEqual(str(caught.exception), "No market found for 'NOPE'")


class OtherNames(unittest.TestCase):
    def test_one_option_points_to_the_command_that_shows_it(self):
        for name, command in (("deribit:BTC-29JAN27-43000-P", "options BTC --expiry 2027-01-29 --around 43000"),
                              ("bybit:TSLA-8JAN27-382.5-P-USDT", "options TSLA --expiry 2027-01-08 --around 382.5"),
                              ("deribit:XRP_USDC-29JAN27-1d2-C", "options XRP --expiry 2027-01-29 --around 1.2")):
            with self.assertRaises(TerminalError) as caught:
                one_market().price(name)
            self.assertTrue(str(caught.exception).endswith(command), str(caught.exception))

    def test_a_dash_works_for_a_class_of_share(self):
        t = terminal(bybit=[market("bybit:BRKBUSDT", "stock:BRK.B")])
        self.assertEqual((t.catalog.resolve("BRK-B")[0], t.find("brk-b")["found"][0]["asset"]), ("stock:BRK.B",) * 2)
