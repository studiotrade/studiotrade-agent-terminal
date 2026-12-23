import json
import unittest

from agent_terminal import net
from agent_terminal.errors import TerminalError
from agent_terminal.model import CUT_SHORT, LONGEST_TEXT, as_written


class Safety(unittest.TestCase):
    def test_https_only(self):
        with self.assertRaises(TerminalError) as caught:
            net.fetch_json("http://127.0.0.1:1/")
        self.assertEqual(caught.exception.code, "bad_url")


class OwnWords(unittest.TestCase):
    """What a venue writes reaches the agent as it was written. A filter here once turned "Hike >25bps" into "Hike 25bps"."""

    ODD = "Hike >25bps (≤ 5%); see https://example.com/?a=b&c=~d#e\n\t<b>\u202e{x}|y^*"

    def test_nothing_is_changed(self):
        self.assertEqual((as_written(self.ODD), as_written(None)), (self.ODD, ""))
        self.assertEqual(json.loads(json.dumps(as_written(self.ODD))), self.ODD)

    def test_only_a_very_long_text_is_cut_and_it_says_so(self):
        longest = "x" * LONGEST_TEXT
        self.assertEqual((as_written(longest), as_written(longest + "y")), (longest, longest + CUT_SHORT))
