"""A watch must never act on a price from before it was added, or go back to one older than it has already seen."""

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
    def setUp(self):
        self.t = one_market()
        self.venue = self.t.sources["bybit"]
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

    def test_a_venue_whose_clock_runs_fast_doesnt_block_the_prices_after_it(self):
        self.t.clock.now += 5
        self.price(105, age=-60)
        self.assertEqual(self.events(), [])
        self.t.clock.now += 5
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
    """Watches somebody already has must keep working after an update."""

    def setUp(self):
        self.path = Path(tempfile.mkdtemp(dir=FOLDER.name)) / "t.db"
        old = sqlite3.connect(self.path)
        old.execute("pragma journal_mode=wal")
        old.executescript(BEFORE_WE_KEPT_TIMES)
        old.execute("insert into watches (target, market, rule, level, created, last_seen, last_price) "
                    "values ('BTC', ?, 'above', 110, ?, ?, 100)", (BTC, NIGHT - 500, NIGHT - 100))
        old.commit()
        old.close()

    def test_an_old_watch_carries_on_from_the_last_time_it_looked(self):
        t = one_market()
        t.store, quote = Store(self.path), replace(t.quote(t.catalog.market(BTC)), bid=111, ask=111)
        row = t.store.db.execute("select * from watches").fetchone()
        for time, left in ((NIGHT - 101, 1), (NIGHT - 100, 0)):
            watch._check_one(t, row, replace(quote, time=time))
            self.assertEqual(len(watch.show(t)["watches"]), left)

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
