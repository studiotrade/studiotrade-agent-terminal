"""Older computers get a clear message, and status hears about every kind of failure."""

import runpy
import sqlite3
import sys
import threading
import unittest
import zoneinfo
from dataclasses import replace
from decimal import Decimal
from functools import partial
from pathlib import Path
from unittest import mock

from agent_terminal import feed, hours, watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import (
    Book,
    Candle,
    Chain,
    Event,
    Happening,
    Line,
    Link,
    Option,
    PaysOn,
    Question,
    Quote,
    Rate,
    Side,
)
from agent_terminal.sources import load_sources

from .fakes import CLOSED_AT, NIGHT, TERMS, TESLA, hear, market, one_market, terminal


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
        self.assertIn(f"run: {sys.executable} -m pip install tzdata", str(caught.exception))

    def test_it_names_the_python_thats_running(self):
        """Another one on the same computer wouldn't get the list."""
        for python, said in (("/opt/bin/python3.14", "run: /opt/bin/python3.14 -m pip"),
                             ("C:\\Program Files\\python.exe", 'run: "C:\\Program Files\\python.exe" -m pip')):
            running = mock.patch.object(sys, "executable", python)
            with self.subTest(python), running, self.assertRaises(TerminalError) as caught:
                hours.us_session(self.t.now())
            self.assertIn(said, str(caught.exception))

    def test_a_share_isnt_watched_if_we_cant_tell_when_its_market_is_open(self):
        """Otherwise every check would fail, and the other watches with it."""
        t = terminal(NIGHT, (400.0, CLOSED_AT), **TESLA)
        with self.assertRaises(TerminalError) as caught:
            watch.add(t, "alpaca:TSLA", above=500, below=None)
        self.assertEqual((caught.exception.code, t.status()["background"]["active_watches"]), ("no_time_zones", 0))

    def test_status_still_answers(self):
        status = self.t.status()
        self.assertIsNone(status["sources"][0]["ready"])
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


class NeverAsked(unittest.TestCase):
    def test_a_source_nobody_has_asked_isnt_called_ready(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")], other=[market("other:ETH", "crypto:ETH")])
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 100.0}
        self.assertEqual([(row["ready"], row["note"]) for row in t.status()["sources"]],
                         [(None, "Nothing has been asked of it yet, so we don't know if it works.")] * 2)
        t.price("bybit:BTCUSDT")
        asked, other = t.status()["sources"]
        self.assertEqual((asked["ready"], "note" in asked, other["ready"]), (True, False, None))

    def test_one_that_needs_a_key_still_says_so(self):
        t = terminal(shares=(76.1, NIGHT, False))
        row, = t.status()["sources"]
        self.assertEqual((row["ready"], "problem" in row, "note" in row), (False, True, False))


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

    def test_needing_a_key_isnt_a_failure_it_remembers(self):
        """Once the key is there, it's ready."""
        self.t.note("bybit", TerminalError("needs_key", "Needs a key"))
        self.assertEqual((self.state()["ready"], "last_error" in self.state()), (True, False))

    def test_having_nothing_to_ask_about_odds_isnt_a_failure_or_an_answer(self):
        with mock.patch.object(self.t.sources["bybit"], "questions", return_value=None):
            self.assertIsNone(feed.questions(self.t, "bybit", "crypto:BTC"))
            self.assertTrue(self.state()["ready"])
            self.t.note("bybit", TerminalError("unreachable", "Gone"))
            feed.questions(self.t, "bybit", "crypto:BTC")
        self.assertFalse(self.state()["ready"])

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
        for bids, why in (([], "One side is empty"), ([(0.0, 1.0)], "The best price on one side isn't above zero")):
            with self.subTest(why):
                self.t.note("bybit", TerminalError("unreachable", "Gone"))
                self.t.sources["bybit"].books = {"bybit:BTCUSDT": {"bids": bids, "asks": [(101.0, 1.0)]}}
                self.assertEqual(self.t.book("BTC")["missing"][0]["why"], why)
                self.assertTrue(self.state()["ready"])

    def test_the_time_is_when_it_failed_not_when_a_ticker_wasnt_there(self):
        self.t.note("bybit", TerminalError("unreachable", "Gone"))
        self.t.clock.now += 60
        self.t.note("bybit", TerminalError("not_found", "It answered 404."))
        self.assertEqual(self.state()["problem"], "We haven't seen it work since it failed at 2026-12-22T08:22:00Z: Gone")

    def test_confirming_a_market_or_listing_a_split_shows_it_works(self):
        t = terminal(**TESLA)
        venue, asked = t.sources["bybit"], t.sources["bybit"].rows[0]
        for name, answer, ask in (("confirm", replace(asked, link=Link.CONFIRMED), feed.confirm),
                                  ("events", [Event(what=Happening.SPLIT, time=NIGHT, done=True, amount=2)], feed.events)):
            with self.subTest(name):
                t.note("bybit", TerminalError("too_many_requests", "Slow down"))
                ask(t, asked)
                self.assertFalse(t.status()["sources"][0]["ready"], "it may not have asked the venue anything")
                with mock.patch.object(venue, name, return_value=answer):
                    ask(t, asked)
                self.assertTrue(t.status()["sources"][0]["ready"])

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

    def test_a_source_that_sends_something_we_cant_use_doesnt_stop_the_others(self):
        good = market("bybit:BTCUSDT", "crypto:BTC")
        for name, broken in (("a time in milliseconds", {"time": NIGHT * 1000}), ("a time in words", {"time": "today"})):
            with self.subTest(name):
                t = terminal(bybit=[good], other=[market("other:BTC", "crypto:BTC")])
                t.sources["bybit"].prices = {"bybit:BTCUSDT": 100.0}
                t.sources["other"].quote = lambda asked, broken=broken: Quote(market=asked.id, last=100.0, **broken)
                answer = t.price("BTC")
                self.assertEqual([row["market"] for row in answer["markets"]], ["bybit:BTCUSDT"])
                self.assertEqual([entry["what"] for entry in answer["missing"]], ["price on other:BTC"])
                self.assertEqual([row["ready"] for row in t.status()["sources"]], [True, False])
        t = terminal(bybit=[good], other=[market("other:BTC", "crypto:BTC", units=Decimal(1))])
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 100.0}
        self.assertEqual([row["market"] for row in t.price("BTC")["markets"]], ["bybit:BTCUSDT"])
        self.assertEqual([row["ready"] for row in t.status()["sources"]], [True, False])

    def test_every_kind_of_answer_with_a_time_that_isnt_one_is_a_failure(self):
        late = NIGHT * 1000
        t = one_market()
        venue, asked = t.sources["bybit"], t.sources["bybit"].rows[0]
        answers = {"book": Book(time=late, bids=[(99.0, 1.0)], asks=[(101.0, 1.0)]),
                   "history": [Candle(time=late, close=1.0)],
                   "funding": [Rate(time=late, rate=0.1)],
                   "options": Chain(time=late, index=1.0, terms=TERMS, options=[]),
                   "events": [Event(what=Happening.SPLIT, time=late, done=False, amount=2)]}
        ask = {"book": feed.book, "history": partial(feed.candles, interval="1d", limit=1),
               "funding": partial(feed.rates, limit=1), "options": feed.chain, "events": feed.events}
        for name, answer in answers.items():
            with self.subTest(name):
                with mock.patch.object(venue, name, return_value=answer), self.assertRaises(ValueError):
                    ask[name](t, asked)
                self.assertFalse(t.status()["sources"][0]["ready"])
            t.note("bybit")

    def test_the_times_inside_an_answer_are_checked_too(self):
        late = NIGHT * 1000
        option = Option(market="bybit:C", side=Side.CALL, strike=1.0, expiry=late, forward=1.0)
        t = one_market()
        venue, asked = t.sources["bybit"], t.sources["bybit"].rows[0]
        listed = Chain(time=NIGHT, index=1.0, terms=TERMS, options=[option])
        with mock.patch.object(venue, "options", return_value=listed), self.assertRaises(ValueError):
            feed.chain(t, asked)
        for name in ("ends", "time", "counting_since", "may_end_earlier"):
            line = Line(**{"market": "bybit:1", "ends": NIGHT, "decided_by": "Someone", name: late})
            bet = Question(source="bybit", title="Will it?", pays_on=PaysOn.TOUCH, lines=[line])
            asks = mock.patch.object(venue, "questions", return_value=[bet])
            with self.subTest(name), asks, self.assertRaises(ValueError):
                feed.questions(t, "bybit", "crypto:BTC")

    def test_what_a_market_really_tracks_has_to_be_something_we_can_save(self):
        t = terminal(**TESLA)
        with mock.patch.object(t.sources["other"], "confirm", lambda asked: replace(asked, units=Decimal(1))):
            self.assertEqual(len(t.find("TSLA")["found"][0]["markets"]), 2)
        self.assertEqual([row["ready"] for row in t.status()["sources"]], [True, False])

    def test_a_source_with_its_own_broken_database_doesnt_stop_the_others(self):
        t = terminal(**TESLA)
        t.sources["other"].prices, t.sources["bybit"].prices = {"other:TSLA": 400.0}, {"bybit:TSLAUSDT": 400.0}
        with mock.patch.object(t.sources["other"], "quote", side_effect=sqlite3.OperationalError("no such table")):
            answer = t.price("TSLA")
        self.assertEqual([row["market"] for row in answer["markets"]], ["bybit:TSLAUSDT"])
        self.assertIn("It sent something unexpected (OperationalError).", [entry["why"] for entry in answer["missing"]])
        self.assertEqual([row["ready"] for row in t.status()["sources"]], [True, False])
        with mock.patch.object(t.sources["other"], "history", side_effect=sqlite3.OperationalError("no such table")), \
                self.assertRaises(TerminalError) as caught:
            t.history("other:TSLA")
        self.assertEqual(caught.exception.code, "source_error")
