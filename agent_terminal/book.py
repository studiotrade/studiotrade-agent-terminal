"""Order books, and what a trade of a given size would cost."""

from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from . import feed
from .errors import TerminalError
from .model import NOT_TRADED, REAL, Book, Kind, Market, iso
from .prices import OLD_AFTER_SECONDS, strangers
from .text import say, span, tidy

if TYPE_CHECKING:
    from .terminal import Terminal


def book(terminal: "Terminal", target: str, size: float | None = None, usd: float | None = None) -> dict:
    """The best prices, how much is waiting, and what a given size would cost."""
    if size and usd:
        raise TerminalError("bad_size", "Give a size or a dollar amount, not both")
    if (size is not None and size <= 0) or (usd is not None and usd <= 0):
        raise TerminalError("bad_size", "The size has to be more than zero")
    asset, markets = terminal.catalog.resolve(target)
    if all(market.kind in NOT_TRADED for market in markets):
        raise TerminalError("not_available", f"{asset} is a published figure, so there's nothing to trade")
    markets = [m for m in markets if m.kind not in REAL and (m.kind != Kind.FUTURE or len(markets) == 1)]

    def one(market: Market) -> Book | Exception:
        try:
            return feed.book(terminal, market)
        except Exception as error:
            return error

    rows, missing = [], []
    with ThreadPoolExecutor(8) as pool:
        for market, answer in zip(markets, pool.map(one, markets), strict=True):
            if isinstance(answer, Book):
                terminal.note(market.source)
                rows.append(_depth(terminal, market, answer, size, usd))
            else:
                terminal.note(market.source, answer)
                missing.append({"what": f"order book on {market.id}", "why": say(answer)})
    if size or usd:
        rows.sort(key=lambda row: (not row["buy"]["filled"], row["buy"].get("average", 0)))
    warnings = strangers({row["market"]: row["ask"] for row in rows})
    warnings += [f"{row['market']} is old: {span(row['age_seconds'])}" for row in rows
                 if row["age_seconds"] > OLD_AFTER_SECONDS]
    if size or usd:
        warnings.append("Cheapest to buy comes first. Costs leave out trading fees, and orders can change before you trade.")
        if len({row["kind"] in (Kind.PERP, Kind.FUTURE) for row in rows}) > 1:
            warnings.append("Some of these are perps or futures. Those are contracts, and you don't own the asset.")
    return terminal.answer({"asset": asset, "books": rows}, warnings, missing)


def _depth(terminal: "Terminal", market: Market, book: Book, size: float | None, usd: float | None) -> dict:
    bids, asks = book.bids, book.asks
    middle = (bids[0][0] + asks[0][0]) / 2
    row: dict = {"market": market.id, "kind": market.kind, "unit": market.unit, "time": iso(book.time),
           "age_seconds": round(max(terminal.now() - book.time, 0), 1), "bid": tidy(bids[0][0]), "ask": tidy(asks[0][0]),
           "spread_pct": round((asks[0][0] - bids[0][0]) / middle * 100, 4)}
    want = size or (usd / middle if usd else None)
    for name, side in (("buy", asks), ("sell", bids)):
        if want:
            row[name] = _fill(side, want, middle)
        else:
            near = [(p, s) for p, s in side if abs(p / middle - 1) <= 0.005]
            row[f"{name}_within_half_pct_usd"] = round(sum(p * s for p, s in near))
            if len(near) == len(side):
                row["note"] = "The venue only shows part of its book, so there may be more."
    return row


def _fill(side: list[tuple[float, float]], want: float, middle: float) -> dict:
    """Walk the book until the size is filled."""
    left, cost, worst = want, 0.0, side[0][0]
    for price, size in side:
        take = min(left, size)
        left, cost, worst = left - take, cost + take * price, price
        if left <= want * 1e-9:
            average = cost / want
            return {"filled": True, "size": tidy(want), "average": tidy(average), "worst": tidy(worst),
                    "cost_pct": round(abs(average / middle - 1) * 100, 4)}
    return {"filled": False, "size": tidy(want), "only": tidy(want - left),
            "why": "Not enough visible orders for this size"}
