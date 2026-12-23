"""One price divided by another, now and in the past, such as bitcoin against the Nasdaq 100."""

from itertools import product
from typing import TYPE_CHECKING

from . import feed
from .errors import TerminalError
from .history import INTERVALS, finished, todays_shares_per_token
from .model import REAL, Kind, Market, Quote, iso
from .prices import busiest, old
from .text import say, tidy

if TYPE_CHECKING:
    from .terminal import Terminal


def ratio(terminal: "Terminal", top: str, bottom: str, interval: str, limit: int) -> dict:
    """Both come from the same venue when one has both. Past prices are only divided when they're from the same moment."""
    if interval not in INTERVALS:
        raise TerminalError("bad_interval", f"Use one of: {', '.join(INTERVALS)}")
    if not 2 <= limit <= 1000:
        raise TerminalError("bad_limit", "Ask for between 2 and 1000 rows")
    (over, over_markets, unsure), (under, under_markets, unsure_too) = map(terminal.catalog.resolve, (top, bottom))
    if over == under:
        raise TerminalError("same_thing", f"{top} and {bottom} are both {over}. Use price to compare its markets.")
    one, two = _pair(terminal, (over, over_markets), (under, under_markets))
    top_now, bottom_now, every, now = _now(terminal, one), _now(terminal, two), INTERVALS[interval], terminal.now()
    if not bottom_now["price"]:
        raise TerminalError("not_available", f"{two.id} is at zero right now, so nothing can be divided by it")
    current = top_now["price"] / bottom_now["price"]
    first, second = ({candle.time: candle for candle in feed.candles(terminal, market, interval, limit)}
                     for market in (one, two))
    shared = sorted(first.keys() & second.keys())
    both = [time for time in shared if second[time].close]
    zeros = len(shared) - len(both)
    past = {time: first[time].close / second[time].close for time in both}
    done = {time for time in both if finished(first[time], every, now) and finished(second[time], every, now)}
    rows = [{"time": iso(time), "ratio": tidy(value), "complete": time in done} for time, value in past.items()]
    return terminal.answer({"ratio": tidy(current), "top": top_now, "bottom": bottom_now, "interval": interval,
                            **_range(current, [value for time, value in past.items() if time in done]),
                            "rows": rows}, _warnings(top_now, bottom_now, len(shared), limit)
                           + ([f"Past rows left out because {two.id} was at zero: {zeros}."] if zeros else [])
                           + todays_shares_per_token(one) + todays_shares_per_token(two),
                           unsure + unsure_too)


def _now(terminal: "Terminal", market: Market) -> dict:
    quote = terminal.quote(market)
    if isinstance(quote, Exception):
        raise TerminalError("no_price", f"{market.id} has no price right now. {say(quote)}")
    age = None if quote.time is None else round(max(terminal.now() - quote.time, 0), 1)
    return {"asset": market.asset, "market": market.id, "kind": market.kind, "unit": market.unit,
            "price": tidy(quote.price or 0), "time": iso(quote.time), "age_seconds": age}


def _pair(terminal: "Terminal", *sides: tuple[str, list[Market]]) -> tuple[Market, Market]:
    """Two markets of the same kind on one venue, picking the pair whose quieter side trades the most, then the busier."""
    shared = [(one, two) for one, two in product(sides[0][1], sides[1][1])
              if (one.source, one.kind) == (two.source, two.kind) and one.kind != Kind.FUTURE]
    if len(shared) == 1:
        return shared[0]
    if shared:
        markets = {market.id: market for pair in shared for market in pair}
        traded = {market.id: quote.volume_24h_usd or 0 for market, quote in terminal.quotes(list(markets.values()))
                  if isinstance(quote, Quote)}
        return max(shared, key=lambda pair: sorted(traded.get(market.id, -1) for market in pair))
    one, two = (busiest(terminal, asset, [market for market in markets if market.kind not in REAL] or markets)
                for asset, markets in sides)
    return one, two


def _range(current: float, past: list[float]) -> dict:
    if not past:
        return {}
    return {"low": tidy(min(past)), "high": tidy(max(past)), "average": tidy(sum(past) / len(past)),
            "past_rows_below_now_pct": round(sum(value < current for value in past) / len(past) * 100)}


def _warnings(top: dict, bottom: dict, got: int, asked: int) -> list[str]:
    warnings = old([top, bottom])
    if top["market"].split(":")[0] != bottom["market"].split(":")[0]:
        warnings.append(f"No venue has both, so this divides {top['market']} by {bottom['market']}.")
    if top["unit"] != bottom["unit"]:
        warnings.append(f"One is priced in {top['unit']} and the other in {bottom['unit']}. This counts them as equal.")
    if any(side["asset"].startswith("stock:") and side["kind"] != Kind.STOCK for side in (top, bottom)):
        warnings.append("This uses contracts that trade around the clock. They can drift from the real share.")
    if got < asked:
        warnings.append(f"Asked for {asked} rows, and both had a price at the same moment in {got} of them.")
    return warnings
