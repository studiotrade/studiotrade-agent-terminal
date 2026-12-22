import gzip
import io
import unittest
from unittest import mock

from agent_terminal import net
from agent_terminal.errors import TerminalError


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
