import unittest
from datetime import datetime, timedelta

from agent_terminal.hours import NEW_YORK, closing_time, in_words, us_session
from agent_terminal.model import from_iso

from .fakes import MIDDAY, NIGHT

CLOSED = {
    2026: "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25",
    2027: "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24",
    2028: "01-17 02-21 04-14 05-29 06-19 07-04 09-04 11-23 12-25",
}
CLOSES_EARLY = {2026: "11-27 12-24", 2027: "11-26", 2028: "07-03 11-24"}


class Hours(unittest.TestCase):
    def test_a_normal_tuesday(self):
        self.assertEqual(us_session(NIGHT)["opens"], "2026-12-22T14:30:00Z")
        self.assertTrue(us_session(MIDDAY)["open"])

    def test_christmas_eve_closes_early_and_a_long_weekend_follows(self):
        early = us_session(from_iso("2026-12-24T18:30:00Z"))
        self.assertEqual((early["closed"], early["opens"]), ("2026-12-24T18:00:00Z", "2026-12-28T14:30:00Z"))

    def test_trading_outside_regular_hours(self):
        for when, trading in (("22T08:59", "overnight"), ("22T09:00", "pre_market"), ("22T14:29", "pre_market"),
                              ("22T14:30", "regular"), ("22T21:00", "after_hours"), ("23T00:59", "after_hours"),
                              ("23T01:00", "closed"), ("23T01:59", "closed"), ("23T02:00", "overnight"),
                              ("24T21:59", "after_hours"), ("24T22:00", "closed"), ("25T02:00", "closed"),
                              ("25T16:00", "closed"), ("26T22:00", "closed"), ("28T01:59", "closed"),
                              ("28T02:00", "overnight")):
            self.assertEqual(us_session(from_iso(f"2026-12-{when}:00Z"))["trading"], trading, when)

    def test_overnight_trading_around_a_monday_holiday(self):
        """NYSE Arca's own example: none on Sunday 17 January 2027, and it's back at 9 pm on the Monday."""
        for when, trading in (("16T02:00", "closed"), ("18T02:00", "closed"), ("18T08:00", "closed"),
                              ("19T01:59", "closed"), ("19T02:00", "overnight"), ("19T08:59", "overnight")):
            self.assertEqual(us_session(from_iso(f"2027-01-{when}:00Z"))["trading"], trading, when)

    def test_summer_time(self):
        self.assertEqual(us_session(from_iso("2027-07-01T12:00:00Z"))["opens"], "2027-07-01T13:30:00Z")

    def test_closed_on_good_friday(self):
        self.assertFalse(us_session(from_iso("2027-03-26T15:00:00Z"))["open"])

    def test_open_on_the_last_day_of_the_year_even_when_new_years_day_is_a_saturday(self):
        self.assertTrue(us_session(from_iso("2027-12-31T17:00:00Z"))["open"])

    def test_the_whole_answer(self):
        self.assertEqual(us_session(MIDDAY), {"open": True, "trading": "regular", "closes": "2026-12-22T21:00:00Z"})
        self.assertEqual(us_session(from_iso("2026-12-27T17:00:00Z")), {
            "open": False, "trading": "closed", "closed": "2026-12-24T18:00:00Z", "opens": "2026-12-28T14:30:00Z"})

    def test_it_has_just_closed_at_the_closing_bell(self):
        self.assertEqual(us_session(from_iso("2026-12-22T21:00:00Z"))["closed"], "2026-12-22T21:00:00Z")

    def test_no_early_trading_on_a_holiday(self):
        self.assertEqual(us_session(from_iso("2026-12-25T13:00:00Z"))["trading"], "closed")

    def test_the_closing_time_is_for_the_day_in_new_york(self):
        for moment, closes in (("2026-12-23T02:00", "2026-12-22T21:00"), ("2026-12-24T12:00", "2026-12-24T18:00")):
            self.assertEqual(closing_time(from_iso(f"{moment}:00Z")), from_iso(f"{closes}:00Z"), moment)

    def test_says_whether_real_shares_are_moving(self):
        for when, says in (("22T10:00", "early trading is on"), ("22T22:00", "after-hours trading is on"),
                           ("23T03:00", "overnight trading is on"), ("23T01:30", "The US market is closed")):
            self.assertIn(says, in_words(us_session(from_iso(f"2026-12-{when}:00Z"))), when)


    def test_before_the_bell_it_opens_today_and_closed_yesterday(self):
        session = us_session(from_iso("2026-12-22T14:29:59Z"))
        self.assertEqual((session["closed"], session["opens"]), ("2026-12-21T21:00:00Z", "2026-12-22T14:30:00Z"))


class TheExchangesOwnCalendar(unittest.TestCase):
    """The weekdays listed as closed, or as closing at 1 pm, on nyse.com/markets/hours-calendars in December 2026."""

    def weekdays_not_open_at(self, year, hour):
        days = [datetime(year, 1, 1, hour, tzinfo=NEW_YORK) + timedelta(days=n) for n in range(366)]
        return {f"{day:%m-%d}" for day in days
                if day.year == year and day.weekday() < 5 and not us_session(day.timestamp())["open"]}

    def test_all_three_years_of_it(self):
        for year, closed in CLOSED.items():
            with self.subTest(year):
                noon, afternoon = self.weekdays_not_open_at(year, 12), self.weekdays_not_open_at(year, 14)
                self.assertEqual(noon, set(closed.split()))
                self.assertEqual(afternoon - noon, set(CLOSES_EARLY[year].split()))


class GoodFriday(unittest.TestCase):
    def test_years_the_exchange_hasnt_listed_yet(self):
        for day in ("2029-03-30", "2030-04-19", "2031-04-11", "2035-03-23", "2038-04-23", "2045-04-07",
                    "2049-04-16", "2076-04-17"):
            for before, is_open in ((1, True), (0, False)):
                noon = datetime.fromisoformat(f"{day}T12:00").replace(tzinfo=NEW_YORK) - timedelta(days=before)
                self.assertEqual(us_session(noon.timestamp())["open"], is_open, noon)
