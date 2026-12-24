"""Watches wake an agent when a price crosses a level, or when the data goes quiet."""

import json
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from sqlite3 import Error, Row
from typing import TYPE_CHECKING

from .errors import TerminalError, what_broke
from .hours import us_session
from .model import Kind, Market, Quote, iso
from .prices import busiest, old
from .text import tidy

if TYPE_CHECKING:
    from .terminal import Terminal

QUIET_AFTER_SECONDS = 300
SHARE_QUIET_AFTER_SECONDS = 1800
CHECK_EVERY_SECONDS = 5
FIRST_LOOK_SECONDS = CHECK_EVERY_SECONDS
LOOK_FOR_NEWS_SECONDS = 0.5
STOPPED_AFTER_SECONDS = 30
AT_ONCE_ON_ONE_SOURCE = 8
FASTEST_CLOCK_SECONDS = 60
ONCE_TAKEN_FOR_ONE = {"bybit:SHIB1000PERP": ("SHIB", 1000), "bybit:SHIB1000USDT": ("SHIB", 1000)}


class Worker(threading.local):
    """What one waiting thread shares with its caller: how to stop it, and the alerts in its answer."""

    def __init__(self) -> None:
        self.stop: threading.Event | None = None
        self.taken: list[int] = []


worker = Worker()


def add(terminal: "Terminal", target: str, above: float | None, below: float | None) -> dict:
    if above is not None and below is None:
        rule, level = "above", above
    elif below is not None and above is None:
        rule, level = "below", below
    else:
        raise TerminalError("bad_watch", "Give one level: above or below")
    asset, markets, unsure = terminal.catalog.resolve(target)
    market = busiest(terminal, asset, markets)
    if market.kind == Kind.OFFICIAL:
        raise TerminalError("bad_watch", f"{market.id} is only published once a day, so there's nothing to wait for")
    _old_after(terminal, market)
    quote = terminal.quote(market)
    if isinstance(quote, Exception) or quote.price is None:
        raise TerminalError("no_price", f"Can't watch {market.id} yet: {quote}")
    price, now = quote.price, terminal.now()
    if (price >= level) if rule == "above" else (price <= level):
        raise TerminalError("already_there", f"{market.id} is already {rule} {level}: it's {price:.10g}", price=price)
    with terminal.store.db as db:
        number = db.execute("insert into watches (target, market, rule, level, created, last_seen, last_price, newest, "
                            "units) values (?,?,?,?,?,?,?,?,?)",
                            (target, market.id, rule, level, now, now, price,
                             max(now, _believable(quote.time or now, now)), market.units)).lastrowid
    warnings = [] if background(terminal)["checking"] else [
        "Nothing is checking this in the background. Start `agent-terminal serve`, or use watch wait, which checks while "
        "it waits."]
    warnings += [f"Couldn't find out {entry['what']}. {entry['why']}" for entry in unsure]
    if market.kind != Kind.STOCK:
        row = {"market": market.id, "age_seconds": None if quote.time is None else now - quote.time}
        warnings += [f"{problem}. The price now may be different." for problem in old([row])]
    real = next((other for other in markets if other.kind == Kind.STOCK), None)
    if real and market != real:
        warnings.append(f"This watches {market.id}, which trades around the clock. For the share itself, add {real.id}.")
    if market.kind == Kind.STOCK:
        warnings.append("Real share prices can reach us 15 minutes late, and so can this alert. A trade from "
                        "before now won't set it off.")
    return {"watch": number, "market": market.id, "kind": market.kind, "rule": f"{rule} {level}", "price_now": price,
            "warnings": warnings}


def stop_ones_for_a_bundle(terminal: "Terminal") -> None:
    with terminal.store.db as db:
        db.execute("begin immediate")
        for row in db.execute("select * from watches where done is null").fetchall():
            _stop_if_for_a_bundle(terminal, row)


def _stop_if_for_a_bundle(terminal: "Terminal", row: Row) -> bool:
    """Versions up to 0.1.1 took some bundles for one coin, so a level from then is far too big. They didn't save `units`.

    The level isn't changed, because an old program that's still running would then set it off by mistake.
    """
    if row["units"] is not None or row["market"] not in ONCE_TAKEN_FOR_ONE:
        return False
    coin, units = ONCE_TAKEN_FOR_ONE[row["market"]]
    _change(terminal, row, done=terminal.now())
    _tell(terminal, row, {"what": "stopped", "message": (
        f"This version gives the price of one {coin}, not of {units:,}, so this watch was stopped. To keep it, "
        f"restart `agent-terminal serve` if it's running, then watch {row['market']} {row['rule']} "
        f"{tidy(row['level'] / units)} instead.")})
    return True


def show(terminal: "Terminal") -> dict:
    rows = terminal.store.db.execute("select * from watches where done is null order by id").fetchall()
    return {"watches": [{"watch": r["id"], "market": r["market"], "rule": f"{r['rule']} {r['level']}",
                         "last_price": r["last_price"], "last_checked": iso(r["last_seen"])} for r in rows]}


def remove(terminal: "Terminal", number: int) -> dict:
    with terminal.store.db as db:
        if not db.execute("update watches set done=? where id=? and done is null", (terminal.now(), number)).rowcount:
            raise TerminalError("not_found", f"No active watch {number}")
    return {"removed": number}


class Look:
    """One market being asked. It has a place among the few its source is asked at once, or waits for one."""

    def __init__(self, places: threading.BoundedSemaphore, ask: Callable[["Look"], None]) -> None:
        self.places, self.began, self.left = places, time.monotonic(), threading.Lock()
        self.asked = self.began if places.acquire(blocking=False) else None
        self.thread = threading.Thread(target=ask, args=(self,), daemon=True)

    def wait_for_a_place(self) -> None:
        if self.asked is None:
            self.places.acquire()
            self.asked = time.monotonic()

    def leave(self) -> None:
        """Once only, so one that was given up on and answers later doesn't free someone else's place."""
        if self.asked is not None and self.left.acquire(blocking=False):
            self.places.release()

    def asked_for(self, seconds: float) -> bool:
        return self.asked is not None and time.monotonic() - self.asked >= seconds


class Looks:
    """Asks each watched market on its own thread, so one that's slow or broken doesn't hold up the others."""

    def __init__(self, terminal: "Terminal") -> None:
        self.terminal = terminal
        self.asking: dict[str, Look] = {}
        self.problems: list[Exception] = []
        self.places: dict[str, threading.BoundedSemaphore] = {}

    def start(self, only: list[str] | None = None) -> list[str]:
        """Returns the markets it asked. One that hasn't answered yet isn't asked again for five minutes."""
        for name, look in list(self.asking.items()):
            if look.asked_for(QUIET_AFTER_SECONDS):
                look.leave()
                del self.asking[name]
        asked = [name for name in _watched(self.terminal) if (only is None or name in only)
                 and not (name in self.asking and self.asking[name].thread.is_alive())]
        for name in asked:
            places = self.places.setdefault(name.split(":")[0], threading.BoundedSemaphore(AT_ONCE_ON_ONE_SOURCE))
            look = Look(places, partial(self._look, name))
            try:
                look.thread.start()
            except RuntimeError:
                look.leave()
                raise
            self.asking[name] = look
        return asked

    def _look(self, name: str, look: Look) -> None:
        try:
            look.wait_for_a_place()
            try:
                market = self.terminal.catalog.market(name)
                quote = self.terminal.quote(market) if market else None
            finally:
                look.leave()
            self._check(name, quote, _old_after(self.terminal, market) if market else QUIET_AFTER_SECONDS)
        except Exception as error:
            self.problems.append(error)

    def _check(self, name: str, quote: Quote | Exception | None, old_after: float = QUIET_AFTER_SECONDS) -> None:
        """Every watch on this market, including any added since it was asked. One that breaks doesn't stop the next.

        A database that can't be used stops them all, because each would wait ten seconds to find that out.
        """
        for row in self.terminal.store.db.execute("select * from watches where market=?", (name,)).fetchall():
            try:
                _check_one(self.terminal, row, quote, old_after)
            except Error:
                raise
            except Exception as error:
                self.problems.append(error)

    def settle(self, seconds: float, names: list[str]) -> bool:
        """Give these this long to answer. Returns whether they all have."""
        end = time.monotonic() + seconds
        threads = [self.asking[name].thread for name in names if name in self.asking]
        for thread in threads:
            thread.join(max(end - time.monotonic(), 0))
        return not any(thread.is_alive() for thread in threads)

    def give_up(self) -> list[str]:
        """No answer in five seconds counts as no price, though one that comes later still counts.

        One still waiting for its turn is returned too, but we know nothing about it yet.
        """
        late = {name: look for name, look in self.asking.items()
                if look.thread.is_alive() and time.monotonic() - look.began >= FIRST_LOOK_SECONDS}
        for name, look in late.items():
            if look.asked_for(FIRST_LOOK_SECONDS):
                self._check(name, None)
        return sorted(late)

    def raise_problem(self) -> None:
        problems, self.problems = self.problems, []
        if problems:
            said = _all_in_words(problems)
            raise problems[0] if said == in_words(problems[0]) else TerminalError("bug", said) from problems[0]


def check(terminal: "Terminal", looks: Looks | None = None) -> list[str]:
    """Look at every active watch once. Returns the markets that didn't answer. A failure is raised after the rest."""
    looks = looks or Looks(terminal)
    looks.settle(FIRST_LOOK_SECONDS, looks.start())
    silent = looks.give_up()
    looks.raise_problem()
    return silent


def checked(terminal: "Terminal", silent: list[str]) -> None:
    """The background keeps when it last checked, and who didn't answer."""
    terminal.store.save("beat", {"time": terminal.now(), "no_answer_yet": silent})


def couldnt_check(terminal: "Terminal", problem: Exception) -> None:
    beat = terminal.store.load("beat") or {}
    terminal.store.save("beat", {**beat, "problem": f"The check at {iso(terminal.now())} failed: {in_words(problem)}"})


def background(terminal: "Terminal") -> dict:
    """Whether something else is checking the watches. It only counts if the checks work."""
    beat = terminal.store.load("beat") or {}
    last = beat.get("time")
    return {"checking": last is not None and terminal.now() - last < STOPPED_AFTER_SECONDS,
            "active_watches": _active(terminal, None), "last_checked": iso(last),
            **{name: beat[name] for name in ("no_answer_yet", "problem") if beat.get(name)}}


def in_words(problem: Exception) -> str:
    """Status shows this, so only our own errors and the database's are quoted. Others could hold a key from the settings."""
    quoted = isinstance(problem, (TerminalError, Error))
    return f"{type(problem).__name__}: {problem}" if quoted else what_broke(problem)


def _all_in_words(problems: list[Exception]) -> str:
    """Every different failure once."""
    return ". ".join(dict.fromkeys(in_words(problem) for problem in problems))


def _old_after(terminal: "Terminal", market: Market) -> float:
    """A real share can go a while without a trade, and we may hear of it late. While the market is shut that's normal.

    It's still normal just after the open, when the last trade we've heard of may be yesterday's.
    """
    if market.kind != Kind.STOCK:
        return QUIET_AFTER_SECONDS
    now = terminal.now()
    settled = us_session(now)["open"] and us_session(now - SHARE_QUIET_AFTER_SECONDS)["open"]
    return SHARE_QUIET_AFTER_SECONDS if settled else float("inf")


def _check_one(terminal: "Terminal", row: Row, quote: Quote | Exception | None,
               old_after: float = QUIET_AFTER_SECONDS) -> None:
    """Two programs may be checking. Each takes its turn and looks at the watch again, so neither undoes the other."""
    with terminal.store.db as db:
        db.execute("begin immediate")
        latest = db.execute("select * from watches where id=? and done is null", (row["id"],)).fetchone()
        if latest and not _stop_if_for_a_bundle(terminal, latest):
            _decide(terminal, latest, quote, old_after)


def _decide(terminal: "Terminal", row: Row, quote: Quote | Exception | None, old_after: float) -> None:
    """Only a price at least as new as the newest so far can set a watch off. That starts at the moment it was added.

    A watch with no newest time came from an older version, so only the moment it was added is known.
    """
    now = terminal.now()
    gap = now - row["last_seen"]
    if not isinstance(quote, Quote) or quote.price is None or quote.time is None or now - quote.time > old_after:
        if not row["silent"] and gap > QUIET_AFTER_SECONDS:
            _change(terminal, row, silent=1)
            _tell(terminal, row, {"what": "no_data", "message": f"No fresh price since {iso(row['last_seen'])}. "
                                                                "This watch can't see the market."})
        return
    price, about = quote.price, {"price": quote.price, "price_time": iso(quote.time)}
    if row["silent"]:
        _tell(terminal, row, {"what": "data_back", **about, "message": f"Prices are back after {gap / 60:.0f} minutes."})
    _change(terminal, row, silent=0, last_seen=now)
    if quote.time < (row["newest"] or row["created"]):
        return
    _change(terminal, row, last_price=price, newest=_believable(quote.time, now))
    if price >= row["level"] if row["rule"] == "above" else price <= row["level"]:
        _change(terminal, row, done=now)
        late = f"Not checked for {gap / 60:.0f} minutes before this, so it may have crossed earlier."
        _tell(terminal, row, {"what": "crossed", **about, "price_before": row["last_price"],
                              **({"message": late} if gap > QUIET_AFTER_SECONDS else {})})


def _believable(when: float, now: float) -> float:
    """A venue's clock can run fast. Keep its times in order, but don't let one far in the future block what follows."""
    return min(when, now + FASTEST_CLOCK_SECONDS)


def _change(terminal: "Terminal", row: Row, **values: float) -> None:
    names = ", ".join(f"{name}=?" for name in values)
    terminal.store.db.execute(f"update watches set {names} where id=?", (*values.values(), row["id"]))


def _tell(terminal: "Terminal", row: Row, body: dict) -> None:
    body = {"watch": row["id"], "market": row["market"], "rule": f"{row['rule']} {row['level']}", **body}
    terminal.store.db.execute("insert into events (watch, time, body) values (?,?,?)",
                              (row["id"], terminal.now(), json.dumps(body)))


def wait(terminal: "Terminal", number: int | None, seconds: float) -> dict:
    """Return as soon as something happens, or when time's up. However short the wait, a market gets time to answer.

    An event keeps coming, with the same number, until `passed_on` says an answer with it has been written.
    """
    worker.taken = []
    end, stop, looks, db = time.monotonic() + seconds, worker.stop or threading.Event(), Looks(terminal), terminal.store.db

    def look() -> float:
        others = background(terminal)
        looks.start(others.get("no_answer_yet", []) if others["checking"] else None)
        return time.monotonic()

    began = look()
    next_look, latest = began + CHECK_EVERY_SECONDS, max(end, began + FIRST_LOOK_SECONDS)
    while True:
        if next_look <= time.monotonic() < end:
            next_look = look() + CHECK_EVERY_SECONDS
        ours = _watched(terminal, number)
        settled = looks.settle(min(LOOK_FOR_NEWS_SECONDS, latest - time.monotonic()), ours)
        over = time.monotonic() >= (end if settled else latest)
        silent = [name for name in looks.give_up() if name in ours]
        if stop.is_set():
            return {"events": [], "message": "Cancelled"}
        active = _active(terminal, number)
        rows = db.execute("select id, time, body from events where delivered is null and (? is null or watch=?) "
                          "order by id", (number, number)).fetchall()
        if rows:
            worker.taken = [row["id"] for row in rows]
            return {"events": [{"event": r["id"], "time": iso(r["time"]), **json.loads(r["body"])} for r in rows],
                    "still_watching": _active(terminal, number),
                    **({"problem": _all_in_words(looks.problems)} if looks.problems else {})}
        if settled or time.monotonic() >= began + FIRST_LOOK_SECONDS:
            looks.raise_problem()
        if not active:
            raise TerminalError("nothing_to_watch", "There's no active watch to wait for")
        if over:
            return {"events": [], "still_watching": active, **({"no_answer_yet": silent} if silent else {}),
                    "message": "Nothing yet. Call wait again to keep waiting."}
        if settled:
            stop.wait(min(next_look, end) - time.monotonic())


def _watched(terminal: "Terminal", number: int | None = None) -> list[str]:
    """The markets with an active watch. The one we've gone longest without a price for comes first."""
    rows = terminal.store.db.execute("select market from watches where done is null and (? is null or id=?) "
                                     "group by market order by min(last_seen), market", (number, number)).fetchall()
    return [row["market"] for row in rows]


def _active(terminal: "Terminal", number: int | None) -> int:
    return terminal.store.db.execute("select count(*) from watches where done is null and (? is null or id=?)",
                                     (number, number)).fetchone()[0]


def passed_on(terminal: "Terminal") -> None:
    """Call this once an answer has been written. If it can't be saved, the same alerts come again."""
    with suppress(Error), terminal.store.db as db:
        db.executemany("update events set delivered=? where id=?", [(terminal.now(), number) for number in worker.taken])
    worker.taken = []
