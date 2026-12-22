import tempfile
import unittest
from pathlib import Path

from agent_terminal.sources import load_sources


class AddOns(unittest.TestCase):
    def test_a_broken_add_on_doesnt_stop_the_rest(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "mine.py").write_text("raise RuntimeError('oops')")
        sources, broken = load_sources({}, folder)
        self.assertIn("coinbase", sources)
        self.assertEqual(broken[0]["problem"], "RuntimeError: oops")
