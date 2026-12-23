"""Older computers get a clear message, and status hears about every kind of failure."""

import runpy
import sqlite3
import sys
import threading
import unittest
import zoneinfo
from pathlib import Path
from unittest import mock

from agent_terminal import feed, hours, watch
from agent_terminal.errors import TerminalError
from agent_terminal.sources import load_sources

from .fakes import CLOSED_AT, NIGHT, TESLA, hear, one_market, terminal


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
        self.assertIn(f"{Path(sys.executable).stem} -m pip install tzdata", str(caught.exception))

    def test_a_share_isnt_watched_if_we_cant_tell_when_its_market_is_open(self):
        """Otherwise every check would fail, and the other watches with it."""
        t = terminal(NIGHT, (400.0, CLOSED_AT), **TESLA)
        with self.assertRaises(TerminalError) as caught:
            watch.add(t, "alpaca:TSLA", above=500, below=None)
        self.assertEqual((caught.exception.code, t.status()["background"]["active_watches"]), ("no_time_zones", 0))

    def test_status_still_answers(self):
        status = self.t.status()
        self.assertTrue(status["sources"][0]["ready"])
        self.assertIn("tzdata", status["us_stock_market"]["problem"])


class OldSqlite(unittest.TestCase):
    def test_a_watch_doesnt_need_a_new_sqlite(self):
        """Python 3.11 runs with SQLite from 2012. `returning` only came in 2021."""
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

    def test_a_failure_isnt_lost_when_another_request_works_at_the_same_moment(self):
        save, other, started = self.t.store.save, threading.Event(), threading.Event()

        def slowly(key, *rest):
            if threading.current_thread() is works:
                started.set()
                other.wait(0.3)
            save(key, *rest)

        works = threading.Thread(target=self.t.note, args=("bybit",))
        with mock.patch.object(self.t.store, "save", slowly):
            works.start()
            self.assertTrue(started.wait(5))
            self.t.note("bybit", TerminalError("too_many_requests", "Slow down"))
            other.set()
            works.join()
        self.assertEqual(self.state().get("last_error"), "Slow down")

    def test_a_list_that_isnt_there_is_a_failure(self):
        t = one_market()
        with mock.patch.object(t.sources["bybit"], "markets", side_effect=TerminalError("not_found", "It answered 404.")):
            t.catalog.markets()
        state = t.status()["sources"][0]
        self.assertEqual((state["ready"], state.get("last_error")), (False, "It answered 404."))

    def test_a_ticker_that_isnt_there_is_mentioned_but_isnt_a_failure(self):
        with mock.patch.object(self.t.sources["bybit"], "quote", side_effect=TerminalError("not_found", "It answered 404.")):
            self.t.price("BTC")
        self.assertEqual((self.state()["ready"], self.state().get("last_error")), (True, "It answered 404."))

    def test_any_other_failure_counts_whatever_a_source_calls_it(self):
        for code in ("timeout", "no_time_zones"):
            fails = mock.patch.object(self.t.sources["bybit"], "quote", side_effect=TerminalError(code, "Oh no"))
            with self.subTest(code), fails:
                self.t.price("BTC")
                self.assertEqual((self.state()["ready"], self.state().get("last_error")), (False, "Oh no"))
            self.t.note("bybit")

    def test_an_answer_that_makes_no_sense_is_a_failure(self):
        def breaks_halfway(*_):
            yield from ()
            raise KeyError("close")

        junk = {"price": ("quote", mock.Mock(return_value=None)), "book": ("book", mock.Mock(return_value=None)),
                "history": ("history", mock.Mock(return_value=None)), "later": ("history", breaks_halfway),
                "options": ("options", mock.Mock(return_value=None)), "odds": ("questions", breaks_halfway)}
        market = self.t.sources["bybit"].rows[0]
        ask = {"price": lambda: feed.quote(self.t, market), "book": lambda: feed.book(self.t, market),
               "options": lambda: feed.chain(self.t, market), "odds": lambda: feed.questions(self.t, "bybit", "crypto:BTC")}
        for name, (method, answer) in junk.items():
            with self.subTest(name), mock.patch.object(self.t.sources["bybit"], method, answer):
                with self.assertRaises((TypeError, AttributeError, KeyError)):
                    ask.get(name, lambda: feed.candles(self.t, market, "1d", 5))()
                self.assertFalse(self.state()["ready"])
            self.t.note("bybit")

    def test_having_no_price_is_an_answer(self):
        self.t.note("bybit", TerminalError("unreachable", "Gone"))
        self.t.sources["bybit"].books = {"bybit:BTCUSDT": {"bids": [], "asks": [(101.0, 1.0)]}}
        self.assertIn("One side is empty", self.t.book("BTC")["missing"][0]["why"])
        self.assertTrue(self.state()["ready"])

    def test_the_time_is_when_it_failed_not_when_a_ticker_wasnt_there(self):
        self.t.note("bybit", TerminalError("unreachable", "Gone"))
        self.t.clock.now += 60
        self.t.note("bybit", TerminalError("not_found", "It answered 404."))
        self.assertEqual(self.state()["problem"], "It hasn't answered since it failed at 2026-12-22T08:22:00Z: Gone")

    def test_a_list_it_already_knew_doesnt_make_a_failing_source_look_fine(self):
        for name, known in (("nothing to list", False), ("a list that never changes", True)):
            with self.subTest(name):
                t = one_market()
                venue = t.sources["bybit"]
                venue.knows_its_own_list = known
                venue.rows = venue.rows if known else []
                t.note("bybit", TerminalError("unreachable", "Gone"))
                t.catalog.markets()
                self.assertFalse(t.status()["sources"][0]["ready"])
        self.assertTrue(load_sources({}, Path("nowhere"))[0]["nyfed"].knows_its_own_list)


class OurOwnDatabase(unittest.TestCase):
    """If we can't save, that's not the source's fault."""

    def test_a_full_disk_isnt_blamed_on_the_source(self):
        for name, unsaved in (("price", "health"), ("price", "last"), ("book", "health"), ("find", "markets"),
                              ("find", "learned")):
            t = terminal(bybit=TESLA["bybit"])
            t.sources["bybit"].prices = {"bybit:TSLAUSDT": 400.0}
            t.sources["bybit"].books = {"bybit:TSLAUSDT": {"bids": [(399.0, 1.0)], "asks": [(401.0, 1.0)]}}
            save = t.store.save

            def full(key, *rest, unsaved=unsaved, save=save):
                if key.startswith(unsaved):
                    raise sqlite3.OperationalError("database or disk is full")
                save(key, *rest)

            if unsaved != "markets":
                t.catalog.markets()
            with self.subTest(name, unsaved=unsaved):
                with mock.patch.object(t.store, "save", full), self.assertRaises(sqlite3.OperationalError):
                    getattr(t, name)("TSLA")
                self.assertTrue(t.status()["sources"][0]["ready"])

    def test_a_source_with_its_own_broken_database_doesnt_stop_the_others(self):
        t = terminal(**TESLA)
        t.sources["other"].prices, t.sources["bybit"].prices = {"other:TSLA": 400.0}, {"bybit:TSLAUSDT": 400.0}
        with mock.patch.object(t.sources["other"], "quote", side_effect=sqlite3.OperationalError("no such table")):
            answer = t.price("TSLA")
        self.assertEqual([row["market"] for row in answer["markets"]], ["bybit:TSLAUSDT"])
        self.assertIn("It sent something unexpected (OperationalError).", [entry["why"] for entry in answer["missing"]])
