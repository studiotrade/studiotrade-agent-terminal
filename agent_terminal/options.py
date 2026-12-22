"""Options: every expiry at a glance, or one expiry strike by strike."""

import statistics
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from typing import TYPE_CHECKING

from . import events, feed
from .errors import TerminalError
from .hours import us_session
from .model import Chain, Market, Option, Side, iso
from .prices import OLD_AFTER_SECONDS
from .text import say, span, tidy

if TYPE_CHECKING:
    from .terminal import Terminal

WIDE_PCT = 10


def options(terminal: "Terminal", target: str, expiry: str | None = None, strikes: int = 10,
            around: float | None = None) -> dict:
    """Without an expiry, a line for each one. With an expiry, the strikes nearest the price."""
    if not 1 <= strikes <= 500:
        raise TerminalError("bad_strikes", "Ask for between 1 and 500 strikes")
    asset, markets = terminal.catalog.resolve(target, options=True)

    def one(market: Market) -> Chain | Exception:
        try:
            return feed.chain(terminal, market)
        except Exception as error:
            return error

    rows, missing, warnings, dates = [], [], [], set()
    with ThreadPoolExecutor(8) as pool:
        for market, chain in zip(markets, pool.map(one, markets), strict=True):
            if not isinstance(chain, Chain):
                terminal.note(market.source, chain)
                missing.append({"what": f"options on {market.id}", "why": say(chain)})
                continue
            terminal.note(market.source)
            live = [option for option in chain.options if option.expiry > terminal.now()]
            dates |= {_date(option) for option in live}
            shown = _nearest([o for o in live if _date(o) == expiry], strikes, around) if expiry else live
            if not shown:
                missing.append({"what": f"options on {market.id}",
                                "why": "None for this expiry" if live else "None listed"})
                continue
            age = max(terminal.now() - chain.time, 0)
            rows.append({"market": market.id, "unit": market.unit, "terms": asdict(chain.terms), "time": iso(chain.time),
                         "age_seconds": round(age, 1), "index": None if chain.index is None else tidy(chain.index),
                         **(_strikes(terminal, chain, live, shown, expiry) if expiry
                            else {"expiries": _expiries(terminal, chain, live)})})
            if age > OLD_AFTER_SECONDS:
                warnings.append(f"{market.id} is old: {span(age)}")
            if expiry:
                warnings += _thin(market, shown)
                if not any(option.bid_size or option.ask_size for option in shown):
                    missing.append({"what": f"how many contracts are on offer at each price on {market.id}",
                                    "why": f"{market.source} leaves that out of its full list"})
    if expiry and dates and not rows:
        raise TerminalError("which_expiry", f"Nothing expires on {expiry}. Ask again with one of these.",
                            choices=sorted(dates))
    session = us_session(terminal.now()) if any(market.region == "US" for market in markets) else {"open": True}
    if not session["open"]:
        warnings.append("The US market is closed, so these are trading without the real share. "
                        f"It reopens at {session['opens']}.")
    changes, unknown = events.notes(terminal, markets)
    return terminal.answer({"asset": asset, "options": rows}, changes + warnings, missing + unknown)


def _date(option: Option) -> str:
    return str(iso(option.expiry))[:10]


def _by_strike(options: list[Option]) -> dict[float, dict[Side, Option]]:
    found: dict[float, dict[Side, Option]] = {}
    for option in sorted(options, key=lambda option: (option.strike, option.side)):
        found.setdefault(option.strike, {})[option.side] = option
    return found


def _nearest(options: list[Option], count: int, around: float | None) -> list[Option]:
    if not options:
        return []
    middle = around or options[0].forward
    kept = sorted({option.strike for option in options}, key=lambda strike: abs(strike - middle))[:count]
    return [option for option in options if option.strike in kept]


def _expiries(terminal: "Terminal", chain: Chain, options: list[Option]) -> list[dict]:
    dates: dict[float, list[Option]] = {}
    for option in options:
        dates.setdefault(option.expiry, []).append(option)
    return [{"expiry": iso(when), **_summary(terminal, chain, dates[when])} for when in sorted(dates)]


def _summary(terminal: "Terminal", chain: Chain, options: list[Option]) -> dict:
    """One expiry. At the money (atm) is the strike nearest the forward price that has both a call and a put."""
    forward = options[0].forward
    row: dict = {"days": round((options[0].expiry - terminal.now()) / 86400, 2), "forward": tidy(forward)}
    pairs = {strike: pair for strike, pair in _by_strike(options).items() if len(pair) == 2}
    if pairs:
        strike = min(pairs, key=lambda strike: abs(strike - forward))
        call, put = pairs[strike][Side.CALL], pairs[strike][Side.PUT]
        row |= {"atm_strike": strike, "atm_iv": call.iv}
        if call.mark is not None and put.mark is not None and chain.index:
            row["atm_straddle_pct_of_index"] = round((call.mark + put.mark) / chain.index * 100, 2)
    call_iv, put_iv = _iv_at_quarter_delta(options, Side.CALL), _iv_at_quarter_delta(options, Side.PUT)
    if call_iv is not None and put_iv is not None:
        row["put_minus_call_iv_at_25_delta"] = round(put_iv - call_iv, 4)
    return {**row, "strikes": len({option.strike for option in options}),
            "open_interest": _total([option.open_interest for option in options]),
            "volume_24h": _total([option.volume_24h for option in options])}


def _total(amounts: list[float | None]) -> float | None:
    known = [amount for amount in amounts if amount is not None]
    return tidy(sum(known)) if known else None


def _iv_at_quarter_delta(options: list[Option], side: Side) -> float | None:
    """Volatility of the option nearest a 0.25 delta, if there's one between 0.15 and 0.35."""
    near = [(abs(abs(option.delta) - 0.25), option.iv) for option in options
            if option.side == side and option.delta is not None and option.iv is not None]
    distance, iv = min(near, default=(1.0, None))
    return iv if distance <= 0.1 else None


def _strikes(terminal: "Terminal", chain: Chain, live: list[Option], shown: list[Option], expiry: str) -> dict:
    everything = [option for option in live if _date(option) == expiry]
    rows = [{"strike": strike, **{str(side): _contract(option) for side, option in pair.items()}}
            for strike, pair in _by_strike(shown).items()]
    left_out = len({option.strike for option in everything}) - len(rows)
    return {"expiry": iso(shown[0].expiry), **_summary(terminal, chain, everything), "chain": rows,
            **({"strikes_left_out": left_out} if left_out else {})}


def _contract(option: Option) -> dict:
    numbers = {name: getattr(option, name) for name in (
        "bid", "ask", "mark", "iv", "bid_iv", "ask_iv", "delta", "gamma", "vega_per_iv_point", "theta_per_day",
        "bid_size", "ask_size", "open_interest", "volume_24h")}
    in_coins = {name: tidy(value) for name in ("coin_bid", "coin_ask", "coin_mark")
                if (value := getattr(option, name)) is not None}
    return {"market": option.market, **in_coins,
            **{name: None if value is None else tidy(value) for name, value in numbers.items()}}


def _thin(market: Market, options: list[Option]) -> list[str]:
    gaps = [(option.ask - option.bid) / (option.ask + option.bid) * 200 for option in options
            if option.bid and option.ask]
    one_sided = len(options) - len(gaps)
    warnings = []
    if one_sided:
        warnings.append(f"{one_sided} of the {len(options)} contracts shown on {market.id} have no buyers "
                        "or no sellers right now.")
    if gaps and statistics.median(gaps) > WIDE_PCT:
        warnings.append(f"The gap between buying and selling on {market.id} is typically {statistics.median(gaps):.0f}% "
                        "of the option's price. The mark is the venue's own estimate, and you may not get it.")
    return warnings
