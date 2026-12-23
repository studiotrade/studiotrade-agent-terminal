import os
import stat
import tempfile
import unittest
from pathlib import Path

from agent_terminal.store import Store


class Private(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        self.folder = Path(tempfile.mkdtemp())

    def test_other_people_cant_read_what_it_remembers_even_in_an_open_folder(self):
        self.folder.chmod(0o755)
        store = Store(self.folder / "t.db")
        store.save("price", 100)
        modes = {path.name: oct(stat.S_IMODE(path.stat().st_mode)) for path in self.folder.iterdir()}
        self.assertEqual(modes, dict.fromkeys(("t.db", "t.db-shm", "t.db-wal"), "0o600"))
