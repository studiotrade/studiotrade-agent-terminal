import unittest
from datetime import date, datetime, timedelta
from itertools import pairwise
from unittest import mock

from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.hours import NEW_YORK
from agent_terminal.model import Market, Quote, from_iso, iso
from agent_terminal.sources import nyfed
from agent_terminal.sources.nyfed import API, Source
from tests.fakes import terminal

AFTERNOON = from_iso("2026-12-22T19:00:00Z")
NO_EFFR = {
    2022: "01-17 02-21 05-30 06-20 07-04 09-05 10-10 11-11 11-24 12-26",
    2023: "01-02 01-16 02-20 05-29 06-19 07-04 09-04 10-09 11-23 12-25",
    2024: "01-01 01-15 02-19 05-27 06-19 07-04 09-02 10-14 11-11 11-28 12-25",
    2025: "01-01 01-20 02-17 05-26 06-19 07-04 09-01 10-13 11-11 11-27 12-25",
    2026: "01-01 01-19 02-16 05-25 06-19 09-07 10-12 11-11 11-26",
}
NO_SOFR = {
    2022: "01-17 02-21 04-15 05-30 06-20 07-04 09-05 10-10 11-11 11-24 12-26",
    2023: "01-02 01-16 02-20 04-07 05-29 06-19 07-04 09-04 10-09 11-23 12-25",
    2024: "01-01 01-15 02-19 03-29 05-27 06-19 07-04 09-02 10-14 11-11 11-28 12-25",
    2025: "01-01 01-20 02-17 04-18 05-26 06-19 07-04 09-01 10-13 11-11 11-27 12-25",
    2026: "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 10-12 11-11 11-26",
}
FIRST_DAY, LAST_DAY = date(2022, 1, 3), date(2026, 12, 21)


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


def source(pages=SITE, now=AFTERNOON):
    made = Source({}, Site(pages))
    made._today = lambda: datetime.fromtimestamp(now, NEW_YORK)
    return made


def comes_out(name, day, now=AFTERNOON):
    """When we say the figure for a day came out, if it's the newest there is."""
    rates = {"refRates": [rate(day, 4.0, targetRateFrom=4.0, targetRateTo=4.25)]}
    made = source({"rates/unsecured/effr/search.json": rates, "rates/secured/sofr/search.json": rates}, now)
    return iso(made.quote(next(market for market in made.markets() if market.symbol == name)).time)


class NewYorkFed(unittest.TestCase):
    def setUp(self):
        blocked = mock.patch("agent_terminal.net._opener.open", side_effect=AssertionError("a test used the internet"))
        blocked.start()
        self.addCleanup(blocked.stop)
        self.t = terminal(AFTERNOON)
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

    def test_overnight_rates_come_out_the_next_morning(self):
        self.assertEqual([self.real(name)["price"] for name in ("effr", "fed funds rate", "sofr")], [4.14, 4.14, 4.17])
        self.assertEqual([self.real(name)["time"] for name in ("effr", "sofr")],
                         ["2026-12-22T14:00:00Z", "2026-12-22T13:00:00Z"])

    def test_the_target_is_from_the_start_of_its_day_because_a_new_one_can_be_announced_that_afternoon(self):
        self.assertEqual(self.real("fed")["time"], "2026-12-21T05:00:00Z")

    def test_a_figure_that_comes_out_early_isnt_from_the_future(self):
        self.assertEqual(comes_out("EFFR", "2026-12-21", from_iso("2026-12-22T13:58:00Z")), "2026-12-22T13:58:00Z")

    def test_a_holiday_on_a_sunday_is_taken_on_monday(self):
        later = from_iso("2030-01-01T17:00:00Z")
        for friday, tuesday in (("2027-07-02", "2027-07-06T12"), ("2029-11-09", "2029-11-13T13")):
            self.assertEqual(comes_out("SOFR", friday, later), f"{tuesday}:00:00Z")

    def test_a_holiday_on_a_saturday_isnt_taken_on_friday_by_the_fed_but_the_bond_market_does(self):
        """Neither of them moves New Year's Day into the old year."""
        later = from_iso("2030-01-01T17:00:00Z")
        for name, thursday, out in (("EFFR", "2027-12-23", "2027-12-24T14"), ("SOFR", "2027-12-23", "2027-12-27T13"),
                                    ("EFFR", "2027-12-30", "2027-12-31T14"), ("SOFR", "2027-12-30", "2027-12-31T13")):
            self.assertEqual(comes_out(name, thursday, later), f"{out}:00:00Z", name)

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

    def test_what_it_asks_for_by_the_date_in_new_york(self):
        """At 8 in the morning there, eleven and a half days back is still the 10th, but in London it's the 11th."""
        class Now(datetime):
            @classmethod
            def now(cls, zone):
                return cls.fromtimestamp(from_iso("2026-12-22T13:00:00Z"), zone)

        asked = []
        made = Source({}, lambda url: asked.append(url) or SITE[url[len(API):].split("?")[0]])
        with mock.patch.object(nyfed, "datetime", Now):
            for market in made.markets():
                made.quote(market)
        self.assertEqual(asked, [f"https://markets.newyorkfed.org/api/{path}/search.json?startDate=2026-12-10" for path in (
            "rates/unsecured/effr", "rates/unsecured/effr", "rates/secured/sofr", "rp/reverserepo/propositions")])

    def test_each_figure_is_filed_under_its_own_name(self):
        listed = source().markets()
        self.assertEqual({market.id: (market.asset, market.unit) for market in listed},
                         {"nyfed:TARGET": ("rate:FED", "percent"), "nyfed:EFFR": ("rate:EFFR", "percent"),
                          "nyfed:SOFR": ("rate:SOFR", "percent"), "nyfed:RRP": ("cash:RRP", "USD")})
        self.assertEqual(listed[2], Market(
            id="nyfed:SOFR", source="nyfed", symbol="SOFR", asset="rate:SOFR", kind="official", unit="percent",
            link="confirmed", name="SOFR (overnight loans against Treasuries)"))
        self.assertEqual(source().quote(listed[2]), Quote(
            market="nyfed:SOFR", time=from_iso("2026-12-22T13:00:00Z"), time_from="published", last=4.17))

    def test_a_day_with_no_figure_yet_is_left_out(self):
        made = source({"rates/unsecured/effr/search.json": {"refRates": [
            rate("2026-12-21", None), {"effectiveDate": "2026-12-18"}, rate("2026-12-17", 4.13)]}})
        quote = made.quote(made.markets()[1])
        self.assertEqual((quote.last, iso(quote.time)), (4.13, "2026-12-18T14:00:00Z"))

    def test_it_only_gives_the_days_asked_for(self):
        self.assertEqual(self.past("effr", 1), [("2026-12-21", 4.14)])

    def test_nothing_recent_is_an_error(self):
        made = source({"rates/secured/sofr/search.json": {"refRates": []}})
        with self.assertRaisesRegex(TerminalError, "nothing recent") as caught:
            made.quote(next(market for market in made.markets() if market.symbol == "SOFR"))
        self.assertEqual(caught.exception.code, "no_price")

    def test_you_cant_trade_or_watch_it_and_its_only_daily(self):
        for ask in (lambda: self.t.book("sofr"), lambda: watch.add(self.t, "sofr", 9, None),
                    lambda: self.t.history("sofr", "1h")):
            with self.assertRaises(TerminalError) as caught:
                ask()
        self.assertEqual((caught.exception.code, caught.exception.details), ("not_available", {"intervals": ["1d"]}))

    def test_the_time_is_right_in_summer_too(self):
        made = source({"rates/secured/sofr/search.json": {"refRates": [rate("2026-07-01", 4.4)]}})
        quote = made.quote(next(market for market in made.markets() if market.symbol == "SOFR"))
        self.assertEqual(iso(quote.time), "2026-07-02T12:00:00Z")


class TheFedsOwnRecord(unittest.TestCase):
    """The weekdays it has no rate for, from its own data. A rate comes out on the next day that has one."""

    def test_each_rate_since_2022(self):
        weekdays = [day for n in range((LAST_DAY - FIRST_DAY).days + 1)
                    if (day := FIRST_DAY + timedelta(days=n)).weekday() < 5]
        for name, gone, hour in (("EFFR", NO_EFFR, 9), ("SOFR", NO_SOFR, 8)):
            missing = {f"{year}-{day}" for year, days in gone.items() for day in days.split()}
            days = [day for day in weekdays if str(day) not in missing]
            wrong = [str(day) for day, following in pairwise(days) if comes_out(name, str(day)) != iso(
                datetime(following.year, following.month, following.day, hour, tzinfo=NEW_YORK).timestamp())]
            self.assertEqual(wrong[:3], [], name)
