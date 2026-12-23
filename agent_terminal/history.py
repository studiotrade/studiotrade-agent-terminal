"""Past prices and funding rates."""

from itertools import pairwise
from typing import TYPE_CHECKING

from . import feed
from .errors import TerminalError
from .model import REAL, Candle, Kind, Market, iso
from .prices import busiest
from .text import tidy, yearly_pct

if TYPE_CHECKING:
    from .terminal import Terminal

INTERVALS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
LONG_ENOUGH_FOR_DIVIDENDS = 30 * 86400


def history(terminal: "Terminal", target: str, interval: str, limit: int, funding: bool) -> dict:
    """Past prices or funding, oldest first."""
    if interval not in INTERVALS:
        raise TerminalError("bad_interval", f"Use one of: {', '.join(INTERVALS)}")
    if not 1 <= limit <= 1000:
        raise TerminalError("bad_limit", "Ask for between 1 and 1000 rows")
    asset, markets, unsure = terminal.catalog.resolve(target)
    if funding:
        return _funding(terminal, asset, markets, limit, unsure)
    real = next((m for m in markets if m.kind in REAL), None)
    warnings, missing, candles = [], unsure, None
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
    span = candles[-1].time - candles[0].time if candles else 0
    if span > LONG_ENOUGH_FOR_DIVIDENDS and (note := feed.about_history(terminal, market)):
        warnings.append(note)
    warnings += todays_shares_per_token(market)
    if rows and not rows[-1]["complete"]:
        warnings.append("The last row is still in progress.")
    return terminal.answer({"asset": asset, "market": market.id, "unit": market.unit, "interval": interval, "rows": rows},
                           warnings, missing)


def todays_shares_per_token(market: Market) -> list[str]:
    """Venues don't publish what it used to be. A bundle, such as 1000PEPE, always holds the same number."""
    if market.kind != Kind.TOKEN or market.units == 1:
        return []
    return [f"Past prices on {market.id} are for one share, worked out from today's {market.units:g} shares per token. "
            "Dividends raise that number and splits change it, so older prices here can be off, usually a little too low."]


def finished(candle: Candle, every: float, now: float) -> bool:
    return candle.time + every <= now if candle.complete is None else candle.complete


def _funding(terminal: "Terminal", asset: str, markets: list[Market], limit: int, unsure: list[dict]) -> dict:
    market = busiest(terminal, asset, [m for m in markets if m.kind == Kind.PERP] or markets)
    rates = feed.rates(terminal, market, limit)
    summary = {}
    if len(rates) > 1:
        hours = round(min(b.time - a.time for a, b in pairwise(rates)) / 3600, 2)
        paid = [rate.rate for rate in rates]
        covered = (rates[-1].time - rates[0].time) / 3600 + hours
        summary = {"funding_hours": hours, "average": tidy(sum(paid) / len(paid)),
                   "average_yearly_pct": yearly_pct(sum(paid), covered),
                   "highest": max(paid), "lowest": min(paid), "times_buyers_paid": sum(rate > 0 for rate in paid),
                   "times_sellers_paid": sum(rate < 0 for rate in paid)}
    return terminal.answer({"asset": asset, "market": market.id, "unit": "rate", **summary,
                            "rows": [{"time": iso(rate.time), "rate": rate.rate} for rate in rates]},
                           [f"Asked for {limit} rows and got {len(rates)}. That's all {market.source} has for it."]
                           if len(rates) < limit else [], unsure)
