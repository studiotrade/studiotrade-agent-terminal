import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from agent_terminal import service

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
        return reply.status, json.loads(reply.read())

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

    def test_bad_requests_say_why(self):
        self.assertIn("target is missing", self.ask("GET", "/v1/price")[1]["message"])
        self.assertIn("doesn't take", self.ask("GET", "/v1/price?target=BTC&colour=red")[1]["message"])
