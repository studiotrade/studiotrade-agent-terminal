import unittest

from agent_terminal.text import span


class Text(unittest.TestCase):
    def test_how_long_ago_is_said_in_the_unit_that_fits(self):
        for seconds, says in ((45, "45 seconds"), (89, "89 seconds"), (100, "2 minutes"), (5000, "83 minutes"),
                              (7200, "2 hours"), (100000, "28 hours"), (200000, "2 days")):
            self.assertEqual(span(seconds), says)
