"""Mistakes we've made once and don't want to make again, checked in the code itself."""

import ast
import io
import tokenize
import unittest

from .test_promises import ROOT, SHIPPED

ASKS_SOURCES = {"agent_terminal/feed.py", "agent_terminal/catalog.py"}
LONGEST_DESCRIPTION = 420
OURS = [*SHIPPED, *sorted((ROOT / "tests").rglob("*.py"))]


def goes_around_the_feed(name: str, code: str) -> list[str]:
    return [f"{name}:{node.lineno} asks a source directly. Use feed.py, which turns bundles into the price of one."
            for node in ast.walk(ast.parse(code))
            if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "sources"
            and name not in ASKS_SOURCES]


def comments(name: str, code: str) -> list[str]:
    """Comments go stale, nothing enforces them, and they're where shortcuts get excused."""
    return [f"{name}:{token.start[0]} has a comment. Say it with a better name or a type, or turn it into a check. "
            "If it's a fact about the outside world, put it in the name of a test."
            for token in tokenize.generate_tokens(io.StringIO(code).readline)
            if token.type == tokenize.COMMENT and not token.string.startswith("#!")]


def long_descriptions(name: str, code: str) -> list[str]:
    return [f"{name} has a description of {len(text)} letters. Keep it under {LONGEST_DESCRIPTION}, or simplify the code."
            for node in ast.walk(ast.parse(code))
            if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef)
            and len(text := ast.get_docstring(node) or "") > LONGEST_DESCRIPTION]


class HouseRules(unittest.TestCase):
    def check(self, rule, files, bad: str) -> None:
        self.assertTrue(rule("agent_terminal/new.py", bad), "the rule should catch this")
        problems = [problem for path in files for problem in rule(str(path.relative_to(ROOT)), path.read_text())]
        self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_prices_only_come_in_through_the_feed(self):
        self.check(goes_around_the_feed, SHIPPED, "terminal.sources[market.source].quote(market)")

    def test_no_comments(self):
        self.check(comments, OURS, "timeout = 0  # quick fix, tidy up later")

    def test_descriptions_stay_short(self):
        self.check(long_descriptions, OURS, f'"""{"This is fine because. " * 30}"""')
