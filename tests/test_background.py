"""What `agent-terminal serve` does: keeps checking, whatever goes wrong, and answers other programs on this computer."""

import contextlib
import io
import unittest
from unittest import mock

from agent_terminal import service, watch
from agent_terminal.errors import TerminalError

from .fakes import one_market


class Rounds:
    """Stands in for the event that stops the checker, so it goes round a few times without waiting."""

    def __init__(self, rounds):
        self.left, self.waited = rounds, []

    def is_set(self):
        return self.left == 0

    def wait(self, seconds):
        self.left -= 1
        self.waited.append(seconds)


class KeepsChecking(unittest.TestCase):
    def test_a_problem_it_cant_tell_anyone_about_doesnt_stop_it(self):
        class Gone(io.StringIO):
            def write(self, text):
                raise BrokenPipeError

        t = one_market()
        watch.add(t, "BTC", above=110, below=None)
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 111.0}
        rounds = [TerminalError("source_error", "It broke"), mock.DEFAULT]
        with mock.patch.object(watch, "check", wraps=watch.check, side_effect=rounds), contextlib.redirect_stdout(Gone()):
            service._look_after(t, Rounds(2))
            self.assertEqual([event["what"] for event in watch.wait(t, None, 0)["events"]], ["crossed"])
