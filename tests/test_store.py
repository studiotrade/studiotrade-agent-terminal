import os
import sqlite3
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from agent_terminal import store
from agent_terminal.store import Store

from .fakes import FOLDER


class Private(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        self.folder = Path(tempfile.mkdtemp(dir=FOLDER.name))

    def test_other_people_cant_read_what_it_remembers_even_in_an_open_folder(self):
        self.folder.chmod(0o755)
        store = Store(self.folder / "t.db")
        store.save("price", 100)
        modes = {path.name: oct(stat.S_IMODE(path.stat().st_mode)) for path in self.folder.iterdir()}
        self.assertEqual(modes, dict.fromkeys(("t.db", "t.db-shm", "t.db-wal"), "0o600"))

    def test_a_file_other_people_could_already_read_is_closed_to_them(self):
        (self.folder / "t.db").touch(0o644)
        Store(self.folder / "t.db")
        self.assertEqual(stat.S_IMODE((self.folder / "t.db").stat().st_mode), 0o600)

    def test_its_folder_is_made_for_this_person_only_and_can_be_moved(self):
        for settings, folder in (({"AGENT_TERMINAL_HOME": str(self.folder / "far/away")}, self.folder / "far/away"),
                                 ({"HOME": str(self.folder), "AGENT_TERMINAL_HOME": ""}, self.folder / ".agent-terminal")):
            with mock.patch.dict(os.environ, settings):
                for _ in range(2):
                    self.assertEqual(Store().path, folder / "terminal.db")
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)


class Together(unittest.TestCase):
    def test_a_new_one_waits_while_another_program_is_making_it(self):
        """SQLite doesn't wait by itself for the switch that lets one program read while another writes."""
        path = Path(tempfile.mkdtemp(dir=FOLDER.name)) / "t.db"
        other = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.addCleanup(other.close)
        other.execute("begin immediate")
        other.execute("create table theirs (id)")
        done = threading.Timer(0.3, other.execute, ("commit",))
        done.start()
        self.addCleanup(done.join)
        made = Store(path)
        made.save("price", 100)
        self.assertEqual(made.db.execute("pragma journal_mode").fetchone()[0], "wal")

    def test_it_waits_ten_seconds_and_no_longer(self):
        path = Path(tempfile.mkdtemp(dir=FOLDER.name)) / "t.db"
        other = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(other.close)
        other.execute("begin immediate")
        other.execute("create table theirs (id)")
        for times, waits in (([0, 5, 10, 10.1], 2), ([0, 10.1], 0)):
            with self.subTest(times), mock.patch.object(store.time, "monotonic", side_effect=times), \
                    mock.patch.object(store.time, "sleep", side_effect=[None] * 5) as sleep, \
                    self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                Store(path)
            self.assertEqual(sleep.call_count, waits)

    def test_a_problem_that_waiting_cant_fix_shows_at_once(self):
        folder = Path(tempfile.mkdtemp(dir=FOLDER.name))
        sqlite3.connect(folder / "t.db").execute("create table theirs (id)").connection.close()
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        with mock.patch.object(store.time, "sleep", side_effect=AssertionError("waited")), \
                self.assertRaisesRegex(sqlite3.OperationalError, "open|readonly"):
            Store(folder / "t.db")


class Memory(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp(dir=FOLDER.name)) / "t.db"
        self.store = Store(self.path)

    def test_a_saved_price_expires(self):
        self.store.save("price", 100, now=1000)
        self.assertEqual([self.store.load("price", 60, now=now) for now in (1059, 1061)], [100, None])
        self.assertEqual((self.store.load("price", now=99_999), self.store.saved_at("price")), (100, 1000))
        self.assertEqual((self.store.load("never saved"), self.store.saved_at("never saved")), (None, None))

    def test_the_age_is_counted_on_the_real_clock_when_no_time_is_given(self):
        with mock.patch.object(store.time, "time", side_effect=[1000, 1059, 1061]):
            self.store.save("price", 100)
            self.assertEqual([self.store.load("price", 60) for _ in range(2)], [100, None])
        self.assertEqual(self.store.saved_at("price"), 1000)

    def test_only_old_alerts_that_were_passed_on_are_forgotten(self):
        with self.store.db as db:
            db.executemany("insert into events (watch, time, body, delivered) values (1, 10, ?, ?)",
                           [("old", 50), ("recent", 150), ("still waiting", None)])
        self.store.forget_events_before(100)
        kept = Store(self.path).db.execute("select body from events order by id").fetchall()
        self.assertEqual([row["body"] for row in kept], ["recent", "still waiting"])

    def test_an_alerts_number_is_never_used_again(self):
        """Someone who has dealt with alert 1 would skip a new one with the same number."""
        add = "insert into events (watch, time, body, delivered) values (1, 10, 'x', 50)"
        with self.store.db as db:
            db.execute(add)
        self.store.forget_events_before(100)
        with self.store.db as db:
            self.assertEqual(db.execute(add).lastrowid, 2)

    def test_someone_else_can_read_while_one_is_writing(self):
        """The background process and a command use it at the same time."""
        self.store.save("price", 100)
        other = Store(self.path)
        with self.store.db as db:
            db.execute("update notes set body='101'")
            self.assertEqual(other.load("price"), 100)
        self.assertEqual(other.load("price"), 101)
