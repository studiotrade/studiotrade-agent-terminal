import gzip
import http.client
import io
import tracemalloc
import unittest
import urllib.error
from unittest import mock

from agent_terminal import net
from agent_terminal.errors import TerminalError
from agent_terminal.sources import base

PAGE = "https://example.com/prices?of=BTC"
TABLE = b"Date,10 Yr\n12/21/2026,4.125\n"


class Line:
    """The other end of a connection, which sends what it's told and hangs up."""

    def __init__(self, sent):
        self.sent = sent

    def makefile(self, how):
        return io.BytesIO(self.sent)


def answer(raw, *headers, length=None):
    """`length` is how long the venue says it is, for when that isn't true."""
    said = [f"Content-Length: {len(raw) if length is None else length}", *headers]
    return parsed(b"HTTP/1.1 200 OK\r\n" + "\r\n".join(said).encode() + b"\r\n\r\n" + raw)


def parsed(sent):
    made = http.client.HTTPResponse(Line(sent))
    made.begin()
    return made


class Web(unittest.TestCase):
    def ask(self, *answers, fetch=net.fetch_text, **request):
        """A number is an error the venue answers with."""
        replies = [urllib.error.HTTPError(PAGE, one, "", {}, None) if isinstance(one, int) else one for one in answers]
        with (mock.patch.object(net._opener, "open", side_effect=replies) as self.opened,
              mock.patch.object(net.time, "sleep") as self.slept):
            return fetch(PAGE, **request)

    def refused(self, *answers, **more):
        with self.assertRaises(TerminalError) as caught:
            self.ask(*answers, **more)
        self.assertIn("example.com", str(caught.exception))
        return caught.exception.code, str(caught.exception)


class Answers(Web):
    def test_unpacks_what_the_venue_packed(self):
        packed = answer(gzip.compress(TABLE), "Content-Encoding: gzip")
        self.assertEqual((self.ask(packed), self.ask(answer(TABLE))), (TABLE.decode(), TABLE.decode()))

    def test_an_answer_that_stops_partway_is_never_used(self):
        """Half a table looks like a whole one with a wrong last number: 4.125 becomes 4.12."""
        packed, pieces = gzip.compress(TABLE), b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1c\r\n"
        partway, unread = "stopped partway through its answer", "Couldn't read an answer"
        for name, cut, says in (("plain", answer(TABLE[:-2], length=len(TABLE)), partway),
                                ("packed", answer(packed[:-9], "Content-Encoding: gzip"), partway),
                                ("in pieces", parsed(pieces + TABLE[:-2]), unread)):
            with self.subTest(name):
                code, words = self.refused(cut)
                self.assertEqual(code, "source_error")
                self.assertIn(says, words)

    def test_something_that_isnt_a_web_answer_is_an_error(self):
        self.assertEqual(self.refused(http.client.BadStatusLine("nonsense"))[0], "source_error")

    def test_the_most_it_takes_is_the_limit_packed_or_not(self):
        with mock.patch.object(net, "MAX_BYTES", 1000):
            for pack, how in ((bytes, ()), (gzip.compress, ("Content-Encoding: gzip",))):
                self.assertEqual(self.ask(answer(pack(b"x" * 1000), *how)), "x" * 1000)
                for size in (1001, 5000):
                    code, words = self.refused(answer(pack(b"x" * size), *how))
                    self.assertEqual(code, "source_error")
                    self.assertIn("too much", words)

    def test_something_small_that_unpacks_to_something_huge_doesnt_fill_the_memory(self):
        bomb = answer(gzip.compress(bytes(2_000_000)), "Content-Encoding: gzip")
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        with mock.patch.object(net, "MAX_BYTES", 1000):
            self.refused(bomb)
        self.assertLess(tracemalloc.get_traced_memory()[1], 1_000_000)

    def test_something_broken_is_refused(self):
        code, words = self.refused(answer(b"not packed at all", "Content-Encoding: gzip"))
        self.assertEqual(code, "source_error")
        self.assertIn("unpacked", words)


class Asking(Web):
    def sent(self, **request):
        self.ask(answer(b"hello"), **request)
        asked, = self.opened.call_args.args
        return asked.get_method(), asked.full_url, asked.data, dict(asked.header_items()), self.opened.call_args.kwargs

    def test_what_a_venue_is_sent(self):
        ours = {"User-agent": "studiotrade-agent-terminal", "Content-type": "application/json", "Accept-encoding": "gzip"}
        self.assertEqual(self.sent(), ("GET", PAGE, None, ours, {"timeout": 12}))
        self.assertEqual(self.sent(body={}, headers={"Apca-key": "PKEXAMPLE"}, timeout=3),
                         ("POST", PAGE, b"{}", {**ours, "Apca-key": "PKEXAMPLE"}, {"timeout": 3}))

    def test_a_key_never_follows_a_redirect_to_another_site(self):
        moved = answer(b"", "Location: https://elsewhere.example/")
        for code in (301, 302, 307, 308):
            asked = net.urllib.request.Request(PAGE, headers={"Apca-key": "PKEXAMPLE"})
            with (mock.patch.object(net._opener, "open", side_effect=AssertionError("it went there")),
                  self.assertRaises(urllib.error.HTTPError)):
                net._opener.error("http", asked, moved, code, "Moved", moved.headers)
        self.assertEqual(self.refused(302)[0], "source_error")

    def test_each_kind_of_trouble_has_its_own_code(self):
        nowhere, slow = urllib.error.URLError("no such host"), TimeoutError("timed out")
        for answered, code in ((400, "source_error"), (401, "bad_key"), (403, "refused"), (404, "not_found"),
                               (429, "too_many_requests"), (451, "refused"), (503, "source_error"),
                               (nowhere, "unreachable"), (slow, "unreachable")):
            self.assertEqual(self.refused(*[answered] * 3)[0], code, answered)

    def test_it_says_what_to_do_only_when_it_knows(self):
        for code, words in ((401, "example.com answered 401. That means the key or secret"), (403, "where you are"),
                            (451, "where you are")):
            self.assertIn(words, self.refused(code)[1])
        self.assertEqual(self.refused(404)[1], "example.com answered 404.")
        self.assertEqual(self.refused(urllib.error.URLError("no such host"))[1], "Couldn't reach example.com: no such host")
        self.assertEqual(self.refused(TimeoutError("timed out"))[1], "Couldn't reach example.com: timed out")

    def test_what_isnt_json_is_an_error_and_what_is_arrives_whole(self):
        self.assertEqual(self.ask(answer(b'{"price": 4.125}'), fetch=net.fetch_json), {"price": 4.125})
        self.assertEqual(self.refused(answer(b"<html>Sorry</html>"), fetch=net.fetch_json),
                         ("source_error", "example.com sent something that isn't JSON"))

    def test_an_odd_letter_doesnt_lose_the_rest(self):
        self.assertEqual(self.ask(answer("Türkiye 38%".encode() + b" \xff")), "Türkiye 38% \ufffd")


class Busy(Web):
    def test_waits_a_little_longer_each_time_and_asks_again(self):
        self.assertEqual(self.ask(429, 429, answer(b"hello")), "hello")
        self.assertEqual([call.args for call in self.slept.call_args_list], [(1,), (2,)])

    def test_gives_up_after_three_tries(self):
        code, words = self.refused(429, 429, 429)
        self.assertEqual(code, "too_many_requests")
        self.assertIn("429", words)

    def test_anything_else_is_reported_straight_away(self):
        self.assertEqual(self.refused(500, answer(b"hello"))[0], "source_error")
        self.slept.assert_not_called()

    def test_a_wrong_key_says_where_to_look(self):
        self.assertIn("config.json is wrong", self.refused(401)[1])


class Keep(unittest.TestCase):
    def test_asks_once_every_two_seconds(self):
        source, ask = base.Source({}), mock.Mock(side_effect=["first", "second"])
        with mock.patch.object(base.time, "monotonic", side_effect=[10, 11.9, 12.1, 12.1]):
            self.assertEqual([source.keep("prices", ask) for _ in range(3)], ["first", "first", "second"])
