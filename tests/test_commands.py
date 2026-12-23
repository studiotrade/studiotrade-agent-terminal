"""What every way in shares: what each command takes, and what it refuses instead of guessing."""

import unittest

from agent_terminal import watch
from agent_terminal.commands import COMMANDS
from agent_terminal.errors import TerminalError

from .fakes import one_market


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
        for given, says in (({"action": "wait", "target": "BTC"}, "watch wait doesn't take target"),
                            ({"action": "list", "id": 1}, "watch list doesn't take id"),
                            ({"action": "remove", "id": 1, "target": "ETH", "below": 9}, "doesn't take target, below"),
                            ({"action": "add", "target": "BTC", "above": 110, "id": 1}, "watch add doesn't take id")):
            self.refused("watch", given, says)
        self.assertEqual(COMMANDS["watch"](self.t, {"action": "list", "target": None})["watches"], [])
