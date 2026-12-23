"""Losing an alert is worse than sending it twice, so it only counts as passed on once the answer has been written."""

import contextlib
import http.client
import io
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from agent_terminal import mcp, service, watch
from agent_terminal.cli import main
from agent_terminal.errors import TerminalError
from agent_terminal.store import Store

from .fakes import hear, one_market

WAIT = {"action": "wait", "seconds": 0}


class Screen(io.StringIO):
    """Where an answer is written. Something can happen at the moment it gets there."""

    def __init__(self, happens=lambda: None):
        super().__init__()
        self.happens = happens

    def flush(self):
        self.happens()


class PassingOn(unittest.TestCase):
    def setUp(self):
        self.t = one_market()
        watch.add(self.t, "BTC", above=110, below=None)
        self.t.clock.now += 5
        self.t.sources["bybit"].prices = {"bybit:BTCUSDT": 111.0}

    def type(self, screen):
        with mock.patch("sys.argv", ["agent-terminal", "watch", "wait", "--seconds", "0"]), \
                mock.patch("agent_terminal.cli.Terminal", return_value=self.t), contextlib.redirect_stdout(screen):
            code = main()
        return code, screen.getvalue() if screen else ""

    def waiting(self):
        """What the next one to wait would get, with nothing marked as passed on."""
        try:
            return [(event["event"], event["what"]) for event in watch.wait(self.t, None, 0)["events"]]
        except TerminalError:
            return []

    def test_a_program_that_stops_before_passing_it_on_doesnt_lose_it(self):
        first = watch.wait(self.t, None, 0)["events"]
        self.assertEqual([event["what"] for event in first], ["crossed"])
        self.assertEqual(watch.wait(self.t, None, 0)["events"], first, "it comes again, with the same number")

    def test_an_answer_with_nothing_in_it_doesnt_count_for_an_alert_that_got_lost_before(self):
        watch.add(self.t, "BTC", above=200, below=None)
        self.assertEqual(self.waiting(), [(1, "crossed")])
        self.assertEqual(hear(self.t, 2)["events"], [])
        self.assertEqual(self.waiting(), [(1, "crossed")])

    def test_stopping_it_while_it_writes_the_answer_doesnt_lose_it(self):
        def stopped():
            raise KeyboardInterrupt

        self.assertEqual(self.type(Screen(stopped))[0], 130)
        self.assertEqual(self.waiting(), [(1, "crossed")])

    def test_an_answer_with_nowhere_to_go_doesnt_lose_it(self):
        self.assertEqual(self.type(None)[0], 0)
        self.assertEqual(self.waiting(), [(1, "crossed")])

    def test_once_its_written_it_doesnt_come_again_whichever_way_you_ask(self):
        def over_http():
            server = ThreadingHTTPServer(("127.0.0.1", 0), type("H", (service.Handler,), {"terminal": self.t}))
            server.daemon_threads = False
            link = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            link.request("POST", "/v1/watch", json.dumps(WAIT), {"Content-Type": "application/json"})
            server.handle_request()
            answer = link.getresponse().read().decode()
            link.close()
            server.server_close()
            return answer

        def over_mcp():
            out = io.StringIO()
            ask = {"id": 1, "method": "tools/call", "params": {"name": "watch", "arguments": WAIT}}
            mcp.run(self.t, [json.dumps(ask)], out)
            return out.getvalue()

        for ask in (lambda: self.type(Screen())[1], over_http, over_mcp):
            self.setUp()
            self.assertIn("crossed", ask())
            self.assertEqual(self.waiting(), [])

    def test_failing_to_save_that_it_was_passed_on_leaves_the_answer_alone(self):
        def breaks():
            with Store(self.t.store.path).db as db:
                db.execute("alter table events rename to elsewhere")

        code, shown = self.type(Screen(breaks))
        self.assertEqual((code, json.loads(shown)["events"][0]["what"]), (0, "crossed"))

    def test_an_alert_another_program_makes_mid_look_isnt_answered_with_nothing_to_watch(self):
        """That answer would tell an agent to stop waiting, with its alert still sitting there."""
        for moment in ("count(*) from watches", "from events"):
            with self.subTest(moment):
                self.setUp()
                looked = []

                def someone_else_checks(statement, moment=moment, looked=looked):
                    if moment in statement and not looked:
                        looked.append(True)
                        other = threading.Thread(target=watch.check, args=(self.t,))
                        other.start()
                        other.join()

                self.t.store.save("beat", {"time": self.t.now()})
                self.t.store.db.set_trace_callback(someone_else_checks)
                self.addCleanup(self.t.store.db.set_trace_callback, None)
                answer = watch.wait(self.t, None, 0)
                self.assertEqual(([event["what"] for event in answer["events"]], answer["still_watching"]), (["crossed"], 0))
                self.assertEqual(looked, [True])
