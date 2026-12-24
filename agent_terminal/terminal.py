"""The terminal itself: it holds the sources and the memory, and the commands work through it."""

import json
import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from . import book, feed, history, odds, options, portfolio, prices, ratio, watch
from .catalog import Catalog
from .errors import ANSWERED, NEVER_ASKED, TerminalError
from .hours import us_session
from .model import NOT_TRADED, Market, Quote, iso
from .sources import load_sources
from .store import Store, home
from .text import say, tidy


def load_config() -> dict:
    path = home() / "config.json"
    if not path.exists():
        return {}
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise TerminalError("unsafe_config", f"Other people on this computer can read your keys. Run: chmod 600 {path}")
    try:
        return json.loads(path.read_text())
    except ValueError as error:
        problem = str(error)
    raise TerminalError("bad_config", f"{path} isn't valid JSON: {problem}")


def _last(market: Market) -> str:
    """Includes the bundle, because the price is for one, and what counts as one can change with an update."""
    return f"last:{market.id}:{market.units}"


class Terminal:
    def __init__(self, sources: dict | None = None, store: Store | None = None,
                 now: Callable[[], float] = time.time) -> None:
        self.broken: list[dict] = []
        if sources is None:
            sources, self.broken = load_sources(load_config(), home() / "sources")
        self.sources, self.now = sources, now
        self.store = store or Store()
        self.catalog = Catalog(self)
        watch.stop_ones_for_a_bundle(self)

    def find(self, text: str) -> dict:
        """The asset and every market it trades on."""
        return self.catalog.find(text)

    def price(self, target: str, futures: bool = False) -> dict:
        """What it costs everywhere it trades, next to the real thing."""
        return prices.price(self, target, futures)

    def history(self, target: str, interval: str = "1d", limit: int = 30, funding: bool = False) -> dict:
        """Past prices or funding, oldest first."""
        return history.history(self, target, interval, limit, funding)

    def book(self, target: str, size: float | None = None, usd: float | None = None) -> dict:
        """The best prices, how much is waiting, and what a given size would cost."""
        return book.book(self, target, size, usd)

    def ratio(self, top: str, bottom: str, interval: str = "1d", limit: int = 30) -> dict:
        """One price divided by another, now and over time."""
        return ratio.ratio(self, top, bottom, interval, limit)

    def options(self, target: str, expiry: str | None = None, strikes: int = 10, around: float | None = None) -> dict:
        """Every expiry at a glance, or one expiry strike by strike."""
        return options.options(self, target, expiry, strikes, around)

    def odds(self, target: str, by: str | None = None, pays_on: str | None = None, lines: int = 10,
             around: float | None = None) -> dict:
        """What people are betting the price will touch, or where it will end up, beside what options say."""
        return odds.odds(self, target, by, pays_on, lines, around)

    def portfolio(self, account: str | None = None) -> dict:
        """What the person's own accounts hold right now."""
        return portfolio.portfolio(self, account)

    def status(self) -> dict:
        """What's connected, and what's old or broken."""
        try:
            stock_market = us_session(self.now())
        except TerminalError as error:
            stock_market = {"problem": str(error)}
        rows = []
        for source in self.sources.values():
            seen = self.store.load(f"health:{source.name}") or {}
            row = {"source": source.name, "about": source.about, "ready": True}
            if problem := source.problem() or seen.get("failing"):
                row |= {"ready": False, "problem": problem}
            elif not seen:
                row |= {"ready": None, "note": "Nothing has been asked of it yet, so we don't know if it works."}
            row |= {key: seen[key] for key in ("last_answer", "last_error", "last_error_time") if key in seen}
            rows.append(row)
        return {"time": iso(self.now()), "sources": rows, "broken_sources": self.broken,
                "background": watch.background(self), "us_stock_market": stock_market, "data_folder": str(home())}

    def quote(self, market: Market) -> Quote | Exception:
        quote = feed.attempt(partial(feed.quote, self, market))
        if isinstance(quote, Exception):
            return quote
        if quote.price is None or (not quote.price and market.kind not in NOT_TRADED):
            return TerminalError("no_price", "The venue has no price for this market right now")
        self.store.save(_last(market), {"price": tidy(quote.price), "time": iso(quote.time)}, self.now())
        return quote

    def last_seen(self, market: Market) -> dict | None:
        return self.store.load(_last(market))

    def quotes(self, markets: list[Market]) -> list[tuple[Market, Quote | Exception]]:
        with ThreadPoolExecutor(8) as pool:
            return list(zip(markets, pool.map(self.quote, markets), strict=True))

    def note(self, source: str, error: Exception | None = None) -> None:
        """How a request went. A ticker that isn't there is worth a mention, but the source may be fine.

        Requests run at the same time, so each takes its turn. Otherwise one that worked could wipe out one that didn't.
        """
        code = error.code if isinstance(error, TerminalError) else None
        if code in NEVER_ASKED:
            return
        key, now = f"health:{source}", iso(self.now())
        with self.store.db as db:
            db.execute("begin immediate")
            seen = self.store.load(key) or {}
            if error is None or code in ANSWERED:
                seen |= {"last_answer": now, "failing": None}
            else:
                seen |= {"last_error": say(error), "last_error_time": now}
                if code != "not_found":
                    seen["failing"] = f"We haven't seen it work since it failed at {now}: {say(error)}"
            self.store.save(key, seen, self.now())

    def problems(self) -> list[dict]:
        waiting = [{"source": s.name, "problem": s.problem()} for s in self.sources.values() if s.problem()]
        return self.catalog.problems + self.broken + waiting

    def answer(self, body: dict, warnings: list[str], missing: list[dict]) -> dict:
        silent = [{"what": f"markets on {p['source']}", "why": p["problem"]} for p in self.catalog.problems + self.broken]
        return {"asked": iso(self.now()), **body, "warnings": warnings, "missing": missing + silent}
