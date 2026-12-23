"""The one door every price comes in through.

Some venues sell tokens in bundles, such as 1000PEPE. Everything is turned into the
price and size of one here, so nothing past this door ever sees a bundle.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING

from .errors import TerminalError
from .model import Book, Candle, Chain, Event, Market, Question, Quote, Rate
from .sources.base import Source

if TYPE_CHECKING:
    from .terminal import Terminal


@contextmanager
def _asking(terminal: "Terminal", source: str, always_asks: bool = True) -> Iterator[Source]:
    """Status hears how every request went. An answer the source gave without asking its venue proves nothing."""
    try:
        yield terminal.sources[source]
    except Exception as error:
        terminal.note(source, error)
        raise
    if always_asks:
        terminal.note(source)


def quote(terminal: "Terminal", market: Market) -> Quote:
    with _asking(terminal, market.source) as source:
        raw = source.quote(market)

    def one(price: float | None) -> float | None:
        return None if price is None else price / market.units

    return replace(raw, bid=one(raw.bid), ask=one(raw.ask), last=one(raw.last), mark=one(raw.mark))


def candles(terminal: "Terminal", market: Market, interval: str, limit: int) -> list[Candle]:
    def one(price: float | None) -> float | None:
        return None if price is None else price / market.units

    with _asking(terminal, market.source) as source:
        raws = source.history(market, interval, limit)
    return [replace(raw, open=one(raw.open), high=one(raw.high), low=one(raw.low), close=raw.close / market.units,
                    volume=None if raw.volume is None else raw.volume * market.units)
            for raw in raws]


def about_history(terminal: "Terminal", market: Market) -> str:
    return terminal.sources[market.source].about_history


def rates(terminal: "Terminal", market: Market, limit: int) -> list[Rate]:
    """A source someone added might send the same moment twice."""
    with _asking(terminal, market.source) as source:
        return list({rate.time: rate for rate in source.funding(market, limit)}.values())


def book(terminal: "Terminal", market: Market) -> Book:
    with _asking(terminal, market.source) as source:
        raw = source.book(market)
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
        return source.options(market)


def questions(terminal: "Terminal", source: str, asset: str) -> list[Question] | None:
    """These are about the price of one, so a venue that asks about a bundle isn't comparable and is left out."""
    listed = [market for market in terminal.catalog.assets().get(asset, []) if market.source == source and market.units == 1]
    with _asking(terminal, source, always_asks=False) as venue:
        found = venue.questions(asset, listed)
    if found is not None:
        terminal.note(source)
    return found


def events(terminal: "Terminal", market: Market) -> list[Event]:
    with _asking(terminal, market.source, always_asks=False) as source:
        return source.events(market)
