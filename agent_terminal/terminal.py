"""The terminal itself: it holds the sources and the memory, and the commands work through it."""

import json
import os
import time

from .catalog import Catalog
from .errors import TerminalError
from .hours import us_session
from .model import iso
from .sources import load_sources
from .store import Store, home
from .text import say


def load_config() -> dict:
    path = home() / "config.json"
    if not path.exists():
        return {}
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise TerminalError("unsafe_config", f"Other people on this computer can read your keys. Run: chmod 600 {path}")
    try:
        return json.loads(path.read_text())
    except ValueError as error:
        raise TerminalError("bad_config", f"{path} isn't valid JSON: {error}") from None


class Terminal:
    def __init__(self, sources: dict | None = None, store: Store | None = None, now=time.time):
        self.broken: list[dict] = []
        if sources is None:
            sources, self.broken = load_sources(load_config(), home() / "sources")
        self.sources, self.now = sources, now
        self.store = store or Store()
        self.catalog = Catalog(self)

    def find(self, text: str) -> dict:
        """The asset and every market it trades on."""
        return self.catalog.find(text)

    def status(self) -> dict:
        """What's connected, and what's old or broken."""
        rows = []
        for source in self.sources.values():
            seen = self.store.load(f"health:{source.name}") or {}
            row = {"source": source.name, "about": source.about, "ready": not source.problem()}
            if source.problem():
                row["problem"] = source.problem()
            row |= {key: seen[key] for key in ("last_answer", "last_error", "last_error_time") if key in seen}
            rows.append(row)
        return {"time": iso(self.now()), "sources": rows, "broken_sources": self.broken,
                "us_stock_market": us_session(self.now()), "data_folder": str(home())}

    # What the commands share

    def note(self, source: str, error: Exception | None = None) -> None:
        key = f"health:{source}"
        seen = self.store.load(key) or {}
        if error is None:
            seen["last_answer"] = iso(self.now())
        else:
            seen |= {"last_error": say(error), "last_error_time": iso(self.now())}
        self.store.save(key, seen, self.now())

    def problems(self) -> list[dict]:
        waiting = [{"source": s.name, "problem": s.problem()} for s in self.sources.values() if s.problem()]
        return self.catalog.problems + self.broken + waiting

    def answer(self, body: dict, warnings: list[str] | None = None, missing: list[dict] | None = None) -> dict:
        missing = (missing or []) + [{"what": f"markets on {p['source']}", "why": p["problem"]}
                                     for p in self.catalog.problems + self.broken]
        return {"asked": iso(self.now()), **body, "warnings": warnings or [], "missing": missing}
