"""Prices everywhere something trades, compared with each other and with the real share."""

import statistics
from typing import TYPE_CHECKING

from . import events
from .dollars import dollars
from .errors import TerminalError
from .hours import in_words, us_session
from .model import NOT_TRADED, OLD_AFTER_SECONDS, REAL, Kind, Link, Market, Quote, Unit, from_iso, iso, name_of
from .text import say, span, tidy, yearly_pct

if TYPE_CHECKING:
    from .terminal import Terminal

OLD_FIGURE_SECONDS = 5 * 86400
FAR_APART_PCT = 10
WIDE_PCT = 1
IN_POINTS = {"yield", "rate", "borrow"}
NOTHING_REAL = {
    "commodity": "These are contracts on crypto exchanges, and their data doesn't say if they follow spot or which "
                 "futures month.",
    "index": "These are contracts on crypto exchanges that follow the index around the clock.",
    "fx": "These are contracts on crypto exchanges that follow the exchange rate around the clock."}


def price(terminal: "Terminal", target: str, futures: bool) -> dict:
    """What it costs everywhere it trades, next to the real thing."""
    asset, markets, unsure = terminal.catalog.resolve(target)
    skipped = [m for m in markets if m.kind == Kind.FUTURE] if len(markets) > 1 and not futures else []
    rows, missing, real = [], unsure, None
    for market, quote in terminal.quotes([m for m in markets if m not in skipped]):
        if isinstance(quote, Exception):
            last = terminal.store.load(f"last:{market.id}")
            missing.append({"what": f"price on {market.id}", "why": say(quote), **({"last_seen": last} if last else {})})
        elif market.kind in REAL:
            real = _row(terminal, market, quote)
        else:
            rows.append(_row(terminal, market, quote))
    rows.sort(key=lambda row: -(row.get("volume_24h_usd") or 0))
    warnings = _compare(terminal, asset, next((m.region for m in markets if m.region), ""), rows, real, missing)
    shown = {row["market"] for row in rows}
    changes, unknown = events.notes(terminal, [market for market in markets if market.id in shown],
                                    from_iso(real["time"]) if real else None)
    warnings, missing = changes + warnings, missing + unknown
    if skipped:
        missing.append({"what": f"{len(skipped)} dated futures", "why": "Left out. Ask with futures on to include them."})
    return terminal.answer({"asset": asset, **({"name": name_of(markets)} if name_of(markets) else {}),
                         **({"real": real} if real else {}), "markets": rows}, warnings, missing)


def _row(terminal: "Terminal", market: Market, quote: Quote) -> dict:
    age = None if quote.time is None else terminal.now() - quote.time
    numbers = {"price": quote.price, "bid": quote.bid, "ask": quote.ask, "last": quote.last, "mark": quote.mark}
    row = {"market": market.id, "kind": market.kind,
           **{key: tidy(value) for key, value in numbers.items() if value is not None}}
    row |= {"unit": market.unit, "time": iso(quote.time), "time_from": quote.time_from,
            "age_seconds": None if age is None else round(max(age, 0), 1),
            "link": Link.CONFIRMED if market.link == Link.UNCHECKED else market.link}
    if quote.funding_rate is not None:
        row |= {"funding_rate": quote.funding_rate, "funding_hours": quote.funding_hours}
        if quote.funding_hours:
            row["funding_yearly_pct"] = yearly_pct(quote.funding_rate, quote.funding_hours)
    for name in ("volume_24h_usd", "open_interest_usd"):
        if (dollars := getattr(quote, name)) is not None:
            row[name] = round(dollars)
    if market.units != 1:
        row["units"] = market.units
    if quote.note:
        row["note"] = quote.note
    return row


def _compare(terminal: "Terminal", asset: str, region: str, rows: list[dict], real: dict | None,
             missing: list[dict]) -> list[str]:
    warnings, units = old(rows), {row["unit"] for row in rows}
    worth = dollars(terminal, units if len(rows) > 1 or real else set())
    for row in rows:
        if row["unit"] == Unit.USDT and worth.usdt:
            row["price_usd"] = tidy(row["price"] * worth.usdt)
    in_dollars = {row["market"]: row.get("price_usd", row["price"]) for row in rows}
    prices = list(in_dollars.values())
    for row in rows:
        gap = (row["ask"] / row["bid"] - 1) * 100 if row.get("bid") and row.get("ask") else 0
        if gap > WIDE_PCT:
            warnings.append(f"{row['market']} has a {gap:.1f}% gap between buyers and sellers, so its price is a guess.")
    base, compared = (real["price"], "vs_real_pct") if real else (statistics.median(prices), "vs_median_pct") \
        if len(prices) > 2 else (None, "")
    in_points, bond = asset.split(":")[0] in IN_POINTS, asset.startswith("yield:")
    if base is not None and in_points:
        for row in rows:
            row["vs_official_points" if real else "vs_median_points"] = round(row["price"] - base, 4)
    elif base:
        for row in rows:
            row[compared] = round((in_dollars[row["market"]] / base - 1) * 100, 3)
    if not in_points:
        truth = "real share" if asset.startswith("stock:") else "official figure"
        warnings += strangers(in_dollars, real["price"], truth) if real and real["price"] else strangers(in_dollars)
    if bond and rows:
        warnings.append("These perps are priced as the yield itself, so buying one gains when the yield rises. "
                        "That's when bonds fall.")
    if bond and real and rows:
        warnings.append(f"The official yield is {span(real['age_seconds'])} old and only comes out once a business day, "
                        "so a gap may just be news since then.")
    if real and real["market"].startswith("bis:"):
        warnings.append(f"This figure is {span(real['age_seconds'])} old, and the BIS can take over a week to show a "
                        f"change. If there's been a decision since {str(real['time'])[:10]}, check the central bank's own "
                        "site.")
    elif real and real["kind"] == Kind.OFFICIAL and real["age_seconds"] > OLD_FIGURE_SECONDS:
        warnings.append(f"This figure is {span(real['age_seconds'])} old. Anything decided since then isn't in it.")
    middle = statistics.median(prices) if len(prices) > 1 else None
    for row in rows:
        if row["link"] == Link.TICKER_ONLY and middle and abs(in_dollars[row["market"]] / middle - 1) < 0.02:
            row["link"] = Link.TICKER_AND_PRICE
    if (why := NOTHING_REAL.get(asset.split(":")[0])) and not real and any(row["kind"] not in NOT_TRADED for row in rows):
        missing.append({"what": f"the real price behind {asset}", "why": f"No connected source has it. {why}"})
    if asset.startswith("stock:"):
        warnings += _real_share(terminal, real, missing, region)
    return warnings + (worth.note(units) if base and not in_points else [])


def _real_share(terminal: "Terminal", real: dict | None, missing: list[dict], region: str) -> list[str]:
    """Adds what we know about the real share. If Alpaca has a key and failed, that's already in `missing`."""
    session = us_session(terminal.now()) if region == "US" else {}
    closed = in_words(session) if session and not session["open"] else ""
    if not real:
        if not any(entry["what"].startswith("price on alpaca:") for entry in missing):
            source = terminal.sources.get("alpaca")
            if region != "US":
                why = f"No connected source covers {region or 'these'} shares."
            else:
                why = (source and source.problem()) or "No connected source has it."
            missing.append({"what": "the real share price", "why": why})
        return [f"{closed} There's no real share price here to compare with. "
                f"Regular trading opens at {session['opens']}."] \
            if closed else []
    if session:
        real["session"] = session["trading"]
    if closed:
        return [f"{closed} The real share price is {span(real['age_seconds'])} old, so gaps "
                f"against it may be out of date. Regular trading opens at {session['opens']}."]
    if real["age_seconds"] > 900:
        return [f"The real share price is {span(real['age_seconds'])} old although the market is open."]
    return []


def old(rows: list[dict]) -> list[str]:
    ages = {row["market"]: row["age_seconds"] for row in rows}
    return [f"{market} is old: " + ("no time given" if age is None else span(age)) for market, age in ages.items()
            if age is None or age > OLD_AFTER_SECONDS]


def busiest(terminal: "Terminal", asset: str, markets: list[Market]) -> Market:
    """The market to use when only an asset is named: the one with the most trading.

    The choice is kept for an hour, for the same list of markets. The busiest perp isn't always the busiest market.
    """
    if len(markets) == 1:
        return markets[0]
    choices = [market for market in markets if market.kind not in {Kind.FUTURE, *REAL}]
    key = f"busiest:{[market.id for market in choices]}"
    saved = terminal.store.load(key, 3600, terminal.now())
    match = next((m for m in markets if m.id == saved), None)
    if match:
        return match
    live = [(m, q) for m, q in terminal.quotes(choices) if isinstance(q, Quote)]
    if not live:
        raise TerminalError("no_price", f"No market for {asset} has a price right now", problems=terminal.problems())
    best = max(live, key=lambda pair: pair[1].volume_24h_usd or 0)[0]
    terminal.store.save(key, best.id, terminal.now())
    return best


def strangers(prices: dict[str, float], real: float | None = None, called: str = "middle price") -> list[str]:
    """Markets priced so differently that they're probably not the same thing."""
    if not real and not any(prices.values()):
        return []
    if not real and len(prices) == 2:
        (one, a), (two, b) = prices.items()
        far = abs(a - b) / abs(b or a) * 100
        return [f"{one} and {two} are {far:.0f}% apart. They may not track the same thing."] if far > FAR_APART_PCT else []
    middle = real or statistics.median(prices.values())
    if not middle:
        return ["The middle price is zero, so how far apart these are can't be given as a percentage."]
    return [f"{market} is {(price / middle - 1) * 100:+.0f}% from the {called}. "
            "It may not track the same thing." for market, price in prices.items()
            if abs(price / middle - 1) * 100 > FAR_APART_PCT]
