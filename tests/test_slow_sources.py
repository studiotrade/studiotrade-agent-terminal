"""One slow or broken source mustn't hold up a wait, hide another market's alert, or make the background look fine."""

import contextlib
import io
import sqlite3
import threading
import time
import unittest
from unittest import mock

from agent_terminal import service, watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import Quote

from .fakes import hear, market, terminal
from .test_background import Rounds

SLOW, QUICK = "slow:BTC", "quick:ETH"


class SlowSource(unittest.TestCase):
    def setUp(self):
        self.t = terminal(slow=[market(SLOW, "crypto:BTC")], quick=[market(QUICK, "crypto:ETH")])
        self.slow, self.quick = self.t.sources["slow"], self.t.sources["quick"]
        self.slow.prices, self.quick.prices = {SLOW: 100.0}, {QUICK: 50.0}
        watch.add(self.t, SLOW, above=110, below=None)
        self.answers, self.asked, quote = threading.Event(), [], self.slow.quote
        self.others = set(threading.enumerate())
        self.addCleanup(self.finish)

        def slowly(market):
            self.asked.append(market.id)
            self.answers.wait(3)
            return quote(market)

        self.slow.quote = slowly
        self.enterContext(mock.patch.object(watch, "FIRST_LOOK_SECONDS", 0.2, create=True))

    def finish(self):
        self.answers.set()
        for thread in self.looking():
            thread.join(5)

    def looking(self):
        return {thread for thread in set(threading.enumerate()) - self.others if thread.is_alive()}

    def timed(self, number, seconds):
        began = time.monotonic()
        answer = watch.wait(self.t, number, seconds)
        return answer, time.monotonic() - began

    def test_a_wait_ends_on_time_and_says_who_hasnt_answered(self):
        for seconds in (0, 0.5):
            with mock.patch.object(watch, "LOOK_FOR_NEWS_SECONDS", 3):
                answer, took = self.timed(None, seconds)
            self.assertLess(took, 2)
            self.assertEqual((answer["events"], answer["no_answer_yet"]), ([], [SLOW]))
        self.answers.set()
        with mock.patch.object(watch, "FIRST_LOOK_SECONDS", 3):
            self.assertNotIn("no_answer_yet", watch.wait(self.t, None, 0))

    def test_another_markets_alert_doesnt_wait_for_it(self):
        watch.add(self.t, QUICK, above=60, below=None)
        self.t.clock.now += 5
        self.quick.prices = {QUICK: 61.0}
        answer, took = self.timed(None, 2.5)
        self.assertEqual([event["market"] for event in answer["events"]], [QUICK])
        self.assertLess(took, 2)

    def test_however_short_the_wait_theres_time_for_an_answer(self):
        self.t.clock.now += 5
        self.slow.prices = {SLOW: 111.0}
        threading.Timer(0.2, self.answers.set).start()
        with mock.patch.object(watch, "FIRST_LOOK_SECONDS", 3), mock.patch.object(watch, "LOOK_FOR_NEWS_SECONDS", 0.05):
            self.assertEqual([event["what"] for event in watch.wait(self.t, None, 0)["events"]], ["crossed"])

    def test_an_answer_that_comes_late_still_ends_the_wait(self):
        self.t.clock.now += 5
        self.slow.prices = {SLOW: 111.0}
        threading.Timer(0.3, self.answers.set).start()
        with mock.patch.object(watch, "LOOK_FOR_NEWS_SECONDS", 0.05):
            answer, took = self.timed(None, 4)
        self.assertEqual([event["what"] for event in answer["events"]], ["crossed"])
        self.assertLess(took, 2)

    def test_one_thats_still_being_asked_doesnt_stop_the_program_from_ending(self):
        watch.add(self.t, QUICK, above=60, below=None)
        for later, listed, what in ((0, self.quick.rows, "its price"), (7 * 3600, self.quick.rows, "its list of markets"),
                                    (7 * 3600, [], "its list, while looking for one that's no longer listed")):
            with self.subTest(what):
                self.t.clock.now += later
                self.quick.rows = listed
                self.slow.markets = lambda: self.answers.wait(3) and self.slow.rows
                watch.wait(self.t, None, 0)
                self.assertTrue(self.looking())
                waited_for = [thread.name for thread in self.looking() if not thread.daemon or "Pool" in thread.name]
                self.assertEqual(waited_for, [], "Python waits for a pool before it ends, even one a daemon started")
                self.finish()
                self.answers.clear()

    def test_everyone_who_hasnt_answered_is_named_in_order(self):
        names = [f"slow:{coin}" for coin in ("ADA", "BTC", "DOT", "ETH", "SOL", "XRP")]
        self.slow.rows = [market(name, f"crypto:{name[5:]}") for name in names]
        self.slow.prices = dict.fromkeys(names, 100.0)
        self.t = terminal(slow=self.slow.rows)
        self.t.sources["slow"] = self.slow
        self.answers.set()
        for name in reversed(names):
            self.t.clock.now += 1
            watch.add(self.t, name, above=110, below=None)
        self.answers.clear()
        self.assertEqual(watch.wait(self.t, None, 0)["no_answer_yet"], names)

    def test_the_others_arent_asked_more_often_because_of_it(self):
        watch.add(self.t, QUICK, above=60, below=None)
        quote, looks = self.quick.quote, []
        self.quick.quote = lambda market: looks.append(market.id) or quote(market)
        with mock.patch.object(watch, "LOOK_FOR_NEWS_SECONDS", 0.02):
            watch.wait(self.t, None, 0.3)
        self.assertEqual(looks, [QUICK])

    def test_a_watch_thats_over_isnt_looked_at(self):
        with self.t.store.db as db:
            db.execute("update watches set done=1")
        watch.add(self.t, QUICK, above=60, below=None)
        watch.wait(self.t, None, 0)
        self.assertEqual(self.asked, [])

    def test_its_only_asked_again_once_it_has_answered(self):
        watch.add(self.t, QUICK, above=60, below=None)
        quote, looks = self.quick.quote, []
        self.quick.quote = lambda market: looks.append(market.id) or quote(market)
        with mock.patch.object(watch, "CHECK_EVERY_SECONDS", 0.02), mock.patch.object(watch, "LOOK_FOR_NEWS_SECONDS", 0.05):
            watch.wait(self.t, None, 0.8)
        self.assertEqual(self.asked, [SLOW])
        self.assertGreater(len(looks), 1)

    def test_one_that_never_answers_counts_as_blind(self):
        self.t.clock.now += 400
        self.assertEqual([event["what"] for event in hear(self.t)["events"]], ["no_data"])

    def test_a_source_whose_list_is_slow_doesnt_hold_up_the_others_either(self):
        watch.add(self.t, QUICK, above=60, below=None)
        self.t.clock.now += 7 * 3600
        self.quick.prices = {QUICK: 61.0}
        self.slow.markets = lambda: self.answers.wait(3) and self.slow.rows
        with mock.patch.object(watch, "FIRST_LOOK_SECONDS", 3):
            answer, took = self.timed(None, 0)
        self.assertEqual([event["market"] for event in answer["events"] if event["what"] == "crossed"], [QUICK])
        self.assertLess(took, 2)

    def test_a_wait_asks_for_itself_when_the_background_has_no_answer(self):
        service._look_after(self.t, Rounds(1))
        self.assertEqual(self.t.status()["background"]["no_answer_yet"], [SLOW])
        self.assertEqual(watch.wait(self.t, None, 0)["no_answer_yet"], [SLOW])
        self.t.clock.now += 5
        self.slow.quote = lambda market: Quote(market=SLOW, time=self.t.clock.now, last=111.0)
        with mock.patch.object(watch, "FIRST_LOOK_SECONDS", 3):
            self.assertEqual([event["what"] for event in watch.wait(self.t, None, 0)["events"]], ["crossed"])

    def test_one_that_never_answers_is_asked_again_after_five_minutes(self):
        looks = watch.Looks(self.t)
        for now, asked, silent in ((0, [SLOW], []), (0.1, [], []), (0.2, [], [SLOW]), (299, [], [SLOW]), (300, [SLOW], [])):
            with mock.patch.object(watch, "time", mock.Mock(monotonic=lambda now=now: now)):
                self.assertEqual((looks.start(), looks.give_up()), (asked, silent), now)

    def test_a_watch_added_while_its_being_asked_isnt_forgotten(self):
        looks = watch.Looks(self.t)
        watch.check(self.t, looks)
        with self.t.store.db as db:
            db.execute("insert into watches (target, market, rule, level, created, last_seen, last_price) "
                       "select target, market, rule, 120, created, last_seen, last_price from watches")
        self.t.clock.now += 400
        watch.check(self.t, looks)
        events = self.t.store.db.execute("select watch, body from events order by watch").fetchall()
        self.assertEqual([(event["watch"], "no_data" in event["body"]) for event in events], [(1, True), (2, True)])

    def test_waiting_for_one_watch_doesnt_wait_for_or_name_anothers_market(self):
        watch.add(self.t, QUICK, above=60, below=None)
        with mock.patch.object(watch, "FIRST_LOOK_SECONDS", 2.5):
            answer, took = self.timed(2, 0)
        self.assertNotIn("no_answer_yet", answer)
        with mock.patch.object(watch, "FIRST_LOOK_SECONDS", 0.6):
            self.assertNotIn("no_answer_yet", watch.wait(self.t, 2, 0.7))
        self.assertLess(took, 2)
        self.finish()
        self.assertEqual(self.asked, [SLOW] * 2, "the other one is still looked at")

    def test_only_eight_are_asked_at_once_on_one_source(self):
        names = [f"slow:{n}" for n in range(10)]
        self.t = terminal(slow=[market(name, f"crypto:C{name[5:]}") for name in names])
        self.t.sources["slow"].prices = dict.fromkeys(names, 100.0)
        for name in names:
            watch.add(self.t, name, above=110, below=None)
        self.t.sources["slow"].quote = self.slow.quote
        with mock.patch.object(watch, "FIRST_LOOK_SECONDS", 1):
            watch.wait(self.t, None, 0)
        self.assertEqual(len(self.asked), 8)

    def test_one_that_never_answers_gives_its_place_to_the_others(self):
        self.two_on_one_source()
        looks, later = watch.Looks(self.t), 0
        with mock.patch.object(watch, "AT_ONCE_ON_ONE_SOURCE", 2), \
                mock.patch.object(watch, "time", mock.Mock(monotonic=lambda: time.monotonic() + later)):
            for _ in range(3):
                self.assertEqual(looks.start(), [SLOW, "slow:SOL"])
                self.assertTrue(looks.settle(2, ["slow:SOL"]), "the other one hangs for three seconds")
                later += 301
                self.t.clock.now += 301
        self.answers.set()
        self.finish()
        self.assertEqual(self.looking(), set())
        looks.raise_problem()

    def test_one_that_hasnt_had_its_turn_is_named_but_isnt_called_blind(self):
        self.two_on_one_source()
        self.t.clock.now += 400
        with mock.patch.object(watch, "AT_ONCE_ON_ONE_SOURCE", 1):
            self.assertEqual([event["market"] for event in watch.wait(self.t, None, 0)["events"]], [SLOW])
            watch.passed_on(self.t)
            self.assertEqual(watch.wait(self.t, None, 0)["no_answer_yet"], [SLOW, "slow:SOL"])

    def test_one_that_waited_for_its_turn_is_called_blind_too_if_it_never_answers(self):
        self.two_on_one_source()
        with self.t.store.db as db:
            db.execute("update watches set last_seen=last_seen-1 where market='slow:SOL'")
        self.t.clock.now += 400
        looks = watch.Looks(self.t)
        with mock.patch.object(watch, "AT_ONCE_ON_ONE_SOURCE", 1):
            self.assertEqual(looks.start(), ["slow:SOL", SLOW])
            self.assertTrue(looks.settle(3, ["slow:SOL"]))
            time.sleep(0.4)
            looks.give_up()
        stored = [body for body, in self.t.store.db.execute("select body from events")]
        self.assertEqual([SLOW in body and "no_data" in body for body in stored], [True])

    def test_a_place_is_taken_at_once_if_theres_one(self):
        """So the time it has to answer starts with the look, not a moment later."""
        places = threading.BoundedSemaphore(1)
        first, second = (watch.Look(places, print) for _ in range(2))
        self.assertEqual((first.asked, second.asked), (first.began, None))

    def test_a_look_that_cant_start_doesnt_free_a_place_it_never_had(self):
        self.two_on_one_source()
        self.slow.prices[SLOW] = 111.0
        self.t.clock.now += 5
        looks = watch.Looks(self.t)
        with mock.patch.object(watch, "AT_ONCE_ON_ONE_SOURCE", 1):
            looks.start([SLOW])
            with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")), \
                    self.assertRaises(RuntimeError):
                looks.start()
        self.answers.set()
        looks.settle(3, [SLOW])
        looks.raise_problem()
        self.assertEqual([event["market"] for event in hear(self.t)["events"]], [SLOW])

    def test_the_one_seen_longest_ago_goes_first(self):
        self.two_on_one_source()
        with self.t.store.db as db:
            db.execute("update watches set last_seen=last_seen+1 where market=?", (SLOW,))
        self.assertEqual(watch.Looks(self.t).start(), ["slow:SOL", SLOW])

    def two_on_one_source(self):
        self.slow.rows.append(market("slow:SOL", "crypto:SOL"))
        self.slow.prices["slow:SOL"] = 20.0
        self.t.clock.now += 7 * 3600
        slowly, self.slow.quote = self.slow.quote, lambda asked: Quote(market=asked.id, time=self.t.clock.now, last=20.0)
        watch.add(self.t, "slow:SOL", above=30, below=None)
        with self.t.store.db as db:
            db.execute("update watches set last_seen=?", (self.t.clock.now,))
        quickly = self.slow.quote
        self.slow.quote = lambda asked: slowly(asked) if asked.id == SLOW else quickly(asked)

    def test_a_long_wait_says_its_blind_without_waiting_for_the_end(self):
        self.t.clock.now += 400
        with mock.patch.object(watch, "CHECK_EVERY_SECONDS", 0.3), mock.patch.object(watch, "LOOK_FOR_NEWS_SECONDS", 0.05):
            answer, took = self.timed(None, 2.5)
        self.assertEqual([event["what"] for event in answer["events"]], ["no_data"])
        self.assertLess(took, 2)

    def test_the_background_calls_it_blind_too(self):
        self.t.clock.now += 400
        service._look_after(self.t, Rounds(1))
        events = self.t.store.db.execute("select body from events").fetchall()
        self.assertEqual(len(events), 1)
        self.assertIn("no_data", events[0]["body"])

    def test_its_not_called_blind_while_it_still_has_time_to_answer(self):
        self.t.clock.now += 400
        threading.Timer(0.8, self.answers.set).start()
        with mock.patch.object(watch, "FIRST_LOOK_SECONDS", 3):
            self.assertEqual(watch.wait(self.t, None, 0)["events"], [])

    def test_the_background_keeps_looking_at_the_others(self):
        watch.add(self.t, QUICK, above=60, below=None)
        self.t.clock.now += 5
        self.quick.prices = {QUICK: 61.0}
        began = time.monotonic()
        with mock.patch.object(watch, "CHECK_EVERY_SECONDS", 0.1):
            service._look_after(self.t, Rounds(3))
        self.assertLess(time.monotonic() - began, 2)
        self.assertEqual((self.asked, self.t.status()["background"]["checking"]), ([SLOW], True))
        self.assertEqual([event["market"] for event in hear(self.t)["events"]], [QUICK])


class HealthySource(unittest.TestCase):
    def test_its_never_said_not_to_answer_and_isnt_asked_when_time_is_up(self):
        t = terminal(quick=[market(QUICK, "crypto:ETH")])
        venue = t.sources["quick"]
        venue.prices = {QUICK: 50.0}
        watch.add(t, QUICK, above=60, below=None)
        quote, looks = venue.quote, []

        def takes_a_moment(market):
            looks.append(market.id)
            time.sleep(0.05)
            return quote(market)

        venue.quote = takes_a_moment
        for seconds, times in ((0.2, 1), (0.8, 2)):
            looks.clear()
            with self.subTest(seconds), mock.patch.object(watch, "CHECK_EVERY_SECONDS", 0.4):
                self.assertNotIn("no_answer_yet", watch.wait(t, None, seconds))
                self.assertEqual(len(looks), times)


    def test_each_gives_its_place_to_the_next_when_its_done(self):
        names = ["quick:ADA", "quick:ETH", "quick:SOL"]
        t = terminal(quick=[market(name, f"crypto:{name[6:]}") for name in names])
        t.sources["quick"].prices = dict.fromkeys(names, 50.0)
        for name in names:
            watch.add(t, name, above=60, below=None)
        with mock.patch.object(watch, "AT_ONCE_ON_ONE_SOURCE", 1):
            self.assertEqual(watch.check(t), [])

    def test_a_new_look_that_has_only_just_begun_isnt_named(self):
        t = terminal(quick=[market(QUICK, "crypto:ETH")])
        t.sources["quick"].prices = {QUICK: 50.0}
        watch.add(t, QUICK, above=60, below=None)
        quote, answers, looks = t.sources["quick"].quote, threading.Event(), []
        self.addCleanup(answers.set)

        def slow_the_second_time(market):
            looks.append(market)
            if len(looks) > 1:
                answers.wait(3)
            return quote(market)

        t.sources["quick"].quote = slow_the_second_time
        with mock.patch.object(watch, "CHECK_EVERY_SECONDS", 0.5), mock.patch.object(watch, "FIRST_LOOK_SECONDS", 0.4):
            self.assertNotIn("no_answer_yet", watch.wait(t, None, 0.7))
        self.assertEqual(len(looks), 2)


class BrokenChecks(unittest.TestCase):
    def setUp(self):
        self.t = terminal(one=[market("one:BTC", "crypto:BTC")], two=[market("two:ETH", "crypto:ETH")])
        self.t.sources["one"].prices, self.t.sources["two"].prices = {"one:BTC": 100.0}, {"two:ETH": 50.0}
        watch.add(self.t, "one:BTC", above=110, below=None)
        watch.add(self.t, "two:ETH", above=60, below=None)
        self.t.clock.now += 5

    def look_after(self, rounds=1):
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            service._look_after(self.t, Rounds(rounds))
        return shown.getvalue()

    def break_the_first(self):
        decide = watch._decide

        def breaks(terminal, row, *more):
            if row["id"] == 1:
                raise KeyError("FAKEKEY")
            decide(terminal, row, *more)

        return mock.patch.object(watch, "_decide", breaks)

    def test_the_background_doesnt_look_healthy_while_its_checks_fail(self):
        with self.break_the_first():
            self.assertRegex(self.look_after(), r"\AProblem while checking watches: KeyError in watch\.py on line \d+\n\Z")
        background = self.t.status()["background"]
        self.assertRegex(background.pop("problem"),
                         r"^The check at 2026-12-22T08:22:05Z failed: KeyError in watch\.py on line \d+$")
        self.assertEqual(background, {"checking": False, "active_watches": 2, "last_checked": None})
        self.assertIn("Nothing is checking", " ".join(watch.add(self.t, "one:BTC", above=200, below=None)["warnings"]))
        self.look_after()
        self.assertEqual(self.t.status()["background"], {
            "checking": True, "active_watches": 3, "last_checked": "2026-12-22T08:22:05Z"})

    def test_a_check_that_starts_failing_keeps_the_time_of_the_last_good_one(self):
        self.look_after()
        self.t.clock.now += 61
        with self.break_the_first():
            self.look_after()
        background = self.t.status()["background"]
        self.assertEqual((background["checking"], background["last_checked"]), (False, "2026-12-22T08:22:05Z"))

    def test_a_wait_looks_for_itself_when_the_background_only_fails(self):
        with self.break_the_first():
            self.look_after()
        self.t.sources["one"].prices = {"one:BTC": 111.0}
        self.assertEqual([event["watch"] for event in hear(self.t)["events"]], [1])

    def test_one_watch_that_breaks_doesnt_stop_the_next_on_the_same_market(self):
        watch.add(self.t, "one:BTC", above=105, below=None)
        self.t.clock.now += 5
        self.t.sources["one"].prices = {"one:BTC": 106.0}
        with self.break_the_first():
            self.assertEqual([event["watch"] for event in hear(self.t)["events"]], [3])

    def test_a_look_that_cant_start_is_tried_again(self):
        self.enterContext(mock.patch.object(watch, "AT_ONCE_ON_ONE_SOURCE", 1))
        looks = watch.Looks(self.t)
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")), \
                self.assertRaises(RuntimeError):
            watch.check(self.t, looks)
        self.t.sources["one"].prices = {"one:BTC": 111.0}
        self.assertEqual(watch.check(self.t, looks), [])
        self.assertEqual([event["watch"] for event in hear(self.t)["events"]], [1])

    def test_every_different_failure_is_said_once(self):
        watch.add(self.t, "one:BTC", above=120, below=None)
        watch.add(self.t, "one:BTC", above=130, below=None)

        def breaks(terminal, row, *more):
            raise KeyError("FAKEKEY") if row["id"] < 4 else sqlite3.OperationalError("database is locked")

        with mock.patch.object(watch, "_decide", breaks), self.assertRaises(TerminalError) as caught:
            watch.wait(self.t, 1, 0)
        self.assertEqual(caught.exception.code, "bug")
        self.assertRegex(str(caught.exception),
                         r"^KeyError in watch\.py on line \d+\. OperationalError: database is locked$")

    def test_a_failure_waits_for_the_others_to_answer(self):
        two = self.t.sources["two"]
        two.prices, quote = {"two:ETH": 61.0}, two.quote
        two.quote = lambda market: time.sleep(0.3) or quote(market)
        with self.break_the_first(), mock.patch.object(watch, "LOOK_FOR_NEWS_SECONDS", 0.05):
            answer = watch.wait(self.t, None, 1)
        self.assertEqual([event["watch"] for event in answer["events"]], [2])
        self.assertRegex(answer["problem"], r"^KeyError in watch\.py on line \d+$")

    def test_a_failure_doesnt_wait_for_one_that_never_answers(self):
        answers = threading.Event()
        self.addCleanup(answers.set)
        self.t.sources["two"].quote = lambda market: answers.wait(3)
        began = time.monotonic()
        with self.break_the_first(), mock.patch.object(watch, "FIRST_LOOK_SECONDS", 0.2), self.assertRaises(KeyError):
            watch.wait(self.t, None, 2.5)
        self.assertLess(time.monotonic() - began, 2)

    def test_a_failure_that_comes_while_another_is_being_raised_isnt_lost(self):
        looks, words = watch.Looks(self.t), watch.in_words
        looks.problems.append(KeyError("first"))
        late = [KeyError("second")]

        def another(problem):
            if late:
                looks.problems.append(late.pop())
            return words(problem)

        with mock.patch.object(watch, "in_words", another), self.assertRaisesRegex(KeyError, "first"):
            looks.raise_problem()
        with self.assertRaisesRegex(KeyError, "second"):
            looks.raise_problem()

    def test_a_locked_database_is_only_waited_for_once(self):
        watch.add(self.t, "one:BTC", above=120, below=None)
        locked = mock.Mock(side_effect=sqlite3.OperationalError("database is locked"))
        looks = watch.Looks(self.t)
        with mock.patch.object(watch, "_check_one", locked), self.assertRaises(sqlite3.OperationalError):
            looks.settle(1, looks.start(["one:BTC"]))
            looks.raise_problem()
        locked.assert_called_once()

    def test_one_watch_that_breaks_doesnt_hide_anothers_alert_or_go_unsaid(self):
        self.t.sources["two"].prices = {"two:ETH": 61.0}
        with self.break_the_first():
            answer = hear(self.t)
            self.assertEqual([event["watch"] for event in answer["events"]], [2])
            self.assertRegex(answer["problem"], r"^KeyError in watch\.py on line \d+$")
            with self.assertRaises(KeyError):
                watch.wait(self.t, None, 0)
