"""An alert that gets lost or fires twice can cost real money, so try orders of events nobody would think of.

Each run makes up its own story: prices move, or arrive late, a venue goes down, two programs check at once,
someone cancels a wait. Afterwards we read back what was sent and check it against what happened.
Set AGENT_TERMINAL_RUNS to try more of them.
"""

import json
import os
import random
import threading
import unittest

from agent_terminal import watch
from agent_terminal.errors import TerminalError

from .fakes import hear, one_market

BTC = "bybit:BTCUSDT"
RUNS = int(os.environ.get("AGENT_TERMINAL_RUNS", "150"))
LETTERS = {"no_data": "n", "data_back": "b", "crossed": "c"}


class Story:
    def __init__(self, seed: int):
        self.random, self.steps = random.Random(seed), [f"seed {seed}"]
        self.t = one_market()
        self.venue = self.t.sources["bybit"]
        self.rules, self.last_fresh, self.newest, self.crossed, self.over = {}, {}, {}, set(), {}
        self.received, self.slow = [], []

    def play(self) -> None:
        moves = [self.price_moves, self.time_passes, self.venue_changes, self.price_freezes, self.add, self.remove,
                 self.check, self.check, self.slow_check_starts, self.slow_check_ends, self.wait, self.cancelled_wait]
        self.add()
        for _ in range(40):
            move = self.random.choice(moves)
            self.steps.append(move.__name__)
            move()
        while self.slow:
            self.slow_check_ends()
        self.wait()

    def price_moves(self):
        self.venue.prices = {BTC: self.random.choice([80.0, 95.0, 100.0, 105.0, 120.0])}

    def time_passes(self):
        self.t.clock.now += self.random.choice([1, 60, 299, 301, 900])

    def venue_changes(self):
        self.venue.down = not self.venue.down

    def price_freezes(self):
        self.venue.ages = {BTC: self.random.choice([0, 0, 30, 200, 400])}

    def add(self):
        level = self.random.choice([90.0, 100.0, 110.0])
        rule = self.random.choice(["above", "below"])
        try:
            added = watch.add(self.t, BTC, **{"above": None, "below": None, rule: level})
        except TerminalError:
            return
        number, now = added["watch"], self.t.now()
        self.rules[number], self.last_fresh[number], self.newest[number] = (rule, level), now, (now, added["price_now"])

    def remove(self):
        active = [number for number in self.rules if number not in self.crossed and number not in self.over]
        if active and self.random.random() < 0.3:
            number = self.random.choice(active)
            watch.remove(self.t, number)
            self.over[number] = len(self.sent())

    def rows(self):
        return self.t.store.db.execute("select * from watches where done is null").fetchall()

    def saw(self, number: int, quote) -> None:
        """What really happened, worked out separately from the code being tested."""
        if number in self.crossed or number in self.over or isinstance(quote, Exception):
            return
        if self.t.now() - quote.time <= watch.QUIET_AFTER_SECONDS:
            self.last_fresh[number] = self.t.now()
            if quote.time < self.newest[number][0]:
                return
            self.newest[number], (rule, level) = (quote.time, quote.price), self.rules[number]
            if quote.price >= level if rule == "above" else quote.price <= level:
                self.crossed.add(number)

    def check(self):
        quote = self.t.quote(self.t.catalog.markets()[0])
        for row in self.rows():
            self.saw(row["id"], quote)
        watch.check(self.t)
        for watched in watch.show(self.t)["watches"]:
            assert watched["last_price"] == self.newest[watched["watch"]][1], "went back to an older price"
        for number, last in self.last_fresh.items():
            if number not in self.crossed and number not in self.over and self.t.now() - last > watch.QUIET_AFTER_SECONDS:
                assert self.story_of(number).endswith("n"), f"watch {number} went blind and didn't say so"

    def slow_check_starts(self):
        """A second program reads the watches and the price, and acts on them later."""
        self.slow.append((self.rows(), self.t.quote(self.t.catalog.markets()[0])))

    def slow_check_ends(self):
        if self.slow:
            rows, quote = self.slow.pop(0)
            for row in rows:
                before = len(self.sent())
                watch._check_one(self.t, row, quote)
                for event in self.sent()[before:]:
                    was_blind = self.t.now() - self.last_fresh[row["id"]] > watch.QUIET_AFTER_SECONDS
                    assert event["what"] != "no_data" or was_blind, "said it was blind when it wasn't"
                self.saw(row["id"], quote)

    def wait(self):
        for row in self.rows():
            self.saw(row["id"], self.t.quote(self.t.catalog.markets()[0]))
        try:
            self.received += hear(self.t)["events"]
        except TerminalError:
            pass

    def cancelled_wait(self):
        for row in self.rows():
            self.saw(row["id"], self.t.quote(self.t.catalog.markets()[0]))
        watch.worker.stop = threading.Event()
        watch.worker.stop.set()
        self.received += hear(self.t)["events"]
        watch.worker.stop = None

    def sent(self) -> list[dict]:
        return [json.loads(row["body"]) for row in self.t.store.db.execute("select body from events order by id")]

    def story_of(self, number: int) -> str:
        return "".join(LETTERS[event["what"]] for event in self.sent() if event["watch"] == number)


class RandomWatches(unittest.TestCase):
    def test_no_alert_is_lost_repeated_or_made_up(self):
        for seed in range(RUNS):
            story = Story(seed)
            try:
                story.play()
                received = [{key: value for key, value in event.items() if key not in ("event", "time")}
                            for event in story.received]
                self.assertEqual(received, story.sent(), "every alert arrives once, in order")
                for number in story.rules:
                    self.assertRegex(story.story_of(number), r"^(nb)*n?$|^(nb)*c$")
                    self.assertEqual(story.story_of(number).count("c"), int(number in story.crossed))
                for number, before in story.over.items():
                    self.assertNotIn(number, [event["watch"] for event in story.sent()[before:]], "removed means quiet")
            except AssertionError as error:
                self.fail(f"{error}\n" + " > ".join(story.steps))
