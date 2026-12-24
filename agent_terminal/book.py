"""Order books, and what a trade of a given size would cost."""

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import TYPE_CHECKING

from . import feed
from .dollars import dollars
from .errors import TerminalError
from .model import NOT_TRADED, REAL, Book, Kind, Market, iso
from .prices import old, strangers
from .text import say, tidy

if TYPE_CHECKING:
    from .terminal import Terminal


def book(terminal: "Terminal", target: str, size: float | None = None, usd: float | None = None) -> dict:
    """The best prices, how much is waiting, and what a given size would cost."""
    if size and usd:
        raise TerminalError("bad_size", "Give a size or a dollar amount, not both")
    if (size is not None and size <= 0) or (usd is not None and usd <= 0):
        raise TerminalError("bad_size", "The size has to be more than zero")
    asset, markets, unsure = terminal.catalog.resolve(target)
    if all(market.kind in NOT_TRADED for market in markets):
        raise TerminalError("not_available", f"{asset} is a published figure, so there's nothing to trade")
    markets = [m for m in markets if m.kind not in REAL and (m.kind != Kind.FUTURE or len(markets) == 1)]
    if not markets:
        raise TerminalError("not_available", f"No connected source has an order book for {asset}")

    def one(market: Market) -> Book | Exception:
        return feed.attempt(partial(feed.book, terminal, market))

    rows, missing, worth = [], unsure, dollars(terminal, {market.unit for market in markets})
    with ThreadPoolExecutor(8) as pool:
        for market, answer in zip(markets, pool.map(one, markets), strict=True):
            if isinstance(answer, Book):
                rows.append(_depth(terminal, market, answer, size, usd, worth.worth(market.unit)))
            else:
                missing.append({"what": f"order book on {market.id}", "why": say(answer)})
    if size or usd:
        rows.sort(key=lambda row: (not row["buy"]["filled"], row["buy"].get("average_usd", 0)))
    warnings = strangers({row["market"]: row["ask"] * worth.worth(row["unit"]) for row in rows})
    warnings += old(rows)
    if size or usd:
        warnings.append("Cheapest to buy comes first, by average_usd. Costs leave out trading fees, and orders can change "
                        "before you trade.")
        if len({row["kind"] in (Kind.PERP, Kind.FUTURE) for row in rows}) > 1:
            warnings.append("Some of these are perps or futures. Those are contracts, and you don't own the asset.")
    warnings += worth.note({market.unit for market in markets})
    return terminal.answer({"asset": asset, "books": rows}, warnings, missing)


def _depth(terminal: "Terminal", market: Market, book: Book, size: float | None, usd: float | None,
           worth: float) -> dict:
    bids, asks = book.bids, book.asks
    middle = (bids[0][0] + asks[0][0]) / 2
    row: dict = {"market": market.id, "kind": market.kind, "unit": market.unit, "time": iso(book.time),
           "age_seconds": round(max(terminal.now() - book.time, 0), 1), "bid": tidy(bids[0][0]), "ask": tidy(asks[0][0]),
           "spread_pct": round((asks[0][0] - bids[0][0]) / middle * 100, 4)}
    want = usd or size
    for name, side in (("buy", asks), ("sell", bids)):
        if want:
            row[name] = _fill(side, want, bool(usd), middle, worth)
        else:
            near = [(p, s) for p, s in side if abs(p / middle - 1) <= 0.005]
            row[f"{name}_within_half_pct_usd"] = round(sum(p * s for p, s in near) * worth)
            if len(near) == len(side):
                row["note"] = "The venue only shows part of its book, so there may be more."
    return row


def _fill(side: list[tuple[float, float]], want: float, in_usd: bool, middle: float, worth: float) -> dict:
    """Walk the book until the size is filled, or until that many dollars have changed hands."""
    left, filled, cost = want, 0.0, 0.0
    for price, available in side:
        each = price * worth if in_usd else 1.0
        take = min(left / each, available)
        left, filled, cost = left - take * each, filled + take, cost + take * price
        if left <= want * 1e-9:
            average = cost / filled
            return {"filled": True, "size": tidy(filled), "average": tidy(average), "average_usd": tidy(average * worth),
                    "worst": tidy(price),
                    "cost_pct": round(abs(average / middle - 1) * 100, 4)}
    return {"filled": False, "usd" if in_usd else "size": tidy(want), "only": tidy(filled),
            "only_usd": tidy(cost * worth),
            "why": f"The {len(side)} best prices we can see don't hold enough. There may be more behind them."}
