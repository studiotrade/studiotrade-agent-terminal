"""When a source can't be reached, nothing should look like it's fine or like it doesn't exist."""

import unittest

from agent_terminal.errors import TerminalError
from agent_terminal.model import Quote

from .fakes import NIGHT, market, one_market, terminal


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
        self.assertIn("We haven't seen it work since it failed at ", self.state(t)["problem"])
        t.sources["bybit"].down = False
        t.price("BTC")
        self.assertEqual((self.state(t)["ready"], "problem" in self.state(t)), (True, False))

    def test_past_prices_and_funding_show_its_working_again_too(self):
        for funding in (False, True):
            t = one_market()
            t.catalog.markets()
            t.note("bybit", TerminalError("unreachable", "Gone"))
            t.history("bybit:BTCUSDT", "1h", 2, funding)
            self.assertTrue(self.state(t)["ready"], funding)

    def test_status_tells_the_whole_story(self):
        t = one_market()
        venue, home = t.sources["bybit"], t.status()["data_folder"]
        venue.about = "An invented exchange"
        fresh = {"source": "bybit", "about": "An invented exchange", "ready": None}
        self.assertEqual(self.state(t), {
            **fresh, "note": "Nothing has been asked of it yet, so we don't know if it works."})
        t.price("BTC")
        t.clock.now += 60
        venue.down = True
        t.price("BTC")
        t.store.save("beat", {"time": t.now()})
        t.clock.now += 20
        failed = {"last_answer": "2026-12-22T08:22:00Z", "last_error": "Couldn't reach bybit",
                  "last_error_time": "2026-12-22T08:23:00Z"}
        why = "We haven't seen it work since it failed at 2026-12-22T08:23:00Z: Couldn't reach bybit"
        self.assertEqual(t.status(), {
            "time": "2026-12-22T08:23:20Z", "sources": [{**fresh, "ready": False, "problem": why, **failed}],
            "broken_sources": [], "data_folder": home,
            "background": {"checking": True, "active_watches": 0, "last_checked": "2026-12-22T08:23:00Z"},
            "us_stock_market": {"open": False, "trading": "overnight", "closed": "2026-12-21T21:00:00Z",
                                "opens": "2026-12-22T14:30:00Z"}})
        t.clock.now += 10
        self.assertFalse(t.status()["background"]["checking"], "it checks every few seconds, so by now it has stopped")

    def test_nothing_is_running_until_something_has_checked(self):
        self.assertEqual(one_market().status()["background"], {"checking": False, "active_watches": 0, "last_checked": None})

    def test_only_trouble_with_the_source_makes_it_look_broken(self):
        for code in ("bad_key", "refused", "source_error", "too_many_requests", "unreachable"):
            t = one_market()
            t.note("bybit", TerminalError(code, "Invented"))
            self.assertFalse(self.state(t)["ready"], code)

    def test_an_answer_it_cant_read_is_described_not_shown_raw(self):
        t = one_market()
        t.sources["bybit"].prices = {}
        self.assertEqual(t.price("BTC")["missing"][0]["why"], "It sent something unexpected (KeyError).")
        self.assertFalse(self.state(t)["ready"])

    def test_no_price_is_missing_and_never_zero(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")],
                     official=[market("official:US10Y", "yield:US10Y", kind="official", unit="percent")])
        for source, name in (("bybit", "BTC"), ("official", "US10Y")):
            t.sources[source].quote = lambda market: Quote(market=market.id, time=NIGHT)
            row = t.price(name)["missing"][0]
            self.assertIn("no price for this market right now", row["why"])
        self.assertEqual(t.quote(t.catalog.market("bybit:BTCUSDT")).code, "no_price")

    def test_what_was_last_seen_comes_with_its_time(self):
        t = one_market()
        t.price("BTC")
        t.clock.now += 60
        t.sources["bybit"].down = True
        answer = t.price("BTC")
        self.assertEqual((answer["asked"], answer["missing"]), ("2026-12-22T08:23:00Z", [
            {"what": "price on bybit:BTCUSDT", "why": "Couldn't reach bybit",
             "last_seen": {"price": 100.0, "time": "2026-12-22T08:22:00Z"}}]))

    def test_a_source_that_needs_a_key_says_so_everywhere(self):
        t = terminal(shares=(400.0, NIGHT, False), bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        needs = {"source": "alpaca", "problem": "Needs a key"}
        row = next(row for row in t.status()["sources"] if row["source"] == "alpaca")
        self.assertEqual(row, {**needs, "about": "", "ready": False})
        with self.assertRaises(TerminalError) as caught:
            t.price("NOPE")
        self.assertEqual(caught.exception.as_dict()["problems"], [needs])

    def test_every_answer_says_which_markets_it_couldnt_look_at(self):
        t = one_market()
        t.broken = [{"source": "mine", "file": "mine.py", "problem": "KeyError: 'mine'"}]
        answer = t.history("BTC", "1h", 1)
        self.assertEqual((answer["warnings"], answer["missing"]),
                         ([], [{"what": "markets on mine", "why": "KeyError: 'mine'"}]))
        self.assertEqual(t.find("BTC")["found"], [{"asset": "crypto:BTC", "example": "bybit:BTCUSDT", "markets": [
            {"market": "bybit:BTCUSDT", "kind": "perp", "unit": "USDT", "link": "ticker_only"}]}])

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
        self.assertIn("It may still exist, because we don't have the full list from: bybit", str(caught.exception))
        with self.assertRaises(TerminalError) as caught:
            one_market().price("NOPE")
        self.assertEqual(str(caught.exception), "No market found for 'NOPE'")


class OtherNames(unittest.TestCase):
    def test_a_name_comes_from_whichever_venue_has_one(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")],
                     other=[market("other:BTC", "crypto:BTC", name="Bitcoin")])
        self.assertEqual(t.find("BTC")["found"][0]["name"], "Bitcoin")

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
