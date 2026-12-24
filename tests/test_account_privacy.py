"""A key, a secret and an account number are planted everywhere Bybit could put them. They have to appear nowhere."""

import contextlib
import http.client
import io
import json
import threading
import traceback
import unittest
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from agent_terminal import cli, mcp, net, service
from agent_terminal.commands import COMMANDS, Command
from agent_terminal.errors import TerminalError, what_broke
from agent_terminal.portfolio import portfolio
from agent_terminal.sources import bybit_account, load_sources

from . import live
from .fake_account import KEY, PLANTED, PRIVATE, SECRET, SETTINGS, TWO_ACCOUNTS, UID, Exchange, coin, order, position
from .test_portfolio import account_terminal

ADDRESSES = (bybit_account.KEY_INFO, bybit_account.BALANCES, bybit_account.FUNDING, bybit_account.POSITIONS,
             bybit_account.ORDERS)
TROUBLES = (
    TerminalError("source_error", PLANTED, uid=UID), TerminalError("bad_key", PLANTED), TerminalError(PLANTED, PLANTED),
    ValueError(PLANTED), KeyError(PLANTED), OSError(5, PLANTED, PLANTED), PLANTED, [PLANTED], {PLANTED: PLANTED},
    *({"retCode": code, "retMsg": PLANTED, "result": {"uid": UID}, "retExtInfo": PLANTED, "time": 1000}
      for code in (10003, 33004, 987, PLANTED, [PLANTED], None)),
    *({"retCode": 0, "retMsg": PLANTED, "time": time, "result": result}
      for time in (1000, PLANTED, 1e300)
      for result in (PLANTED, [PLANTED], None, {}, {"list": PLANTED}, {"list": [PLANTED]}, {"balance": [{"coin": PLANTED}]},
                     {"list": [{"totalEquity": PLANTED, "accountMMRate": "0", "coin": [coin(PLANTED, PLANTED, PLANTED)]}]},
                     {"list": [position(size=PLANTED)], "nextPageCursor": PLANTED},
                     {"list": [position(PLANTED)], "nextPageCursor": ""},
                     {"list": [order(createdTime=PLANTED, stopOrderType=PLANTED)], "nextPageCursor": ""},
                     {"list": [order(side=PLANTED, orderType=PLANTED)], "nextPageCursor": PLANTED})))


class Nowhere(unittest.TestCase):
    def setUp(self):
        self.exchange = Exchange()
        self.exchange.positions = {"USDT": [position(note=PLANTED)]}
        self.exchange.orders = {"USDT": [order(stopOrderType=PLANTED)]}

    def clean(self, shown, where):
        for secret in PRIVATE:
            self.assertNotIn(secret, shown, where)

    def fetch_for_real(self, url, headers=None):
        """Anything about an account goes the real way. Public lists stay invented."""
        return self.exchange(url) if headers is None else net.fetch_json(url, headers=headers)

    def everything_shown(self, t):
        """Each way an answer or an error gets out."""
        try:
            yield "python", repr(t.portfolio())
        except TerminalError as error:
            yield "exception", "".join(traceback.TracebackException.from_exception(error, capture_locals=True).format())
            yield "exception details", repr((error, error.args, vars(error), error.__context__, error.__cause__))
        yield "status", repr(t.status())
        yield "mcp", json.dumps(mcp.answer(t, {"id": 1, "method": "tools/call", "params": {"name": "portfolio"}}))
        with mock.patch.object(cli, "Terminal", return_value=t), mock.patch("sys.argv", ["agent-terminal", "portfolio"]), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            cli.main()
        self.assertTrue(json.loads(out.getvalue()))
        yield "command line", out.getvalue() + err.getvalue()
        for saved in Path(t.store.path).parent.iterdir():
            yield saved.name, saved.read_bytes().decode("latin-1")
        yield "objects", repr([vars(source) for source in t.sources.values()]) + repr(vars(t))
        t.store.db.close()

    def test_whatever_bybit_says(self):
        for address in ADDRESSES:
            for trouble in TROUBLES:
                self.exchange.trouble = {address: trouble}
                for where, shown in self.everything_shown(account_terminal(self.exchange)):
                    self.clean(shown, (where, address, trouble))

    def test_when_all_is_well(self):
        t = account_terminal(self.exchange)
        self.assertEqual(len(t.portfolio()["orders"]), 1)
        for where, shown in self.everything_shown(t):
            self.clean(shown, where)

    def test_when_the_settings_are_wrong(self):
        good = SETTINGS["accounts"]["main"]
        for wrong in ({**good, "uid": f"{UID}x"}, {**good, "key": [KEY]}, PLANTED, [PLANTED], {**good, "secret": ""}):
            for where, shown in self.everything_shown(account_terminal(self.exchange, {"accounts": {"main": wrong}})):
                self.clean(shown, (where, wrong))

    def test_when_an_account_is_named_after_a_key_or_a_secret(self):
        good = SETTINGS["accounts"]["main"]
        for name in (KEY, SECRET):
            for accounts in ({name: good}, {name: TWO_ACCOUNTS["accounts"]["second"], "main": good}):
                t = account_terminal(self.exchange, {"accounts": accounts})
                for where, shown in self.everything_shown(t):
                    self.clean(shown, where)
                asked = mcp.answer(t, {"id": 1, "method": "tools/call", "params": {
                    "name": "portfolio", "arguments": {"account": "typo"}}})
                self.assertIn("choices", json.dumps(asked))
                self.clean(json.dumps(asked), "choices")

    def test_a_key_or_a_secret_given_as_the_account(self):
        """It may have spaces around it, or be mistyped, so nothing that was typed is repeated."""
        t = account_terminal(self.exchange)
        for typed in (KEY, SECRET, f" {KEY} ", f"{SECRET}\n", KEY.lower()):
            with self.assertRaises(TerminalError) as caught:
                t.portfolio(typed)
            answer = mcp.answer(t, {"id": 1, "method": "tools/call", "params": {
                "name": "portfolio", "arguments": {"account": typed}}})
            with mock.patch.object(cli, "Terminal", return_value=t), \
                    mock.patch("sys.argv", ["agent-terminal", "portfolio", "--account", typed]), \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
                cli.main()
            for shown in (json.dumps(caught.exception.as_dict()), json.dumps(answer), out.getvalue() + err.getvalue()):
                self.assertIn("no account with that name", shown)
                self.assertNotIn(typed.strip(), shown)

    def test_it_says_where_our_own_code_broke(self):
        with self.assertRaisesRegex(TerminalError, r"reading the accounts: AttributeError in feed\.py on line \d+$"):
            portfolio(None, None)
        self.assertEqual(what_broke(ValueError(PLANTED)), "ValueError")

    def test_when_our_own_code_breaks(self):
        """Only the kind of error and the line it came through are shown, never what it says."""
        for place in ("_exposure", "_warnings", "_account"):
            with mock.patch(f"agent_terminal.portfolio.{place}", side_effect=ValueError(PLANTED)):
                for where, shown in self.everything_shown(account_terminal(self.exchange)):
                    if where in ("mcp", "command line"):
                        self.assertIn("Something broke while reading the accounts: ValueError", shown)
                        self.assertRegex(shown, r'error\\?": \\?"bug\\?"')
                    self.clean(shown, (where, place))

    def test_the_real_way_out_to_the_internet(self):
        """A venue's own words come back in the body of an error, and Python repeats a header it can't send."""
        refusal = urllib.error.HTTPError("https://api.bybit.com/" + UID, 401, PLANTED, http.client.HTTPMessage(),
                                         io.BytesIO(PLANTED.encode()))
        self.addCleanup(refusal.close)
        for problem in (refusal, OSError(PLANTED), ValueError(PLANTED)):
            with mock.patch.object(net._opener, "open", side_effect=problem):
                for where, shown in self.everything_shown(account_terminal(self.fetch_for_real)):
                    self.clean(shown, (where, problem))

    def test_a_key_that_cant_be_sent(self):
        settings = {"accounts": {"main": {"key": KEY + "\n", "secret": SECRET, "uid": UID}}}
        with mock.patch("socket.create_connection", side_effect=AssertionError("nothing should be sent")):
            for where, shown in self.everything_shown(account_terminal(self.fetch_for_real, settings)):
                self.clean(shown, where)


class TheLocalServer(unittest.TestCase):
    def ask(self, t, method, path, body=None):
        server = ThreadingHTTPServer(("127.0.0.1", 0), type("H", (service.Handler,), {"terminal": t}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            link = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            link.request(method, path, body, {"Content-Type": "application/json"} if body else {})
            reply = link.getresponse()
            status, answer = reply.status, json.loads(reply.read())
            link.close()
            return status, answer
        finally:
            server.shutdown()
            server.server_close()

    def test_it_doesnt_answer_for_an_account(self):
        exchange = Exchange()
        t = account_terminal(exchange, TWO_ACCOUNTS)
        for request in (("GET", "/v1/portfolio"), ("GET", "/v1/portfolio?account=main"), ("POST", "/v1/portfolio", "{}"),
                        ("POST", "/v1/portfolio", '{"account": "main"}'), ("POST", "/v1/portfolio", '{"nonsense": 1}')):
            code, body = self.ask(t, *request)
            self.assertEqual((code, body["error"]), (403, "private"), request)
            self.assertIn("agent-terminal portfolio", body["message"])
        self.assertEqual(exchange.asked, [])

    def test_its_the_kind_of_command_that_counts_and_not_its_name(self):
        ran = mock.Mock()
        secret = Command("diary", "Private things.", [], ran, private=True)
        with mock.patch.dict(COMMANDS, {"diary": secret}):
            self.assertEqual(self.ask(account_terminal(Exchange()), "GET", "/v1/diary")[0], 403)
        ran.assert_not_called()

    def test_it_doesnt_offer_it_either(self):
        message = self.ask(account_terminal(Exchange()), "GET", "/v1/nope")[1]["message"]
        self.assertIn("price", message)
        self.assertNotIn("portfolio", message)

    def test_everything_else_does(self):
        t = account_terminal(Exchange())
        self.assertEqual(self.ask(t, "GET", "/v1/status")[0], 200)
        answer = mcp.answer(t, {"id": 1, "method": "tools/call", "params": {"name": "portfolio"}})
        self.assertFalse(answer["result"]["isError"])


class TheLiveCheck(unittest.TestCase):
    def test_it_never_has_a_key_to_an_account(self):
        settings = {"bybit": SETTINGS, "alpaca": {"key": "PK1", "secret": "x"}, "odd": "text"}
        with mock.patch.object(live, "load_config", return_value=settings):
            sources = live.public_sources()
        self.assertEqual([source.accounts() for source in sources.values()], [[]] * len(sources))
        self.assertEqual(sources["alpaca"].config, settings["alpaca"])
        self.assertEqual(load_sources(settings)[0]["bybit"].accounts(), ["main"])
