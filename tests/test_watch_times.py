"""A watch must never act on a price from before it was added, or go back to one older than it has already seen."""

import json
import sqlite3
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.store import Store

from .fakes import FOLDER, NIGHT, one_market

BTC = "bybit:BTCUSDT"
BEFORE_WE_KEPT_TIMES = """
create table notes (key text primary key, saved real not null, body text not null);
create table watches (id integer primary key, target text not null, market text not null, rule text not null, level real,
    created real not null, last_seen real, last_price real, silent integer not null default 0, done real);
create table events (id integer primary key, watch integer not null, time real not null, body text not null, delivered real);
"""


class OnlyForwards(unittest.TestCase):
    def setUp(self, ahead=0):
        self.t = one_market()
        self.venue = self.t.sources["bybit"]
        self.venue.ages = {BTC: -ahead}
        watch.add(self.t, "BTC", above=110, below=None)

    def price(self, price, age=0):
        """What the venue says now, about a moment some seconds ago."""
        self.venue.prices, self.venue.ages = {BTC: price}, {BTC: age}
        return self.t.quote(self.t.catalog.market(BTC))

    def row(self):
        return self.t.store.db.execute("select * from watches").fetchone()

    def events(self):
        try:
            return watch.wait(self.t, None, 0)["events"]
        except TerminalError:
            return []

    def test_a_price_from_before_it_was_added_doesnt_set_it_off(self):
        self.t.clock.now += 5
        self.price(111, age=6)
        self.assertEqual(self.events(), [])
        self.price(111, age=5)
        self.assertEqual([event["what"] for event in self.events()], ["crossed"])

    def test_adding_one_says_when_the_price_it_starts_from_is_old(self):
        for age, says in ((60, None), (86400, f"{BTC} is old: 24 hours"), (None, f"{BTC} is old: no time given")):
            quote = replace(self.price(100), time=None if age is None else self.t.now() - age)
            self.venue.quote = lambda market, quote=quote: quote
            told = watch.add(self.t, "BTC", above=200, below=None)["warnings"][1:]
            self.assertEqual(told, [f"{says}. The price now may be different."] if says else [])

    def test_an_older_price_than_the_last_one_changes_nothing(self):
        self.t.clock.now += 60
        self.price(105)
        self.assertEqual(self.events(), [])
        for price in (90, 111):
            self.price(price, age=1)
            self.assertEqual(self.events(), [])
            self.assertEqual(watch.show(self.t)["watches"][0]["last_price"], 105)

    def test_an_older_price_still_shows_the_market_can_be_seen(self):
        self.t.clock.now += 200
        self.price(100)
        self.assertEqual(self.events(), [])
        self.t.clock.now += 200
        self.price(100, age=201)
        self.assertEqual(self.events(), [])
        self.t.clock.now += 200
        self.venue.down = True
        self.assertEqual(self.events(), [], "it heard from the venue 200 seconds ago")

    def test_a_slower_program_with_an_older_price_doesnt_undo_a_quicker_ones(self):
        self.t.clock.now += 60
        row, older = self.row(), self.price(111, age=10)
        self.price(105)
        watch.check(self.t)
        watch._check_one(self.t, row, older)
        self.assertEqual(self.events(), [])
        self.assertEqual(self.row()["last_price"], 105)

    def test_two_programs_saving_at_the_same_moment_take_turns(self):
        """The slower one starts while the quicker one is still saving, so it has to look again before it decides."""
        self.t.clock.now += 60
        row, older, newer = self.row(), self.price(111, age=10), self.price(105)
        quicker, slower = Store(self.t.store.path).db, threading.Thread(target=watch._check_one, args=(self.t, row, older))
        quicker.execute("begin immediate")
        slower.start()
        slower.join(0.2)
        quicker.execute("update watches set last_seen=?, last_price=105, newest=?", (self.t.now(), newer.time))
        quicker.commit()
        slower.join(5)
        self.assertEqual(self.events(), [])
        self.assertEqual(self.row()["last_price"], 105)

    def test_a_venue_whose_clock_runs_fast_is_still_kept_in_order(self):
        for ahead in (2, 60):
            self.setUp(ahead)
            row, before_it_was_added = self.row(), self.price(111, age=1 - ahead)
            watch._check_one(self.t, row, before_it_was_added)
            self.t.clock.now += 5
            older = self.price(111, age=-ahead)
            self.t.clock.now += 1
            self.price(105, age=-ahead)
            watch.check(self.t)
            watch._check_one(self.t, row, older)
            self.assertEqual((self.events(), self.row()["last_price"]), ([], 105), ahead)
            self.t.clock.now += 1
            self.price(112, age=-ahead)
            self.assertEqual([event["price"] for event in self.events()], [112], ahead)

    def test_one_time_from_the_far_future_doesnt_stop_a_watch_for_good(self):
        self.t.clock.now += 5
        self.price(105, age=-86400 * 365)
        self.assertEqual(self.events(), [])
        self.t.clock.now += 60
        self.price(111)
        self.assertEqual([event["what"] for event in self.events()], ["crossed"])

    def test_prices_coming_back_say_when_they_are_from(self):
        self.venue.down = True
        self.t.clock.now += 400
        self.assertEqual([event["what"] for event in self.events()], ["no_data"])
        self.venue.down = False
        self.price(101, age=3)
        self.assertEqual([(event["what"], event["price_time"]) for event in self.events()],
                         [("data_back", "2026-12-22T08:28:37Z")])


class FromAnOlderVersion(unittest.TestCase):
    """Watches somebody already has must keep working after an update, even while an older version is still running."""

    def setUp(self):
        self.path = Path(tempfile.mkdtemp(dir=FOLDER.name)) / "t.db"
        old = sqlite3.connect(self.path)
        old.execute("pragma journal_mode=wal")
        old.executescript(BEFORE_WE_KEPT_TIMES)
        old.close()
        self.t = one_market()
        self.t.sources["bybit"].prices = {BTC: 111.0}

    def add_with_the_older_version(self):
        with sqlite3.connect(self.path) as old:
            old.execute("insert into watches (target, market, rule, level, created, last_seen, last_price) "
                        "values ('BTC', ?, 'above', 110, ?, ?, 100)", (BTC, NIGHT - 500, NIGHT - 100))
        old.close()

    def test_a_price_from_after_it_was_added_still_counts_even_if_it_arrives_late(self):
        """A share's trade can reach us 15 minutes late, so when we last looked doesn't say which we've seen."""
        self.add_with_the_older_version()
        self.t.store = Store(self.path)
        for age, what in ((501, []), (200, ["crossed"])):
            quote = self.t.quote(self.t.catalog.market(BTC))
            for row in self.t.store.db.execute("select * from watches where done is null").fetchall():
                watch._check_one(self.t, row, replace(quote, time=NIGHT - age), old_after=1800)
            sent = [json.loads(row["body"])["what"] for row in self.t.store.db.execute("select body from events")]
            self.assertEqual(sent, what)

    def test_a_watch_added_by_an_older_version_thats_still_running_doesnt_stop_the_rest(self):
        self.t.store = Store(self.path)
        self.add_with_the_older_version()
        self.t.sources["bybit"].prices = {BTC: 100.0}
        watch.add(self.t, "BTC", above=105, below=None)
        self.t.clock.now += 5
        self.t.sources["bybit"].prices = {BTC: 111.0}
        self.assertEqual([event["watch"] for event in watch.wait(self.t, None, 0)["events"]], [1, 2])

    def test_two_programs_can_start_on_it_at_once(self):
        problems, ready = [], threading.Barrier(8)

        def start():
            ready.wait()
            try:
                Store(self.path)
            except sqlite3.Error as error:
                problems.append(error)

        threads = [threading.Thread(target=start) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(problems, [])
