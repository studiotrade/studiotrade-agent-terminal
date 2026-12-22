import unittest

from agent_terminal.hours import us_session
from agent_terminal.model import from_iso

NIGHT = from_iso("2026-12-22T08:22:00Z")  # Tuesday, 3:22 am in New York
MIDDAY = from_iso("2026-12-22T17:00:00Z")


class Clocks(unittest.TestCase):
    def test_us_market_hours(self):
        self.assertEqual(us_session(NIGHT)["opens"], "2026-12-22T14:30:00Z")
        self.assertTrue(us_session(MIDDAY)["open"])
        # Christmas Eve closes at 1 pm, and Christmas Day and the weekend follow.
        early = us_session(from_iso("2026-12-24T18:30:00Z"))
        self.assertEqual((early["closed"], early["opens"]), ("2026-12-24T18:00:00Z", "2026-12-28T14:30:00Z"))
        # In summer New York is an hour closer to London.
        self.assertEqual(us_session(from_iso("2027-07-01T12:00:00Z"))["opens"], "2027-07-01T13:30:00Z")
        self.assertFalse(us_session(from_iso("2027-03-26T15:00:00Z"))["open"])  # Good Friday
