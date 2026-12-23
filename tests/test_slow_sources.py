"""One slow or broken source mustn't hold up a wait, hide another market's alert, or make the background look fine."""

import contextlib
import io
import threading
import time
import unittest
from unittest import mock

from agent_terminal import service, watch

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
        return set(threading.enumerate()) - self.others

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
        self.assertNotIn("no_answer_yet", watch.wait(self.t, None, 0))

    def test_another_markets_alert_doesnt_wait_for_it(self):
        watch.add(self.t, QUICK, above=60, below=None)
        self.t.clock.now += 5
        self.quick.prices = {QUICK: 61.0}
        answer, took = self.timed(None, 2.5)
        self.assertEqual([event["market"] for event in answer["events"]], [QUICK])
        self.assertLess(took, 2)

    def test_an_answer_that_comes_late_still_ends_the_wait(self):
        self.t.clock.now += 5
        self.slow.prices = {SLOW: 111.0}
        threading.Timer(0.3, self.answers.set).start()
        with mock.patch.object(watch, "LOOK_FOR_NEWS_SECONDS", 0.05):
            answer, took = self.timed(None, 4)
        self.assertEqual([event["what"] for event in answer["events"]], ["crossed"])
        self.assertLess(took, 2)

    def test_one_thats_still_being_asked_doesnt_stop_the_program_from_ending(self):
        watch.wait(self.t, None, 0)
        self.assertTrue([thread for thread in self.looking() if thread.is_alive()])
        self.assertTrue(all(thread.daemon for thread in self.looking()))

    def test_everyone_who_hasnt_answered_is_named_in_order(self):
        names = [f"slow:{coin}" for coin in ("ADA", "BTC", "DOT", "ETH", "SOL", "XRP")]
        self.slow.rows = [market(name, f"crypto:{name[5:]}") for name in names]
        self.slow.prices = dict.fromkeys(names, 100.0)
        self.t = terminal(slow=self.slow.rows)
        self.t.sources["slow"] = self.slow
        self.answers.set()
        for name in reversed(names):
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
            watch.wait(self.t, None, 0.3)
        self.assertEqual(self.asked, [SLOW])
        self.assertGreater(len(looks), 1)

    def test_one_that_never_answers_counts_as_blind(self):
        self.t.clock.now += 400
        self.assertEqual([event["what"] for event in hear(self.t)["events"]], ["no_data"])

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
                raise KeyError("price")
            decide(terminal, row, *more)

        return mock.patch.object(watch, "_decide", breaks)

    def test_the_background_doesnt_look_healthy_while_its_checks_fail(self):
        with self.break_the_first():
            self.assertIn("KeyError: 'price'", self.look_after())
        self.assertEqual(self.t.status()["background"], {
            "checking": False, "active_watches": 2, "last_checked": None,
            "problem": "The check at 2026-12-22T08:22:05Z failed: KeyError: 'price'"})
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

    def test_one_watch_that_breaks_doesnt_hide_anothers_alert_or_go_unsaid(self):
        self.t.sources["two"].prices = {"two:ETH": 61.0}
        with self.break_the_first():
            self.assertEqual([event["watch"] for event in hear(self.t)["events"]], [2])
            with self.assertRaises(KeyError):
                watch.wait(self.t, None, 0)
