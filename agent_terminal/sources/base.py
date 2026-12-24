import threading
import time
from collections.abc import Callable
from typing import Any

from ..errors import TerminalError
from ..model import Book, Candle, Chain, Event, Holdings, Market, Question, Quote, Rate
from ..net import fetch_json

KEEP_SECONDS = 2


class Secrets:
    """Every key and secret in the settings, so an account that's named after one can be spotted. It can't show them."""

    def __init__(self, settings: Any) -> None:
        self._all: set[str] = set()
        look_in = [("", settings)]
        while look_in:
            name, found = look_in.pop()
            if isinstance(found, dict):
                look_in += [(str(inner).lower(), value) for inner, value in found.items()]
            elif isinstance(found, list):
                look_in += [(name, value) for value in found]
            elif isinstance(found, str | int) and name.endswith(("key", "secret", "token", "password")):
                self._all.add(str(found).strip())

    def __repr__(self) -> str:
        return "Secrets(hidden)"

    def __contains__(self, name: object) -> bool:
        return str(name).strip() in self._all


class Source:
    """What a source has to answer. Leave out anything it can't do, and give prices the way the venue does."""

    name = ""
    about = ""
    about_history = ""
    trades_usdt_for_dollars = False
    knows_its_own_list = False
    secrets = Secrets({})

    def __init__(self, config: dict, fetch: Callable[..., Any] = fetch_json) -> None:
        self.config = config
        self.fetch = fetch
        self._kept: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def problem(self) -> str | None:
        """Why this source can't be used yet, such as a missing key."""
        return None

    def now(self) -> float:
        return time.time()

    def markets(self) -> list[Market]:
        """Every market this source lists."""
        return []

    def market_for(self, asset: str, region: str, name: str) -> Market | None:
        """For sources that answer by ticker and don't publish a list."""
        return None

    def confirm(self, market: Market) -> Market:
        """Ask the venue what a market really tracks, when only the names match."""
        return market

    def quote(self, market: Market) -> Quote:
        raise self.unsupported("prices")

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        """Oldest first."""
        raise self.unsupported("price history")

    def funding(self, market: Market, limit: int) -> list[Rate]:
        """Oldest first."""
        raise self.unsupported("funding")

    def book(self, market: Market) -> Book:
        raise self.unsupported("an order book")

    def options(self, market: Market) -> Chain:
        raise self.unsupported("options")

    def events(self, market: Market) -> list[Event]:
        """Splits and dividends the venue lists, recent or coming up."""
        return []

    def questions(self, asset: str, markets: list[Market]) -> list[Question] | None:
        """Yes or no markets on where an asset's price will go, or None if there was nothing to ask the venue.

        `markets` are the ones this source lists for it.
        """
        return None

    def accounts(self) -> list[str]:
        """The names of the person's own accounts here, from the settings file."""
        return []

    def holdings(self, account: str) -> Holdings:
        """What one of those accounts has right now. Errors must never hold a key or an account number."""
        raise self.unsupported("accounts")

    def back_through(self, ask: Callable[[float], list[Rate]], limit: int) -> list[Rate]:
        """Venues only give a few hundred rates at a time, so ask for older ones until there are enough or none left.

        One sent twice counts once.
        """
        rates: list[Rate] = []
        end = self.now()
        while len(rates) < limit and (older := {rate.time: rate for rate in ask(end) if rate.time <= end}):
            rates = [*older.values(), *rates]
            end = rates[0].time - 1
        return rates[-limit:]

    def keep(self, name: str, ask: Callable[[], Any]) -> Any:
        """For numbers that come for many markets at once: ask one time, and use the answer for two seconds."""
        with self._lock:
            when, answer = self._kept.get(name, (0, None))
            if answer is None or time.monotonic() - when > KEEP_SECONDS:
                answer = ask()
                self._kept[name] = (time.monotonic(), answer)
            return answer

    def unsupported(self, what: str, **details: Any) -> TerminalError:
        return TerminalError("not_available", f"{self.name} doesn't offer {what} for this market", **details)
