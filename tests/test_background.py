"""What `agent-terminal serve` does: keeps checking, whatever goes wrong, and answers other programs on this computer."""

import contextlib
import http.client
import io
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from agent_terminal import service, watch
from agent_terminal.errors import TerminalError

from .fakes import NIGHT, one_market


class Rounds:
    """Stands in for the event that stops the checker, so it goes round a few times without waiting."""

    def __init__(self, rounds):
        self.left, self.waited = rounds, []

    def is_set(self):
        return self.left == 0

    def wait(self, seconds):
        self.left -= 1
        self.waited.append(seconds)


class Shown(io.StringIO):
    """What a program reading along has been sent so far."""

    sent = ""

    def flush(self):
        self.sent = self.getvalue()


class KeepsChecking(unittest.TestCase):
    def test_a_problem_it_cant_tell_anyone_about_doesnt_stop_it(self):
        class Gone(io.StringIO):
            def write(self, text):
                raise BrokenPipeError

        t = one_market()
        watch.add(t, "BTC", above=110, below=None)
        t.sources["bybit"].prices = {"bybit:BTCUSDT": 111.0}
        rounds = [TerminalError("source_error", "It broke"), mock.DEFAULT]
        with mock.patch.object(watch, "check", wraps=watch.check, side_effect=rounds), contextlib.redirect_stdout(Gone()):
            service._look_after(t, Rounds(2))
            self.assertEqual([event["what"] for event in watch.wait(t, None, 0)["events"]], ["crossed"])

    def test_it_looks_every_five_seconds_and_says_what_went_wrong(self):
        t, rounds, shown = one_market(), Rounds(3), Shown()
        with mock.patch.object(watch, "check", side_effect=[None, KeyError("FAKEKEY"), None]) as checked, \
                contextlib.redirect_stdout(shown):
            service._look_after(t, rounds)
        self.assertEqual((checked.call_count, rounds.waited), (3, [5, 5, 5]))
        self.assertRegex(shown.sent, r"\AProblem while checking watches: KeyError in service\.py on line \d+\n\Z")

    def test_only_alerts_handed_over_long_ago_are_forgotten(self):
        t = one_market()
        with t.store.db as db:
            for number, days in ((1, 91), (2, 89), (3, None)):
                db.execute("insert into events (id, watch, time, body, delivered) values (?, 1, 0, '{}', ?)",
                           (number, None if days is None else NIGHT - days * 86400))
        service._look_after(t, Rounds(1))
        self.assertEqual([row["id"] for row in t.store.db.execute("select id from events order by id")], [2, 3])


class Serve(unittest.TestCase):
    def serve(self, t, meanwhile):
        """Runs it for real on a free port, does something meanwhile, then presses Ctrl-C."""
        run = ThreadingHTTPServer.serve_forever

        def until_interrupted(server):
            running = threading.Thread(target=run, args=(server, 0.001))
            running.start()
            try:
                meanwhile(server)
            finally:
                server.shutdown()
                running.join()
            raise KeyboardInterrupt

        shown = Shown()
        with mock.patch.object(ThreadingHTTPServer, "serve_forever", until_interrupted), \
                mock.patch.object(watch, "CHECK_EVERY_SECONDS", 0.01), contextlib.redirect_stdout(shown):
            service.serve(t, 0)
            for thread in threading.enumerate():
                if "(_look_after)" in thread.name:
                    thread.join(1)
                    self.assertFalse(thread.is_alive(), "it has to stop checking too")
        return shown.sent

    def test_it_checks_and_answers_until_its_stopped(self):
        def ask(server, path, body=None):
            link = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
            link.request("POST" if body else "GET", path, body and json.dumps(body), {"Content-Type": "application/json"})
            answer = json.loads(link.getresponse().read())
            link.close()
            return answer

        def meanwhile(server):
            seen.append(server.server_address)
            checking = [thread.daemon for thread in threading.enumerate() if "(_look_after)" in thread.name]
            self.assertEqual((server.daemon_threads, checking), (True, [True]), "Ctrl-C doesn't wait for anyone")
            looked.wait(5)
            seen.append(ask(server, "/v1/status")["background"])
            t.sources["bybit"].prices = {"bybit:BTCUSDT": 111.0}
            seen.append(ask(server, "/v1/watch", {"action": "wait", "seconds": 15})["events"][0]["what"])

        t, seen, looked, checked = one_market(), [], threading.Event(), watch.checked

        def saved(terminal, silent):
            checked(terminal, silent)
            looked.set()

        watch.add(t, "BTC", above=110, below=None)
        with mock.patch.object(watch, "checked", saved):
            shown = self.serve(t, meanwhile)
        self.assertEqual(seen[0][0], "127.0.0.1", "nobody else on the network can reach it")
        self.assertEqual(seen[1:], [
            {"checking": True, "active_watches": 1, "last_checked": "2026-12-22T08:22:00Z"}, "crossed"])
        self.assertIn("/v1/status", shown)
        with self.assertRaises(ConnectionRefusedError):
            http.client.HTTPConnection(*seen[0], timeout=5).connect()

    def test_a_port_thats_taken_is_an_answer_not_a_crash(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), service.Handler) as other, self.assertRaises(TerminalError) as caught:
            service.serve(one_market(), other.server_address[1])
        self.assertEqual(caught.exception.code, "port_in_use")
        self.assertIn(str(other.server_address[1]), str(caught.exception))
