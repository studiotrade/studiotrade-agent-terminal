import http.client
import json
import socket
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from agent_terminal import service, watch

from .fakes import one_market


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), type("H", (service.Handler,), {"terminal": one_market()}))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def ask(self, method, path, body=None, **headers):
        link = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        link.request(method, path, body, headers)
        reply = link.getresponse()
        raw = reply.read()
        link.close()
        self.assertEqual(reply.headers["Content-Type"], "application/json")
        self.assertEqual(reply.headers["Content-Length"], str(len(raw)))
        return reply.status, json.loads(raw)

    def refused(self, *args, says="", **headers):
        code, body = self.ask(*args, **headers)
        self.assertIn(says, body["message"])
        return code, body["error"]

    def test_answers(self):
        code, body = self.ask("GET", "/v1/price?target=BTC")
        self.assertEqual((code, body["markets"][0]["price"]), (200, 100.0))

    def test_web_pages_are_refused(self):
        for headers in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}, {"Origin": "null"}):
            self.assertEqual(self.ask("GET", "/v1/status", **headers)[0], 403, headers)
            self.assertEqual(self.ask("POST", "/v1/watch", '{"action":"list"}',
                                      **{"Content-Type": "application/json", **headers})[0], 403, headers)

    def test_changes_need_a_json_post(self):
        self.assertEqual(self.ask("GET", "/v1/watch?action=list")[0], 405)
        self.assertEqual(self.ask("POST", "/v1/watch", '{"action":"list"}', **{"Content-Type": "text/plain"})[0], 400)

    def test_a_command_can_be_posted_with_or_without_details(self):
        as_json = {"Content-Type": "application/json"}
        self.assertEqual(self.ask("POST", "/v1/watch", '{"action": "list"}', **as_json), (200, {"watches": []}))
        self.assertEqual(self.ask("POST", "/v1/status", "", **as_json)[0], 200)
        port = self.server.server_address[1]
        self.assertEqual(self.ask("GET", "/v1/status", Host=f"localhost:{port}")[0], 200)
        link = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        link.putrequest("POST", "/v1/status")
        link.putheader("Content-Type", "application/json")
        link.endheaders()
        self.assertEqual(link.getresponse().status, 200)
        link.close()

    def test_a_long_answer_arrives_whole(self):
        long = {"rows": ["x" * 1000] * 5000}
        with mock.patch.object(self.server.RequestHandlerClass.terminal, "price", return_value=long):
            self.assertEqual(self.ask("GET", "/v1/price?target=BTC"), (200, long))

    def test_every_refusal_has_a_code_and_a_reason(self):
        as_json = {"Content-Type": "application/json"}
        for body, more in (("[1]", {}), ("{oops", {}), ("", {"Content-Length": "65537"}), ("", {"Content-Length": "-1"})):
            self.assertEqual(self.refused("POST", "/v1/status", body, says="JSON object", **as_json, **more),
                             (400, "bad_request"), body)
        self.assertEqual(self.refused("GET", "/v1/status", says="this computer", Origin="null"), (403, "refused"))
        self.assertEqual(self.refused("GET", "/v1/buy", says="find, price, "), (404, "not_found"))
        self.assertEqual(self.refused("GET", "/v1/watch?action=list", says="POST"), (405, "use_post"))
        self.assertEqual(self.refused("GET", "/v1/price?target=NOPE", says="NOPE"), (400, "not_found"))
        with mock.patch.object(self.server.RequestHandlerClass.terminal, "price", side_effect=KeyError("price")):
            self.assertEqual(self.refused("GET", "/v1/price?target=BTC", says="KeyError in commands.py on"), (500, "bug"))

    def test_an_add_on_that_quotes_its_settings_later_on_is_only_quoted_by_type(self):
        """Any program on the computer can ask this server, and the words of an error could hold a key."""
        for error, kind in ((ValueError("key: FAKEKEY"), "ValueError"), (SyntaxError("FAKEKEY"), "SyntaxError")):
            with mock.patch.object(self.server.RequestHandlerClass.terminal, "price", side_effect=error):
                message = self.ask("GET", "/v1/price?target=BTC")[1]["message"]
            self.assertRegex(message, rf"^Something broke: {kind} in commands\.py on line \d+$")

    def test_bad_requests_say_why(self):
        self.assertIn("target is missing", self.ask("GET", "/v1/price")[1]["message"])
        self.assertIn("doesn't take", self.ask("GET", "/v1/price?target=BTC&colour=red")[1]["message"])


class HungUp(unittest.TestCase):
    def test_a_program_that_says_its_done_asking_still_gets_its_answer(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), type("H", (service.Handler,), {"terminal": one_market()}))
        port = server.server_address[1]
        with socket.create_connection(("127.0.0.1", port), timeout=5) as link:
            link.sendall(f"GET /v1/status HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            link.shutdown(socket.SHUT_WR)
            server.handle_request()
            self.assertIn(b"200 OK", link.makefile("rb").readline())
        server.server_close()

    def test_months_of_alerts_nobody_asked_for_arrive_whole(self):
        t = one_market()
        with t.store.db as db:
            db.executemany("insert into events (watch, time, body) values (1,0,?)", [('{"what": "no_data"}',)] * 50_000)
        server = ThreadingHTTPServer(("127.0.0.1", 0), type("H", (service.Handler,), {"terminal": t}))
        server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)
        link = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        link.request("POST", "/v1/watch", '{"action": "wait", "seconds": 0}', {"Content-Type": "application/json"})
        server.handle_request()
        self.assertEqual(len(json.load(link.getresponse())["events"]), 50_000)
        link.close()
        server.server_close()

    def test_an_alert_is_kept_when_whoever_was_waiting_has_gone(self):
        t, gone = one_market(), threading.Event()
        watch.add(t, "BTC", above=110, below=None)
        venue = t.sources["bybit"]
        venue.prices, quote = {"bybit:BTCUSDT": 111.0}, venue.quote

        def once_they_have_gone(market):
            gone.wait(5)
            return quote(market)

        venue.quote = once_they_have_gone
        in_one_go = {"terminal": t, "wbufsize": 65536}
        server = ThreadingHTTPServer(("127.0.0.1", 0), type("H", (service.Handler,), in_one_go))
        server.daemon_threads = False
        link = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        link.request("POST", "/v1/watch", '{"action": "wait", "seconds": 0}', {"Content-Type": "application/json"})
        server.handle_request()
        link.close()
        gone.set()
        server.server_close()
        self.assertEqual([event["what"] for event in watch.wait(t, None, 0)["events"]], ["crossed"])
