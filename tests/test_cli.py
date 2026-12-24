import contextlib
import io
import json
import os
import re
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_terminal import __version__, watch
from agent_terminal.cli import main, parser
from agent_terminal.commands import COMMANDS

from .fakes import one_market
from .test_promises import ROOT

INVENTED_KEYS = {"alpaca": {"key": "PK-INVENTED", "secret": "invented"}}


def run(typed, terminal=None):
    """What someone who types this gets back: the exit code and what's shown."""
    shown = io.StringIO()
    fakes = [mock.patch("agent_terminal.cli.Terminal", return_value=terminal)] if terminal else []
    with contextlib.ExitStack() as stack:
        for change in (*fakes, mock.patch("sys.argv", ["__main__.py", *typed.split()])):
            stack.enter_context(change)
        stack.enter_context(contextlib.redirect_stdout(shown))
        code = main()
    return code, shown.getvalue()


class CommandLine(unittest.TestCase):
    def test_every_command_has_a_place(self):
        self.assertEqual(vars(parser().parse_args(["watch", "add", "BTC", "--above", "5"]))["above"], 5.0)
        self.assertEqual(vars(parser().parse_args(["price", "TSLA", "--futures"]))["futures"], True)

    def test_an_answer_is_json_and_a_failure_says_so_in_the_exit_code(self):
        t = one_market()
        code, shown = run("price BTC", t)
        self.assertEqual((code, json.loads(shown)["markets"][0]["price"]), (0, 100.0))
        code, shown = run("watch add BTC --above 110", t)
        self.assertEqual((code, json.loads(shown)["rule"]), (0, "above 110.0"))
        code, shown = run("watch remove --id 2", t)
        self.assertEqual((code, json.loads(shown)), (1, {"error": "not_found", "message": "No active watch 2"}))
        with mock.patch.object(t, "price", side_effect=KeyError("FAKEKEY")):
            code, shown = run("price BTC", t)
        self.assertEqual((code, json.loads(shown)["error"]), (1, "bug"))
        self.assertRegex(json.loads(shown)["message"], r"^Something broke: KeyError in commands\.py on line \d+$")
        with mock.patch.object(t, "price", side_effect=KeyboardInterrupt):
            self.assertEqual(run("price BTC", t), (130, ""))

    def test_serve_and_mcp_start_the_right_thing(self):
        t = one_market()
        with mock.patch("agent_terminal.service.serve") as serve, mock.patch("agent_terminal.mcp.run") as mcp:
            self.assertEqual((run("serve", t), run("serve --port 9000", t)), ((0, ""), (0, "")))
            self.assertEqual((serve.mock_calls, mcp.mock_calls), ([mock.call(t, 8125), mock.call(t, 9000)], []))
            self.assertEqual(run("mcp", t), (0, ""))
            self.assertEqual((len(serve.mock_calls), mcp.mock_calls), (2, [mock.call(t)]))

    def test_help_explains_every_command_and_option(self):
        def helped(typed):
            shown = io.StringIO()
            wide = mock.patch.dict(os.environ, {"COLUMNS": "500"})
            with wide, self.assertRaises(SystemExit) as left, contextlib.redirect_stdout(shown):
                parser().parse_args(typed.split())
            self.assertEqual(left.exception.code, 0)
            page = re.sub(r"\s+", " ", shown.getvalue())
            self.assertNotIn("~", page)
            return page

        self.assertEqual(helped("--version"), f"{__version__} ")
        everything = helped("--help")
        for says in ("A trading terminal for AI agents", *(command.about for command in COMMANDS.values()),
                     "serve Keep checking watches", "mcp Run as an MCP server"):
            self.assertIn(says, everything)
        for command in COMMANDS.values():
            page = helped(f"{command.name} --help")
            for says in (command.about, *(arg.about for arg in command.args)):
                self.assertIn(says, page)
        self.assertIn("How many rows, up to 1000 (default 30)", helped("history --help"))
        self.assertIn("{add,list,wait,remove}", helped("watch --help"))
        self.assertNotIn("(default False)", helped("history --help"))
        self.assertNotIn("(default None)", helped("book --help"))

    def test_python_can_run_the_folder(self):
        with mock.patch("sys.argv", ["agent-terminal", "pric"]), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit) as left:
            runpy.run_module("agent_terminal", run_name="__main__")
        self.assertEqual(left.exception.code, 1)
        self.assertIn(f'version = "{__version__}"', (ROOT / "pyproject.toml").read_text())

    def test_a_mistyped_command_is_answered_in_json(self):
        for typed, says in (("pric TSLA", "invalid choice: 'pric'"), ("price", "required: target"),
                            ("watch add SPY --below 2%", "invalid float value: '2%'"), ("", "required: command"),
                            ("history", "See: agent-terminal history --help"), ("serve --port x", "invalid int value: 'x'")):
            code, shown = run(typed)
            answer = json.loads(shown)
            self.assertEqual((code, answer["error"]), (1, "bad_request"))
            self.assertIn(says, answer["message"])

    def test_an_alert_that_couldnt_be_shown_is_kept_for_next_time(self):
        class Gone(io.StringIO):
            def flush(self):
                raise BrokenPipeError

        t = one_market()
        watch.add(t, "BTC", above=110, below=None)
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 111.0}
        with mock.patch("sys.argv", ["agent-terminal", "watch", "wait", "--seconds", "0"]), \
                mock.patch("agent_terminal.cli.Terminal", return_value=t), contextlib.redirect_stdout(Gone()):
            self.assertEqual(main(), 1)
        self.assertEqual([event["what"] for event in watch.wait(t, None, 0)["events"]], ["crossed"])


class Settings(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, {
            "AGENT_TERMINAL_HOME": str(self.folder), "ALPACA_KEY": "", "ALPACA_SECRET": ""}))

    def status_with(self, text, mode):
        path = self.folder / "config.json"
        path.write_text(text)
        path.chmod(mode)
        code, shown = run("status")
        return code, json.loads(shown)

    def alpaca(self, status):
        return next(row for row in status["sources"] if row["source"] == "alpaca")

    def test_keys_are_only_read_from_a_file_nobody_else_can_open(self):
        for mode in (0o644, 0o640, 0o604, 0o620, 0o601):
            code, answer = self.status_with(json.dumps(INVENTED_KEYS), mode)
            self.assertEqual((code, answer["error"]), (1, "unsafe_config"), oct(mode))
            self.assertIn(f"chmod 600 {self.folder / 'config.json'}", answer["message"])
        for mode in (0o600, 0o400, 0o700):
            code, answer = self.status_with(json.dumps(INVENTED_KEYS), mode)
            self.assertEqual((code, self.alpaca(answer)["ready"]), (0, None), oct(mode))
            self.folder.joinpath("config.json").chmod(0o600)

    def test_a_config_it_cant_read_is_refused_without_showing_whats_in_it(self):
        code, answer = self.status_with('{"alpaca": {"key": "PK-INVENTED"', 0o600)
        self.assertEqual((code, answer["error"]), (1, "bad_config"))
        self.assertIn(str(self.folder / "config.json"), answer["message"])
        self.assertNotIn("PK-INVENTED", answer["message"])

    def test_it_works_with_no_config_and_reports_a_broken_add_on(self):
        (self.folder / "sources").mkdir()
        (self.folder / "sources/mine.py").write_text("raise KeyError('mine')")
        code, shown = run("status")
        answer = json.loads(shown)
        self.assertEqual((code, answer["data_folder"]), (0, str(self.folder)))
        self.assertFalse(self.alpaca(answer)["ready"])
        self.assertEqual(answer["broken_sources"], [
            {"source": "mine", "file": str(self.folder / "sources/mine.py"), "problem": "KeyError on line 1"}])
        self.assertTrue((self.folder / "terminal.db").exists())
