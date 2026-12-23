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
