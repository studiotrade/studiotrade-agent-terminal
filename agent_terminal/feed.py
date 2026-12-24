"""The one door every price comes in through.

Some venues sell tokens in bundles, such as 1000PEPE. Everything is turned into the
price and size of one here, so nothing past this door ever sees a bundle.
"""

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, TypeVar

from .errors import TerminalError
from .model import Book, Candle, Chain, Coin, Event, Holdings, Market, Order, Position, Question, Quote, Rate, iso
from .sources.base import Source
from .text import say

if TYPE_CHECKING:
    from .terminal import Terminal

LINE_TIMES = ("ends", "time", "counting_since", "may_end_earlier")
Answer = TypeVar("Answer")
Dated = TypeVar("Dated")
Held = TypeVar("Held", Coin, Position, Order)
SIZES = ("size", "filled")
LEVELS = ("entry", "mark", "liquidation", "stop", "take_profit", "stop_limit", "take_profit_limit", "trailing_stop_distance",
          "price", "trigger")


def attempt(ask: Callable[[], Answer]) -> Answer | Exception:
    """The answer, or why the source couldn't give one. If our own database is broken, nothing works, so that's raised."""
    try:
        return ask()
    except sqlite3.Error:
        raise
    except Exception as error:
        return error


@contextmanager
def _asking(terminal: "Terminal", source: str, always_asks: bool = True) -> Iterator[Source]:
    """Status hears how every request went. An answer the source gave without asking its venue proves nothing.

    Unpack the answer in here, so one that makes no sense counts as a failure.
    """
    try:
        yield terminal.sources[source]
    except sqlite3.Error as error:
        problem = TerminalError("source_error", say(error))
        terminal.note(source, problem)
        raise problem from error
    except Exception as error:
        terminal.note(source, error)
        raise
    if always_asks:
        terminal.note(source)


def _dated(thing: Dated, *times: str) -> Dated:
    """Fails here if a time isn't one, such as milliseconds. Further in, it would stop every other source's answer too."""
    for name in times or ("time",):
        iso(getattr(thing, name))
    return thing


def _as_saved(market: Market) -> dict:
    """Fails here if a market holds something that can't be saved."""
    return json.loads(json.dumps(market.as_dict()))


def listed(terminal: "Terminal", name: str) -> list[dict]:
    """Every market a source has. If the list isn't there, that's a failure, and not a ticker someone got wrong."""
    with _asking(terminal, name, always_asks=False) as source:
        try:
            rows = [_as_saved(market) for market in source.markets()]
        except TerminalError as error:
            raise TerminalError("source_error", str(error)) from None
    if rows and not source.knows_its_own_list:
        terminal.note(name)
    return rows


def confirm(terminal: "Terminal", market: Market) -> Market:
    with _asking(terminal, market.source, always_asks=False) as source:
        confirmed = Market(**_as_saved(source.confirm(market)))
    if confirmed != market:
        terminal.note(market.source)
    return confirmed


def quote(terminal: "Terminal", market: Market) -> Quote:
    def one(price: float | None) -> float | None:
        return None if price is None else price / market.units

    with _asking(terminal, market.source) as source:
        raw = _dated(source.quote(market))
        return replace(raw, bid=one(raw.bid), ask=one(raw.ask), last=one(raw.last), mark=one(raw.mark))


def candles(terminal: "Terminal", market: Market, interval: str, limit: int) -> list[Candle]:
    def one(price: float | None) -> float | None:
        return None if price is None else price / market.units

    with _asking(terminal, market.source) as source:
        return [replace(raw, open=one(raw.open), high=one(raw.high), low=one(raw.low), close=raw.close / market.units,
                        volume=None if raw.volume is None else raw.volume * market.units)
                for raw in map(_dated, source.history(market, interval, limit))]


def about_history(terminal: "Terminal", market: Market) -> str:
    return terminal.sources[market.source].about_history


def rates(terminal: "Terminal", market: Market, limit: int) -> list[Rate]:
    """A source someone added might send the same moment twice."""
    with _asking(terminal, market.source) as source:
        return list({rate.time: rate for rate in map(_dated, source.funding(market, limit))}.values())


def book(terminal: "Terminal", market: Market) -> Book:
    with _asking(terminal, market.source) as source:
        raw = _dated(source.book(market))
        if not raw.bids or not raw.asks:
            raise TerminalError("one_sided", "One side is empty")
        if min(raw.bids[0][0], raw.asks[0][0]) <= 0:
            raise TerminalError("no_price", "The best price on one side isn't above zero")
        bids, asks = ([(price / market.units, size * market.units) for price, size in side] for side in (raw.bids, raw.asks))
        return Book(time=raw.time, bids=bids, asks=asks)


def chain(terminal: "Terminal", market: Market) -> Chain:
    """Venues already quote these per unit of the asset. None sells options on bundles, so refuse one if it turns up."""
    if market.units != 1:
        raise TerminalError("not_supported", f"{market.id} is priced in bundles, and options on those aren't supported yet")
    with _asking(terminal, market.source) as source:
        found = _dated(source.options(market))
        return replace(found, options=[_dated(option, "expiry") for option in found.options])


def questions(terminal: "Terminal", source: str, asset: str) -> list[Question] | None:
    """These are about the price of one, so a venue that asks about a bundle isn't comparable and is left out."""
    known = [market for market in terminal.catalog.assets().get(asset, []) if market.source == source and market.units == 1]
    with _asking(terminal, source, always_asks=False) as venue:
        answer = venue.questions(asset, known)
        found = None if answer is None else [
            replace(question, lines=[_dated(line, *LINE_TIMES) for line in question.lines]) for question in answer]
    if found is not None:
        terminal.note(source)
    return found


def events(terminal: "Terminal", market: Market) -> list[Event]:
    with _asking(terminal, market.source, always_asks=False) as source:
        found = [_dated(event) for event in source.events(market)]
    if found:
        terminal.note(market.source)
    return found


def accounts(terminal: "Terminal") -> list[tuple[str, str]]:
    """The source and name of every account in the settings."""
    return [(source.name, account) for source in terminal.sources.values() for account in source.accounts()]


def holdings(terminal: "Terminal", source: str, account: str) -> Holdings:
    """What an account has, tied to assets. Nothing about it is saved, so status never hears how this went."""
    listed = terminal.catalog.listed_on(source)
    found = _dated(terminal.sources[source].holdings(account))
    return replace(found, coins=found.coins and [_tied(coin, listed) for coin in found.coins],
                   positions=[_dated(_tied(position, listed), "maintenance_margin_changes", "leverage_changes")
                              for position in found.positions],
                   orders=[_dated(_tied(order, listed), "placed") for order in found.orders])


def _tied(held: Held, listed: dict[str, Market]) -> Held:
    """Adds its asset, and turns bundles into one. A coin's amount and a size in dollars stay as they are."""
    market = next((listed[name] for name in held.listed_as if name in listed), None)
    if not market:
        return held
    if isinstance(held, Coin):
        return replace(held, asset=market.asset)
    changed = {name: value / market.units for name in LEVELS if (value := getattr(held, name, None)) is not None}
    if not held.size_in:
        changed |= {name: value * market.units for name in SIZES if (value := getattr(held, name, None)) is not None}
    return replace(held, asset=market.asset, units=market.units, **changed)
