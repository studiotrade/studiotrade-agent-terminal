"""Older computers get a clear message, and status hears about every kind of failure."""

import runpy
import unittest
import zoneinfo
from unittest import mock

from agent_terminal import feed, hours, watch
from agent_terminal.errors import TerminalError

from .fakes import hear, one_market


class NoTimeZones(unittest.TestCase):
    """Some computers, such as most Windows ones, don't come with a list of time zones."""

    def setUp(self):
        with mock.patch.object(zoneinfo, "ZoneInfo", side_effect=zoneinfo.ZoneInfoNotFoundError("America/New_York")):
            self.new_york = runpy.run_path(hours.__file__, run_name="agent_terminal.hours")["NEW_YORK"]
        self.enterContext(mock.patch.object(hours, "NEW_YORK", self.new_york))
        self.t = one_market()

    def test_prices_that_dont_need_new_york_time_still_work(self):
        self.assertEqual(self.t.price("BTC")["markets"][0]["price"], 100.0)

    def test_what_does_need_it_says_how_to_fix_it(self):
        with self.assertRaises(TerminalError) as caught:
            hours.us_session(self.t.now())
        self.assertEqual(caught.exception.code, "no_time_zones")
        self.assertIn("python3 -m pip install tzdata", str(caught.exception))

    def test_status_still_answers(self):
        status = self.t.status()
        self.assertTrue(status["sources"][0]["ready"])
        self.assertIn("tzdata", status["us_stock_market"]["problem"])


class OldSqlite(unittest.TestCase):
    def test_a_watch_doesnt_need_a_new_sqlite(self):
        """Python 3.11 runs with SQLite from 2016. `returning` only came in 2021."""
        t, said = one_market(), []
        t.store.db.set_trace_callback(lambda statement: said.append(statement.lower()))
        watch.add(t, "BTC", above=110, below=None)
        t.clock.now += 5
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 111.0}
        self.assertEqual([event["what"] for event in hear(t)["events"]], ["crossed"])
        t.store.db.set_trace_callback(None)
        self.assertEqual([statement for statement in said if "returning" in statement], [])


class EveryFailureShows(unittest.TestCase):
    def setUp(self):
        self.t = one_market()
        self.t.price("BTC")

    def state(self):
        return self.t.status()["sources"][0]

    def test_history_and_funding_that_fail_show_in_status_until_they_work_again(self):
        for name, funding in (("history", False), ("funding", True)):
            with self.subTest(name):
                with mock.patch.object(self.t.sources["bybit"], name, side_effect=TerminalError("unreachable", "Gone")), \
                        self.assertRaises(TerminalError):
                    self.t.history("BTC", funding=funding)
                self.assertEqual((self.state()["ready"], self.state().get("last_error")), (False, "Gone"))
                self.t.history("BTC", funding=funding)
                self.assertTrue(self.state()["ready"])

    def test_having_nothing_to_say_about_splits_doesnt_make_a_failing_source_look_fine(self):
        venue = self.t.sources["bybit"]
        venue.down = True
        self.t.price("BTC")
        self.assertEqual(feed.events(self.t, venue.rows[0]), [])
        self.assertFalse(self.state()["ready"])
        refuses = TerminalError("refused", "No")
        with mock.patch.object(venue, "events", side_effect=refuses), self.assertRaises(TerminalError):
            feed.events(self.t, venue.rows[0])
        self.assertEqual(self.state()["last_error"], "No")

    def test_not_offering_something_isnt_a_failure(self):
        refuses = self.t.sources["bybit"].unsupported("price history")
        with mock.patch.object(self.t.sources["bybit"], "history", side_effect=refuses), self.assertRaises(TerminalError):
            self.t.history("BTC")
        self.assertNotIn("last_error", self.state())
