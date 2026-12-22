import unittest
from datetime import datetime
from unittest import mock

from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import iso
from agent_terminal.sources.nyfed import API, Source
from tests.fakes import NIGHT, terminal


def rate(day, percent, **more):
    return {"effectiveDate": day, "percentRate": percent, **more}


def repo(day, amount, note=""):
    return {"operationDate": day, "totalAmtAccepted": amount, "note": note}


SITE = {
    "rates/unsecured/effr/search.json": {"refRates": [
        rate("2026-12-21", 4.14, targetRateFrom=4.0, targetRateTo=4.25),
        rate("2026-12-18", 4.13, targetRateFrom=4.25, targetRateTo=4.5)]},
    "rates/secured/sofr/search.json": {"refRates": [rate("2026-12-21", 4.17), rate("2026-12-18", 0)]},
    "rp/reverserepo/propositions/search.json": {"repo": {"operations": [
        repo("2026-12-22", 44_000_000, "This operation is a Small Value Exercise (SVE)."), repo("2026-12-22", 262_000_000),
        repo("2026-12-21", 296_000_000, None)]}},
}


class Site:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def __call__(self, url):
        assert url.startswith(API)
        path, query = url[len(API):].split("?")
        self.asked.append(query)
        return self.pages[path]


def source(pages=SITE):
    made = Source({}, Site(pages))
    made._today = lambda: datetime.fromtimestamp(NIGHT)
    return made


class NewYorkFed(unittest.TestCase):
    def setUp(self):
        blocked = mock.patch("agent_terminal.net._opener.open", side_effect=AssertionError("a test used the internet"))
        blocked.start()
        self.addCleanup(blocked.stop)
        self.t = terminal()
        self.t.sources["nyfed"] = source()

    def real(self, name):
        return self.t.price(name)["real"]

    def past(self, name, limit=2):
        return [(row["time"][:10], row["close"]) for row in self.t.history(name, limit=limit)["rows"]]

    def test_the_target_is_the_top_of_the_range_and_says_so(self):
        for name in ("fed", "FOMC", "rate:FED", "fed target rate"):
            self.assertEqual(self.real(name)["price"], 4.25)
        self.assertIn("The bottom is 4. ", self.real("fed")["note"])
        self.assertEqual(self.past("fed"), [("2026-12-18", 4.5), ("2026-12-21", 4.25)])

    def test_overnight_rates_are_known_at_the_end_of_the_day_they_cover(self):
        self.assertEqual([self.real(name)["price"] for name in ("effr", "fed funds rate", "sofr")], [4.14, 4.14, 4.17])
        self.assertEqual(self.real("sofr")["time"], "2026-12-21T22:00:00Z")

    def test_a_rate_of_zero_is_a_rate(self):
        self.assertEqual(self.past("sofr"), [("2026-12-18", 0.0), ("2026-12-21", 4.17)])

    def test_a_practice_run_isnt_the_real_reverse_repo(self):
        row = self.real("reverse repo")
        self.assertEqual((row["price"], row["unit"], row["time"]), (262_000_000, "USD", "2026-12-22T18:15:00Z"))
        self.assertIn("amount of money", row["note"])
        self.assertEqual(self.past("rrp"), [("2026-12-21", 296_000_000), ("2026-12-22", 262_000_000)])

    def test_it_asks_far_enough_back_to_cover_weekends_and_holidays(self):
        made = source()
        made.history(made.markets()[0], "1d", 20)
        self.assertEqual(made.fetch.asked, ["startDate=2026-11-12"])

    def test_it_only_gives_the_days_asked_for(self):
        self.assertEqual(self.past("effr", 1), [("2026-12-21", 4.14)])

    def test_nothing_recent_is_an_error(self):
        made = source({"rates/secured/sofr/search.json": {"refRates": []}})
        with self.assertRaisesRegex(TerminalError, "nothing recent"):
            made.quote(next(market for market in made.markets() if market.symbol == "SOFR"))

    def test_you_cant_trade_or_watch_it_and_its_only_daily(self):
        for ask in (lambda: self.t.book("sofr"), lambda: watch.add(self.t, "sofr", 9, None),
                    lambda: self.t.history("sofr", "1h")):
            with self.assertRaises(TerminalError):
                ask()

    def test_the_time_is_right_in_summer_too(self):
        made = source({"rates/secured/sofr/search.json": {"refRates": [rate("2026-07-01", 4.4)]}})
        quote = made.quote(next(market for market in made.markets() if market.symbol == "SOFR"))
        self.assertEqual(iso(quote.time), "2026-07-01T21:00:00Z")
