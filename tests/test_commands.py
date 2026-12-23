"""What every way in shares: what each command takes, and what it refuses instead of guessing."""

import unittest
from unittest import mock

import agent_terminal
from agent_terminal import Terminal, watch
from agent_terminal.commands import COMMANDS
from agent_terminal.errors import TerminalError

from .fakes import market, one_market, terminal


class Refuses(unittest.TestCase):
    def setUp(self):
        self.t = one_market()

    def refused(self, command, given, says):
        with self.assertRaises(TerminalError, msg=given) as caught:
            COMMANDS[command](self.t, given)
        self.assertEqual(caught.exception.code, "bad_request", given)
        self.assertIn(says, str(caught.exception))

    def test_half_a_watch_isnt_rounded_to_someone_elses(self):
        for level in (110, 120, 130):
            watch.add(self.t, "BTC", above=level, below=None)
        self.refused("watch", {"action": "remove", "id": 3.7}, "id should be a int")
        self.assertEqual(COMMANDS["watch"](self.t, {"action": "remove", "id": 3.0}), {"removed": 3})

    def test_a_watch_action_says_so_when_it_would_ignore_something(self):
        for given, says in (({"action": "wait", "target": "BTC"},
                             "watch wait doesn't take target. Say which watch by its id, like --id 3"),
                            ({"action": "wait", "id": 1, "above": 5}, "watch wait doesn't take above"),
                            ({"action": "list", "id": 1}, "watch list doesn't take id"),
                            ({"action": "remove", "id": 1, "target": "ETH", "below": 9}, "doesn't take target, below"),
                            ({"action": "add", "target": "BTC", "above": 110, "id": 1}, "watch add doesn't take id")):
            self.refused("watch", given, says)
        self.assertEqual(COMMANDS["watch"](self.t, {"action": "list", "target": None})["watches"], [])
        with self.assertRaisesRegex(TerminalError, "^watch list doesn't take id$"):
            COMMANDS["watch"](self.t, {"action": "list", "id": 1})

    def test_what_isnt_a_proper_value_is_refused_not_guessed(self):
        for command, given, says in (
                ("price", {}, "target is missing"), ("price", {"target": True}, "target should be a str"),
                ("price", {"target": "BTC", "futures": "yes"}, "futures should be a bool"),
                ("price", {"target": "BTC", "futures": 1}, "futures should be a bool"),
                ("price", {"target": "BTC", "zebra": 1, "colour": 2, "apple": 3}, "price doesn't take apple, colour, zebra"),
                ("history", {"target": "BTC", "limit": True}, "limit should be a int"),
                ("history", {"target": "BTC", "limit": "ten"}, "limit should be a int"),
                ("history", {"target": "BTC", "interval": "2h"}, "interval should be one of: 1m, 5m, 15m, 1h, 4h, 1d"),
                ("ratio", {"top": "BTC", "bottom": "QQQ", "interval": "2h"}, "interval should be one of"),
                ("odds", {"target": "BTC", "pays_on": "hit"}, "pays_on should be one of: touch, settle, decision"),
                ("book", {"target": "BTC", "usd": [5]}, "usd should be a float"),
                *(("watch", {"action": "add", "target": "BTC", "above": odd}, "above should be a float")
                  for odd in ("50,000", "nan", float("inf"), "-inf")),
                ("watch", {"action": "buy"}, "action should be one of: add, list, wait, remove"),
                ("watch", {"action": "add", "above": 110}, "what to watch"),
                ("watch", {"action": "remove"}, "which watch")):
            self.refused(command, given, says)


class Takes(unittest.TestCase):
    def test_each_command_asks_for_exactly_what_it_was_given(self):
        for command, given, asked in (
                ("find", {"query": "gold"}, mock.call.find("gold")),
                ("price", {"target": "BTC"}, mock.call.price("BTC", False)),
                ("price", {"target": "BTC", "futures": "true"}, mock.call.price("BTC", True)),
                ("price", {"target": "BTC", "futures": "false"}, mock.call.price("BTC", False)),
                ("history", {"target": "BTC"}, mock.call.history("BTC", "1d", 30, False)),
                ("history", {"target": "BTC", "interval": "1h", "limit": "7", "funding": True},
                 mock.call.history("BTC", "1h", 7, True)),
                ("book", {"target": "BTC"}, mock.call.book("BTC", None, None)),
                ("book", {"target": "BTC", "size": "2.5", "usd": 900}, mock.call.book("BTC", 2.5, 900.0)),
                ("ratio", {"top": "BTC", "bottom": "QQQ"}, mock.call.ratio("BTC", "QQQ", "1d", 30)),
                ("ratio", {"top": "BTC", "bottom": "QQQ", "interval": "4h", "limit": 9},
                 mock.call.ratio("BTC", "QQQ", "4h", 9)),
                ("options", {"target": "BTC"}, mock.call.options("BTC", None, 10, None)),
                ("options", {"target": "BTC", "expiry": "2027-01-29", "strikes": 5, "around": 60000},
                 mock.call.options("BTC", "2027-01-29", 5, 60000.0)),
                ("odds", {"target": "BTC"}, mock.call.odds("BTC", None, None, 10, None)),
                ("odds", {"target": "BTC", "by": "2026-12-31", "pays_on": "touch", "lines": 4, "around": 60000},
                 mock.call.odds("BTC", "2026-12-31", "touch", 4, 60000.0)),
                ("status", {}, mock.call.status())):
            t = mock.Mock()
            self.assertIs(COMMANDS[command](t, given), getattr(t, command).return_value)
            self.assertEqual(t.mock_calls, [asked], given)

    def test_python_uses_the_same_defaults(self):
        self.assertEqual({getattr(agent_terminal, name) for name in agent_terminal.__all__}, {Terminal, TerminalError})
        t = one_market()
        for command, module, given in (("price", "prices", {"target": "BTC"}), ("history", "history", {"target": "BTC"}),
                                       ("book", "book", {"target": "BTC"}), ("options", "options", {"target": "BTC"}),
                                       ("odds", "odds", {"target": "BTC"}),
                                       ("ratio", "ratio", {"top": "BTC", "bottom": "QQQ"})):
            with mock.patch(f"agent_terminal.{module}.{command}") as asked:
                getattr(t, command)(**given)
                COMMANDS[command](t, given)
            self.assertEqual(asked.mock_calls[0], asked.mock_calls[1], command)

    def test_dated_futures_are_shown_only_when_asked_for(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC"), market("bybit:BTC-26MAR27", "crypto:BTC", kind="future")])
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 100.0, "bybit:BTC-26MAR27": 103.0}
        for futures, prices in ((False, [100.0]), (True, [100.0, 103.0])):
            answer = COMMANDS["price"](t, {"target": "BTC", "futures": futures})
            self.assertEqual([round(row["price"], 6) for row in answer["markets"]], prices)

    def test_each_watch_action_does_its_own_job(self):
        t = one_market()

        def do(action, **given):
            return COMMANDS["watch"](t, {"action": action, **given})

        self.assertEqual(do("add", target="BTC", above="110")["rule"], "above 110.0")
        self.assertEqual(do("add", target="BTC", below=90)["rule"], "below 90.0")
        self.assertEqual([row["watch"] for row in do("list")["watches"]], [1, 2])
        self.assertEqual(do("remove", id="1"), {"removed": 1})
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 80.0}
        self.assertEqual([event["watch"] for event in do("wait", id=2, seconds=0)["events"]], [2])

    def test_a_wait_is_never_longer_than_an_hour(self):
        t = one_market()
        with mock.patch.object(watch, "wait") as wait:
            for given in ({}, {"seconds": 7.5}, {"seconds": -5}, {"seconds": 99999}):
                COMMANDS["watch"](t, {"action": "wait", "id": 4, **given})
        self.assertEqual(wait.mock_calls, [mock.call(t, 4, seconds) for seconds in (50.0, 7.5, 0, 3600)])
