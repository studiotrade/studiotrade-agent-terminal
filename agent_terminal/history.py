"""Past prices and funding rates."""

from itertools import pairwise
from typing import TYPE_CHECKING

from . import feed
from .errors import TerminalError
from .model import REAL, Candle, Kind, Market, iso
from .prices import busiest
from .text import tidy

if TYPE_CHECKING:
    from .terminal import Terminal

INTERVALS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}


def history(terminal: "Terminal", target: str, interval: str = "1d", limit: int = 30, funding: bool = False) -> dict:
    """Past prices or funding, oldest first."""
    if interval not in INTERVALS:
        raise TerminalError("bad_interval", f"Use one of: {', '.join(INTERVALS)}")
    if not 1 <= limit <= 1000:
        raise TerminalError("bad_limit", "Ask for between 1 and 1000 rows")
    asset, markets = terminal.catalog.resolve(target)
    if funding:
        return _funding(terminal, asset, markets, limit)
    real = next((m for m in markets if m.kind in REAL), None)
    warnings, missing, candles = [], [], None
    truth = "official figure" if real and real.kind == Kind.OFFICIAL else "real share"
    if real:
        try:
            market, candles = real, feed.candles(terminal, real, interval, limit)
        except TerminalError as error:
            if len(markets) == 1:
                raise
            missing.append({"what": f"history of the {truth}", "why": str(error)})
    if candles is None:
        market = busiest(terminal, asset, [m for m in markets if m is not real])
        candles = feed.candles(terminal, market, interval, limit)
        if real:
            warnings.append(f"This is {market.id}, which trades around the clock. It isn't the {truth}.")
    every = INTERVALS[interval]
    rows = [{"time": iso(candle.time),
             **{name: tidy(value) for name in ("open", "high", "low", "close", "volume")
                if (value := getattr(candle, name)) is not None},
             "complete": market.kind == Kind.OFFICIAL or finished(candle, every, terminal.now())} for candle in candles]
    if len(rows) < limit:
        warnings.append(f"Asked for {limit} rows and got {len(rows)}.")
    if rows and not rows[-1]["complete"]:
        warnings.append("The last row is still in progress.")
    return terminal.answer({"asset": asset, "market": market.id, "unit": market.unit, "interval": interval, "rows": rows},
                           warnings, missing)


def finished(candle: Candle, every: float, now: float) -> bool:
    return candle.time + every <= now if candle.complete is None else candle.complete


def _funding(terminal: "Terminal", asset: str, markets: list[Market], limit: int) -> dict:
    market = busiest(terminal, asset, [m for m in markets if m.kind == Kind.PERP] or markets)
    rates = feed.rates(terminal, market, limit)
    every = {"funding_hours": round(min(b.time - a.time for a, b in pairwise(rates)) / 3600, 2)} if len(rates) > 1 else {}
    return terminal.answer({"asset": asset, "market": market.id, "unit": "rate", **every,
                            "rows": [{"time": iso(rate.time), "rate": rate.rate} for rate in rates]},
                           [f"Asked for {limit} rows and got {len(rates)}."] if len(rates) < limit else [])
