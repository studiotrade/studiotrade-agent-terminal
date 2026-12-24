"""One list of commands. The command line, the MCP tools and the web address are all built from it."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import watch
from .errors import TerminalError
from .history import INTERVALS
from .model import PaysOn

if TYPE_CHECKING:
    from .terminal import Terminal

MARKET = "An asset (TSLA, bitcoin, stock:STX) or one market (bybit:TSLAUSDT)"
WATCH_TAKES = {"add": ("target", "above", "below"), "list": (), "wait": ("id",), "remove": ("id",)}


@dataclass
class Arg:
    name: str
    type: type
    about: str
    required: bool = False
    default: object = None
    choices: tuple = ()


@dataclass
class Command:
    """The local server has no password, so it doesn't answer a `private` one."""

    name: str
    about: str
    args: list[Arg]
    run: Callable[..., dict]
    changes: bool = False
    private: bool = False

    def __call__(self, terminal: "Terminal", given: dict) -> dict:
        unknown = set(given) - {arg.name for arg in self.args}
        if unknown:
            raise TerminalError("bad_request", f"{self.name} doesn't take {', '.join(sorted(unknown))}")
        return self.run(terminal, **{arg.name: _clean(arg, given.get(arg.name)) for arg in self.args})


def _clean(arg: Arg, value: Any) -> Any:
    if value is None:
        if arg.required:
            raise TerminalError("bad_request", f"{arg.name} is missing")
        return arg.default
    try:
        if arg.type is bool:
            if isinstance(value, bool) or value in ("true", "false"):
                return value in (True, "true")
            raise ValueError
        if isinstance(value, bool) or (arg.type is int and isinstance(value, float) and not value.is_integer()):
            raise ValueError
        value = arg.type(value)
        if arg.type is float and not abs(value) < float("inf"):
            raise ValueError
    except (TypeError, ValueError):
        raise TerminalError("bad_request", f"{arg.name} should be a {arg.type.__name__}") from None
    if arg.choices and value not in arg.choices:
        raise TerminalError("bad_request", f"{arg.name} should be one of: {', '.join(arg.choices)}")
    return value


def _watch(terminal: "Terminal", action: str, target: str | None, above: float | None, below: float | None,
           id: int | None, seconds: float) -> dict:
    named = {"target": target, "above": above, "below": below, "id": id}
    if ignored := [name for name, value in named.items() if value is not None and name not in WATCH_TAKES[action]]:
        hint = ". Say which watch by its id, like --id 3" if "id" in WATCH_TAKES[action] else ""
        raise TerminalError("bad_request", f"watch {action} doesn't take {', '.join(ignored)}{hint}")
    if action == "add":
        if not target:
            raise TerminalError("bad_request", "Say what to watch")
        return watch.add(terminal, target, above, below)
    if action == "remove":
        if id is None:
            raise TerminalError("bad_request", "Say which watch to remove")
        return watch.remove(terminal, id)
    if action == "wait":
        return watch.wait(terminal, id, min(max(seconds, 0), 3600))
    return watch.show(terminal)


COMMANDS = {command.name: command for command in [
    Command("find", "Find an asset and every market it trades on.",
            [Arg("query", str, "A ticker or a name", True)], lambda t, query: t.find(query)),
    Command("price", "The price everywhere something trades, how old each price is, and how far it is from the real thing.",
            [Arg("target", str, MARKET, True), Arg("futures", bool, "Include dated futures", default=False)],
            lambda t, target, futures: t.price(target, futures)),
    Command("history", "Past prices, or past funding rates, oldest first.",
            [Arg("target", str, MARKET, True),
             Arg("interval", str, "Length of each row", default="1d", choices=tuple(INTERVALS)),
             Arg("limit", int, "How many rows, up to 1000", default=30),
             Arg("funding", bool, "Funding rates instead of prices", default=False)],
            lambda t, target, interval, limit, funding: t.history(target, interval, limit, funding)),
    Command("book", "The order book on each market, and what it would cost to trade a given size.",
            [Arg("target", str, MARKET, True), Arg("size", float, "How many units to trade"),
             Arg("usd", float, "Or how many dollars' worth")],
            lambda t, target, size, usd: t.book(target, size, usd)),
    Command("ratio", "One price divided by another, now and over time, using the same venue for both when it can.",
            [Arg("top", str, "What to divide: " + MARKET[0].lower() + MARKET[1:], True),
             Arg("bottom", str, "What to divide it by", True),
             Arg("interval", str, "Length of each row", default="1d", choices=tuple(INTERVALS)),
             Arg("limit", int, "How many rows, up to 1000", default=30)],
            lambda t, top, bottom, interval, limit: t.ratio(top, bottom, interval, limit)),
    Command("options", "Options: a summary of every expiry, or the prices, volatility and Greeks for one expiry.",
            [Arg("target", str, "An asset (BTC, TSLA) or one venue's options (bybit:options/BTC)", True),
             Arg("expiry", str, "A date such as 2026-12-25. Leave it out to see every expiry"),
             Arg("strikes", int, "How many strikes, nearest first", default=10),
             Arg("around", float, "Show strikes near this level instead of the current price")],
            lambda t, target, expiry, strikes, around: t.options(target, expiry, strikes, around)),
    Command("odds", "The odds that a price touches a level, or ends above or below it, beside what options say.",
            [Arg("target", str, "An asset, such as BTC or gold", True),
             Arg("by", str, "An end date in New York, such as 2026-12-31. Leave it out to see every date"),
             Arg("pays_on", str, "Only these: touch means at any moment, settle means at the end",
                 choices=tuple(PaysOn)),
             Arg("lines", int, "How many lines for each question, closest to even odds first", default=10),
             Arg("around", float, "Show lines near this level instead")],
            lambda t, target, by, pays_on, lines, around: t.odds(target, by, pays_on, lines, around)),
    Command("portfolio", "What the person's own Bybit accounts hold right now: worth, coins, positions, options, waiting "
                         "orders and exposure. A negative size is a short. It can only read.",
            [Arg("account", str, "Only this account, by its name in the settings")],
            lambda t, account: t.portfolio(account), private=True),
    Command("watch", "Wait for a price. Add a watch, then call wait: it returns when the level is crossed "
                     "or the data goes quiet.",
            [Arg("action", str, "What to do", True, choices=tuple(WATCH_TAKES)),
             Arg("target", str, "For add: " + MARKET), Arg("above", float, "For add: tell me at or above this price"),
             Arg("below", float, "For add: tell me at or below this price"),
             Arg("id", int, "For wait or remove: which watch"),
             Arg("seconds", float, "For wait: how long to wait. It can take 5 seconds if a market is slow",
                 default=50.0)], _watch, changes=True),
    Command("status", "What's connected, what's missing or broken, and whether the US stock market is open.",
            [], lambda t: t.status()),
]}
