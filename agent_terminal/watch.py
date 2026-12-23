"""Watches wake an agent when a price crosses a level, or when the data goes quiet."""

import json
import threading
import time
from contextlib import suppress
from sqlite3 import Error, Row
from typing import TYPE_CHECKING

from .errors import TerminalError
from .hours import us_session
from .model import Kind, Market, Quote, iso
from .prices import busiest, old

if TYPE_CHECKING:
    from .terminal import Terminal

QUIET_AFTER_SECONDS = 300
SHARE_QUIET_AFTER_SECONDS = 1800
CHECK_EVERY_SECONDS = 5
FIRST_LOOK_SECONDS = CHECK_EVERY_SECONDS
LOOK_FOR_NEWS_SECONDS = 0.5
STOPPED_AFTER_SECONDS = 30
FASTEST_CLOCK_SECONDS = 60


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
    quote = terminal.quote(market)
    if isinstance(quote, Exception) or quote.price is None:
        raise TerminalError("no_price", f"Can't watch {market.id} yet: {quote}")
    price, now = quote.price, terminal.now()
    if (price >= level) if rule == "above" else (price <= level):
        raise TerminalError("already_there", f"{market.id} is already {rule} {level}: it's {price:.10g}", price=price)
    with terminal.store.db as db:
        number = db.execute("insert into watches (target, market, rule, level, created, last_seen, last_price, newest) "
                            "values (?,?,?,?,?,?,?,?)", (target, market.id, rule, level, now, now, price,
                                                       max(now, _believable(quote.time or now, now)))).lastrowid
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


def show(terminal: "Terminal") -> dict:
    rows = terminal.store.db.execute("select * from watches where done is null order by id").fetchall()
    return {"watches": [{"watch": r["id"], "market": r["market"], "rule": f"{r['rule']} {r['level']}",
                         "last_price": r["last_price"], "last_checked": iso(r["last_seen"])} for r in rows]}


def remove(terminal: "Terminal", number: int) -> dict:
    with terminal.store.db as db:
        if not db.execute("update watches set done=? where id=? and done is null", (terminal.now(), number)).rowcount:
            raise TerminalError("not_found", f"No active watch {number}")
    return {"removed": number}


class Looks:
    """Asks each watched market on its own thread, so one that's slow or broken doesn't hold up the others."""

    def __init__(self, terminal: "Terminal") -> None:
        self.terminal = terminal
        self.asking: dict[str, tuple[threading.Thread, list[Row]]] = {}
        self.problem: Exception | None = None

    def start(self) -> None:
        """A market that hasn't answered yet isn't asked again."""
        rows = self.terminal.store.db.execute("select * from watches where done is null").fetchall()
        for name in {row["market"] for row in rows} - set(self.asking):
            its_own = [row for row in rows if row["market"] == name]
            thread = threading.Thread(target=self._look, args=(name, its_own), daemon=True)
            self.asking[name] = thread, its_own
            thread.start()

    def _look(self, name: str, rows: list[Row]) -> None:
        try:
            market = self.terminal.catalog.market(name)
            quote = self.terminal.quote(market) if market else None
            old_after = _old_after(self.terminal, market) if market else QUIET_AFTER_SECONDS
            for row in rows:
                _check_one(self.terminal, row, quote, old_after)
        except Exception as error:
            self.problem = error

    def settle(self, seconds: float) -> list[str]:
        """Give them this long to answer. Returns the markets that haven't."""
        end = time.monotonic() + seconds
        for thread, _ in self.asking.values():
            thread.join(max(end - time.monotonic(), 0))
        self.asking = {name: look for name, look in self.asking.items() if look[0].is_alive()}
        return sorted(self.asking)

    def give_up(self) -> None:
        """No answer in time counts as no price, though one that comes later still counts."""
        for _, rows in self.asking.values():
            for row in rows:
                _check_one(self.terminal, row, None)

    def raise_problem(self) -> None:
        problem, self.problem = self.problem, None
        if problem:
            raise problem


def check(terminal: "Terminal", looks: Looks | None = None) -> None:
    """Look at every active watch once, without waiting long for a slow market. A failure is raised after the rest."""
    looks = looks or Looks(terminal)
    looks.start()
    looks.settle(FIRST_LOOK_SECONDS)
    looks.give_up()
    looks.raise_problem()


def checked(terminal: "Terminal", problem: Exception | None = None) -> None:
    """Keep when the background last checked, and what went wrong if it couldn't."""
    if problem is None:
        terminal.store.save("beat", {"time": terminal.now()})
    else:
        why = f"The check at {iso(terminal.now())} failed: {type(problem).__name__}: {problem}"
        terminal.store.save("beat", {**(terminal.store.load("beat") or {}), "problem": why})


def background(terminal: "Terminal") -> dict:
    """Whether something else is checking the watches. It only counts if the checks work."""
    beat = terminal.store.load("beat") or {}
    last = beat.get("time")
    return {"checking": last is not None and terminal.now() - last < STOPPED_AFTER_SECONDS,
            "active_watches": _active(terminal, None), "last_checked": iso(last),
            **({"problem": beat["problem"]} if "problem" in beat else {})}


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
        if latest:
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
    began, stop, looks, db = time.monotonic(), worker.stop or threading.Event(), Looks(terminal), terminal.store.db
    end, next_look = began + seconds, began
    latest = max(end, began + FIRST_LOOK_SECONDS)
    while True:
        if time.monotonic() >= next_look:
            next_look = time.monotonic() + CHECK_EVERY_SECONDS
            if not background(terminal)["checking"]:
                looks.start()
        slow = looks.settle(min(LOOK_FOR_NEWS_SECONDS, max(latest - time.monotonic(), 0)))
        over = time.monotonic() >= (latest if slow else end)
        if over:
            looks.give_up()
        if stop.is_set():
            return {"events": [], "message": "Cancelled"}
        active = _active(terminal, number)
        rows = db.execute("select id, time, body from events where delivered is null and (? is null or watch=?) "
                          "order by id", (number, number)).fetchall()
        if rows:
            worker.taken = [row["id"] for row in rows]
            return {"events": [{"event": r["id"], "time": iso(r["time"]), **json.loads(r["body"])} for r in rows],
                    "still_watching": _active(terminal, number)}
        looks.raise_problem()
        if not active:
            raise TerminalError("nothing_to_watch", "There's no active watch to wait for")
        if over:
            return {"events": [], "still_watching": active, **({"no_answer_yet": slow} if slow else {}),
                    "message": "Nothing yet. Call wait again to keep waiting."}
        if not slow:
            stop.wait(min(next_look, end) - time.monotonic())


def _active(terminal: "Terminal", number: int | None) -> int:
    return terminal.store.db.execute("select count(*) from watches where done is null and (? is null or id=?)",
                                     (number, number)).fetchone()[0]


def passed_on(terminal: "Terminal") -> None:
    """Call this once an answer has been written. If it can't be saved, the same alerts come again."""
    with suppress(Error), terminal.store.db as db:
        db.executemany("update events set delivered=? where id=?", [(terminal.now(), number) for number in worker.taken])
    worker.taken = []
