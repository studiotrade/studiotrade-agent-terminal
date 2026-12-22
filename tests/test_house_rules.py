"""Mistakes we've made once and don't want to make again, checked in the code itself."""

import ast
import contextlib
import io
import re
import shlex
import tokenize
import unittest

from agent_terminal.cli import parser
from agent_terminal.commands import COMMANDS

from .test_promises import ROOT, SHIPPED

ASKS_SOURCES = {"agent_terminal/feed.py", "agent_terminal/catalog.py"}
LONGEST_DESCRIPTION = 420
SKILL = ROOT / "skills/agent-terminal/SKILL.md"
GUIDES = (ROOT / "AGENTS.md", SKILL)
LONGEST_GUIDE = 1100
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


def names_that_are_gone(page: str, shipped: str) -> list[str]:
    """Anything written as `one_word` on a page has to be somewhere in the code we ship."""
    return sorted({name for name in re.findall(r"`([a-z][a-z0-9_]*)`", page) if not re.search(rf"\b{name}\b", shipped)})


def refused_examples(page: str) -> list[str]:
    """Every command a page shows, if the terminal wouldn't take it."""
    refused = []
    for line in re.findall(r"^(?:\$ )?(?:\./)?agent-terminal (.+)", page, re.M):
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                parser().parse_args(shlex.split(line, comments=True))
        except SystemExit:
            refused.append(line)
    return refused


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

    def test_the_guides_for_agents_stay_short(self):
        words = sum(len(page.read_text().split("---\n", 2)[-1].split()) for page in GUIDES)
        self.assertLessEqual(words, LONGEST_GUIDE,
                             "AGENTS.md and the skill are too long together. Let the answer explain itself with a better "
                             "field name, a warning or an error message, then cut the explanation there.")

    def test_the_docs_only_name_things_that_exist(self):
        shipped = "\n".join(path.read_text() for path in SHIPPED)
        for page in (*GUIDES, ROOT / "README.md"):
            with self.subTest(page=page.name):
                self.assertEqual(names_that_are_gone(page.read_text(), shipped), [],
                                 f"{page.name} uses names the code doesn't have any more. Update the page.")
                self.assertEqual(refused_examples(page.read_text()), [],
                                 f"{page.name} shows commands the terminal refuses. Update the page.")
        self.assertEqual(names_that_are_gone("Read `old_field` and `terms`.", "terms"), ["old_field"])
        self.assertEqual(refused_examples("agent-terminal find gold\nagent-terminal find --all"), ["find --all"])

    def test_every_command_is_explained(self):
        for page, form in ((SKILL, "agent-terminal {}"), (ROOT / "README.md", "| `{}` |")):
            unexplained = [name for name in COMMANDS if form.format(name) not in page.read_text()]
            self.assertEqual(unexplained, [], f"{page.name} doesn't mention these commands. Add them.")

    def test_apps_can_load_the_skill(self):
        """Apps need the name to match the folder, and stop reading a description at 1,024 letters."""
        fields = dict(line.split(": ", 1) for line in SKILL.read_text().split("---\n")[1].splitlines())
        self.assertEqual(fields["name"], SKILL.parent.name)
        self.assertLessEqual(len(fields["description"]), 1024)
        self.assertNotIn(": ", fields["description"], "a colon and a space would break the header")
