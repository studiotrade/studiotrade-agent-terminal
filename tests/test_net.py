import gzip
import http.client
import io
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
        for name, cut in (("plain", answer(TABLE[:-2], length=len(TABLE))),
                          ("packed", answer(packed[:-9], "Content-Encoding: gzip")),
                          ("in pieces", parsed(pieces + TABLE[:-2]))):
            with self.subTest(name):
                code, words = self.refused(cut)
                self.assertEqual(code, "source_error")
                self.assertIn("partway", words)

    def test_something_that_isnt_a_web_answer_is_an_error(self):
        self.assertEqual(self.refused(http.client.BadStatusLine("nonsense"))[0], "source_error")

    def test_something_small_that_unpacks_to_something_huge_is_refused(self):
        code, words = self.refused(answer(gzip.compress(bytes(net.MAX_BYTES + 5)), "Content-Encoding: gzip"))
        self.assertEqual(code, "source_error")
        self.assertIn("too much", words)

    def test_something_broken_is_refused(self):
        code, words = self.refused(answer(b"not packed at all", "Content-Encoding: gzip"))
        self.assertEqual(code, "source_error")
        self.assertIn("unpacked", words)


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
