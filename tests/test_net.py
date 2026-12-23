import gzip
import io
import unittest
import urllib.error
from unittest import mock

from agent_terminal import net
from agent_terminal.errors import TerminalError
from agent_terminal.sources import base


class Packed(unittest.TestCase):
    def fetch(self, raw, how="gzip"):
        answer = io.BytesIO(raw)
        answer.headers = {"Content-Encoding": how}
        with mock.patch.object(net._opener, "open", return_value=answer):
            return net.fetch_text("https://example.com/")

    def test_unpacks_what_the_venue_packed(self):
        self.assertEqual((self.fetch(gzip.compress(b"hello")), self.fetch(b"hello", None)), ("hello", "hello"))

    def test_something_small_that_unpacks_to_something_huge_is_refused(self):
        with self.assertRaisesRegex(TerminalError, "too much"):
            self.fetch(gzip.compress(bytes(net.MAX_BYTES + 5)))

    def test_something_broken_is_refused(self):
        with self.assertRaisesRegex(TerminalError, "unpacked"):
            self.fetch(b"not packed at all")


class Busy(unittest.TestCase):
    def ask(self, *answers):
        """A number is an error the venue answers with, and None is a good answer."""
        good = io.BytesIO(b"hello")
        good.headers = {}
        replies = [good if code is None else urllib.error.HTTPError("https://example.com/", code, "", {}, None)
                   for code in answers]
        with (mock.patch.object(net._opener, "open", side_effect=replies),
              mock.patch.object(net.time, "sleep") as self.slept):
            return net.fetch_text("https://example.com/")

    def test_waits_and_asks_again(self):
        self.assertEqual((self.ask(429, 429, None), self.slept.call_count), ("hello", 2))

    def test_gives_up_after_three_tries(self):
        with self.assertRaisesRegex(TerminalError, "429"):
            self.ask(429, 429, 429)

    def test_anything_else_is_reported_straight_away(self):
        with self.assertRaisesRegex(TerminalError, "500"):
            self.ask(500, None)
        self.slept.assert_not_called()

    def test_a_wrong_key_says_where_to_look(self):
        with self.assertRaisesRegex(TerminalError, "config.json is wrong"):
            self.ask(401)


class Keep(unittest.TestCase):
    def test_asks_once_every_two_seconds(self):
        source, ask = base.Source({}), mock.Mock(side_effect=["first", "second"])
        with mock.patch.object(base.time, "monotonic", side_effect=[10, 11.9, 12.1, 12.1]):
            self.assertEqual([source.keep("prices", ask) for _ in range(3)], ["first", "first", "second"])
