"""Mistakes we've made once and don't want to make again, checked in the code itself."""

import ast
import unittest

from .test_promises import ROOT, SHIPPED

ASKS_SOURCES = {"agent_terminal/feed.py", "agent_terminal/catalog.py"}


def goes_around_the_feed(name: str, code: str) -> list[str]:
    return [f"{name}:{node.lineno} asks a source directly. Use feed.py, which turns bundles into the price of one."
            for node in ast.walk(ast.parse(code))
            if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "sources"
            and name not in ASKS_SOURCES]


class HouseRules(unittest.TestCase):
    def test_prices_only_come_in_through_the_feed(self):
        self.assertTrue(goes_around_the_feed("agent_terminal/new.py", "terminal.sources[market.source].quote(market)"))
        problems = [problem for path in SHIPPED
                    for problem in goes_around_the_feed(str(path.relative_to(ROOT)), path.read_text())]
        self.assertEqual(problems, [], "\n" + "\n".join(problems))
