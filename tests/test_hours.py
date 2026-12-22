import unittest

from agent_terminal.hours import us_session
from agent_terminal.model import from_iso

from .fakes import MIDDAY, NIGHT


class Hours(unittest.TestCase):
    def test_a_normal_tuesday(self):
        self.assertEqual(us_session(NIGHT)["opens"], "2026-12-22T14:30:00Z")
        self.assertTrue(us_session(MIDDAY)["open"])

    def test_christmas_eve_closes_early_and_a_long_weekend_follows(self):
        early = us_session(from_iso("2026-12-24T18:30:00Z"))
        self.assertEqual((early["closed"], early["opens"]), ("2026-12-24T18:00:00Z", "2026-12-28T14:30:00Z"))

    def test_summer_time(self):
        self.assertEqual(us_session(from_iso("2027-07-01T12:00:00Z"))["opens"], "2027-07-01T13:30:00Z")

    def test_closed_on_good_friday(self):
        self.assertFalse(us_session(from_iso("2027-03-26T15:00:00Z"))["open"])

    def test_open_on_the_last_day_of_the_year_even_when_new_years_day_is_a_saturday(self):
        self.assertTrue(us_session(from_iso("2027-12-31T17:00:00Z"))["open"])
