import contextlib
import io
import json
import unittest
from unittest import mock

from agent_terminal import watch
from agent_terminal.cli import main, parser

from .fakes import one_market


class CommandLine(unittest.TestCase):
    def test_every_command_has_a_place(self):
        self.assertEqual(vars(parser().parse_args(["watch", "add", "BTC", "--above", "5"]))["above"], 5.0)
        self.assertEqual(vars(parser().parse_args(["price", "TSLA", "--futures"]))["futures"], True)

    def test_a_mistyped_command_is_answered_in_json(self):
        for typed, says in (("pric TSLA", "invalid choice: 'pric'"), ("price", "required: target"),
                            ("watch add SPY --below 2%", "invalid float value: '2%'")):
            shown = io.StringIO()
            with mock.patch("sys.argv", ["agent-terminal", *typed.split()]), contextlib.redirect_stdout(shown):
                self.assertEqual(main(), 1)
            answer = json.loads(shown.getvalue())
            self.assertEqual(answer["error"], "bad_request")
            self.assertIn(says, answer["message"])

    def test_an_alert_that_couldnt_be_shown_is_kept_for_next_time(self):
        class Gone(io.StringIO):
            def write(self, text):
                raise BrokenPipeError

        t = one_market()
        watch.add(t, "BTC", above=110, below=None)
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 111.0}
        with mock.patch("sys.argv", ["agent-terminal", "watch", "wait", "--seconds", "0"]), \
                mock.patch("agent_terminal.cli.Terminal", return_value=t), contextlib.redirect_stdout(Gone()):
            self.assertNotEqual(main(), 0)
        self.assertEqual([event["what"] for event in watch.wait(t, None, 0)["events"]], ["crossed"])
