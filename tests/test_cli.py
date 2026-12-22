import unittest

from agent_terminal.cli import parser


class CommandLine(unittest.TestCase):
    def test_every_command_has_a_place(self):
        self.assertEqual(vars(parser().parse_args(["watch", "add", "BTC", "--above", "5"]))["above"], 5.0)
        self.assertEqual(vars(parser().parse_args(["price", "TSLA", "--futures"]))["futures"], True)
