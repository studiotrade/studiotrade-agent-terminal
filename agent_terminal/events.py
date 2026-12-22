"""Splits and dividends that could change what a price or a contract means."""

from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from . import feed
from .model import Event, Happening, Kind, Market, iso
from .text import say

if TYPE_CHECKING:
    from .terminal import Terminal


def notes(terminal: "Terminal", markets: list[Market], share_traded: float | None = None) -> tuple[list[str], list[dict]]:
    """Warnings, and what we couldn't find out. `share_traded` is when the real share last traded, if we have its price."""
    contracts = [m for m in markets if m.asset.startswith("stock:") and m.kind in (Kind.PERP, Kind.OPTIONS)]
    warnings, missing = [], []

    def one(market: Market) -> list[Event] | Exception:
        try:
            return feed.events(terminal, market)
        except Exception as error:
            return error

    with ThreadPoolExecutor(8) as pool:
        for market, found in zip(contracts, pool.map(one, contracts), strict=True):
            if isinstance(found, Exception):
                missing.append({"what": f"splits and dividends on {market.id}", "why": say(found)})
                continue
            warnings += [text for event in found if (text := _say(event, market, terminal.now(), share_traded))]
            if market.kind == Kind.OPTIONS and not any(event.what == Happening.DIVIDEND for event in found):
                missing.append({"what": f"dividends coming up on {market.id}",
                                "why": f"{market.source} lists none, which doesn't prove there are none"})
    return warnings, missing


def _say(event: Event, market: Market, now: float, share_traded: float | None) -> str:
    when = "is under way" if event.time <= now else f"is due at {iso(event.time)}"
    if event.what == Happening.DIVIDEND:
        return "" if event.done else (f"A dividend of {event.amount:g} {event.currency} a share on {market.id} {when}. "
                                      "Prices usually drop by about that much.")
    split = f"{event.amount:g}-for-1 split" if event.what == Happening.SPLIT else f"1-for-{event.amount:g} reverse split"
    if not event.done:
        return (f"A {split} on {market.id} {when}. The price will change by {event.amount:g} times, trading may pause, "
                "and contracts can be renamed. Look them up again afterwards.")
    stale = " The real share last traded before it, so the gap between them means nothing yet." \
        if share_traded is not None and share_traded < event.time else ""
    return (f"{market.id} had a {split} at {iso(event.time)}. "
            f"Any level noted before then is {event.amount:g} times out.{stale}")
