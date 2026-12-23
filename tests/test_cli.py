import contextlib
import io
import json
import unittest
from unittest import mock

from agent_terminal.cli import main, parser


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
