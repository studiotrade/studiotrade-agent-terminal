"""Everything the terminal remembers, in one SQLite file."""

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

WAIT_SECONDS = 10
SCHEMA = """
create table if not exists notes (key text primary key, saved real not null, body text not null);
create table if not exists watches (id integer primary key, target text not null, market text not null,
    rule text not null, level real, created real not null, last_seen real, last_price real,
    silent integer not null default 0, done real, newest real, units real);
create table if not exists events (id integer primary key, watch integer not null, time real not null,
    body text not null, delivered real);
"""


def home() -> Path:
    path = Path(os.environ.get("AGENT_TERMINAL_HOME") or Path.home() / ".agent-terminal")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or home() / "terminal.db"
        self.path.touch(mode=0o600)
        self.path.chmod(0o600)
        self._local = threading.local()
        with self.db as db:
            db.executescript(SCHEMA)
            db.execute("begin immediate")
            there = {column["name"] for column in db.execute("pragma table_info(watches)")}
            for added_later in {"newest", "units"} - there:
                db.execute(f"alter table watches add column {added_later} real")

    @property
    def db(self) -> sqlite3.Connection:
        if not hasattr(self._local, "db"):
            self._local.db = sqlite3.connect(self.path, timeout=WAIT_SECONDS)
            self._local.db.row_factory = sqlite3.Row
            self._let_others_read()
        return self._local.db

    def _let_others_read(self) -> None:
        """While one program writes. SQLite fails at once if another is busy making the file, so this does the waiting."""
        give_up = time.monotonic() + WAIT_SECONDS
        while True:
            try:
                self._local.db.execute("pragma journal_mode=wal")
                return
            except sqlite3.OperationalError as error:
                if "locked" not in str(error) or time.monotonic() > give_up:
                    del self._local.db
                    raise
            time.sleep(0.02)

    def save(self, key: str, body: Any, now: float | None = None) -> None:
        with self.db as db:
            db.execute("insert or replace into notes values (?,?,?)", (key, now or time.time(), json.dumps(body)))

    def load(self, key: str, max_age: float | None = None, now: float | None = None) -> Any:
        row = self.db.execute("select saved, body from notes where key=?", (key,)).fetchone()
        if row is None or (max_age is not None and (now or time.time()) - row["saved"] > max_age):
            return None
        return json.loads(row["body"])

    def saved_at(self, key: str) -> float | None:
        row = self.db.execute("select saved from notes where key=?", (key,)).fetchone()
        return row["saved"] if row else None

    def forget_events_before(self, when: float) -> None:
        """Keeps the newest, because SQLite gives the next alert a number one higher than the newest it can see."""
        with self.db as db:
            db.execute("delete from events where delivered<? and id<(select max(id) from events)", (when,))
