"""Past prices and funding rates."""

from itertools import pairwise
from typing import TYPE_CHECKING

from .errors import TerminalError
from .model import Kind, iso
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
    real = next((m for m in markets if m.kind == Kind.STOCK), None)
    if funding:
        markets = [m for m in markets if m.kind == Kind.PERP] or markets
    market, rows, warnings, missing = markets[0], None, [], []
    if real and not funding:
        try:
            market, rows = real, terminal.sources[real.source].history(real, interval, limit)
        except TerminalError as error:
            if len(markets) == 1:
                raise
            missing.append({"what": "history of the real share", "why": str(error)})
    if rows is None:
        market = busiest(terminal, asset, [m for m in markets if m is not real] or markets)
        source = terminal.sources[market.source]
        rows = source.funding(market, limit) if funding else source.history(market, interval, limit)
        if real and not funding:
            warnings.append(f"This is {market.id}, which trades around the clock. It isn't the real share.")
    extra = {} if funding else {"interval": interval}
    if funding and len(rows) > 1:
        extra["funding_hours"] = round(min(b["time"] - a["time"] for a, b in pairwise(rows)) / 3600, 2)
    if not funding:
        for row in rows:
            row["complete"] = row["time"] + INTERVALS[interval] <= terminal.now()
            for key in ("open", "high", "low", "close"):
                row[key] = tidy(row[key] / market.units)
            row["volume"] = tidy(row["volume"] * market.units)
    for row in rows:
        row["time"] = iso(row["time"])
    if len(rows) < limit:
        warnings.append(f"Asked for {limit} rows and got {len(rows)}.")
    if not funding and rows and not rows[-1]["complete"]:
        warnings.append("The last row is still in progress.")
    return terminal.answer({"asset": asset, "market": market.id, "unit": "rate" if funding else market.unit,
                         **extra, "rows": rows}, warnings, missing)
