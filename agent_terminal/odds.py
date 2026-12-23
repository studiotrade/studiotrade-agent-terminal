"""Odds from yes or no markets, beside what option prices say about the same level."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import TYPE_CHECKING, NamedTuple

from . import feed
from .errors import TerminalError
from .greeks import price
from .hours import NEW_YORK
from .model import Chain, Kind, Line, Option, PaysOn, Question, Side, iso
from .names import ONLY_ODDS
from .text import say, tidy

if TYPE_CHECKING:
    from .terminal import Terminal

WIDEST_GAP = 0.1
FURTHEST_EXPIRY = 0.35
STRIKE_STEP = 0.005


class Smile(NamedTuple):
    """One expiry's volatility at each strike, using the side that's out of the money."""

    market: str
    expiry: float
    forward: float
    ivs: list[tuple[float, float]]


def odds(terminal: "Terminal", target: str, by: str | None, pays_on: str | None, lines: int,
         around: float | None) -> dict:
    """Without a date, how many lines end on each one. With a date, the lines."""
    if not 1 <= lines <= 500:
        raise TerminalError("bad_lines", "Ask for between 1 and 500 lines")
    named = ONLY_ODDS.get(target.strip().upper(), target)
    asset = named if named in ONLY_ODDS.values() else terminal.catalog.resolve(target)[0]
    found, missing = _everything(terminal, asset)
    found = [question for question in found if question.ends > terminal.now() and pays_on in (None, question.pays_on)]
    if not found:
        return terminal.answer({"asset": asset, "questions": []}, [], [*missing, {
            "what": f"odds on {asset}", "why": "No connected source has any open right now"}])
    days: dict[str, list[Question]] = {}
    for question in sorted(found, key=lambda question: question.ends):
        days.setdefault(_day(question), []).append(question)
    if by is None:
        return terminal.answer({"asset": asset, "dates": [_overview(day, days[day]) for day in days]}, [], missing)
    if by not in days:
        raise TerminalError("which_date", f"Nothing ends on {by} in New York. Ask again with one of these.",
                            choices=list(days))
    smiles, unknown = _smiles(terminal, asset)
    rows = [_row(terminal, question, smiles, lines, around) for question in days[by]]
    if smiles and not all("options_used" in row for row in rows):
        unknown.append({"what": "options_chance on some of these", "why": "No options expire close enough to when they end"})
    return terminal.answer({"asset": asset, "by": by, "questions": rows}, _warnings(days[by], rows),
                           missing + unknown + _unsaid(days[by]))


def _everything(terminal: "Terminal", asset: str) -> tuple[list[Question], list[dict]]:
    def one(source: str) -> list[Question] | Exception | None:
        try:
            return feed.questions(terminal, source, asset)
        except Exception as error:
            return error

    names = [source.name for source in terminal.sources.values() if not source.problem()]
    found, missing = [], []
    with ThreadPoolExecutor(8) as pool:
        for name, answer in zip(names, pool.map(one, names), strict=True):
            if isinstance(answer, Exception):
                terminal.note(name, answer)
                missing.append({"what": f"odds from {name}", "why": say(answer)})
            elif answer is not None:
                terminal.note(name)
                found += answer
    return found, missing


def _day(question: Question) -> str:
    """The day it ends in New York. Midnight belongs to the day before it."""
    return datetime.fromtimestamp(question.ends - 1, NEW_YORK).date().isoformat()


def _overview(day: str, questions: list[Question]) -> dict:
    counts = {str(kind): sum(len(q.lines) for q in questions if q.pays_on == kind) for kind in PaysOn}
    return {"by": day, **{kind: count for kind, count in counts.items() if count},
            "sources": sorted({question.source for question in questions})}


def _row(terminal: "Terminal", question: Question, smiles: list[Smile], count: int, around: float | None) -> dict:
    left = question.ends - terminal.now()
    smile = min(smiles, key=lambda smile: abs(smile.expiry - question.ends), default=None)
    if smile and abs(smile.expiry - question.ends) > left * FURTHEST_EXPIRY:
        smile = None
    kept = sorted(question.lines, key=lambda line: _closeness(line, around))[:count]
    shown = sorted(kept, key=lambda line: _level(line) or 0)
    left_out = len(question.lines) - len(kept)
    return {"source": question.source, "question": question.title, "pays_on": question.pays_on, "ends": iso(question.ends),
            "decided_by": question.decided_by, **({"rules": question.rules} if question.rules else {}),
            **({"age_seconds": round(max(terminal.now() - question.time, 0), 1)} if question.time else {}),
            **({"options_used": f"{smile.market} expiring {iso(smile.expiry)}"} if smile else {}),
            "lines": [_line(line, question, smile, left) for line in shown],
            **({"lines_left_out": left_out} if left_out else {})}


def _line(line: Line, question: Question, smile: Smile | None, left: float) -> dict:
    row = {"market": line.market, "outcome": line.outcome or None, "above": line.above, "below": line.below}
    said = _options_chance(line, question.pays_on, smile, left) if smile else None
    extras = {"bid_size": line.bid_size, "ask_size": line.ask_size, "volume_24h_usd": line.volume_24h_usd,
              "counting_since": iso(line.counting_since)}
    return {**{name: value for name, value in row.items() if value is not None}, "chance": _chance(line),
            "bid": line.bid, "ask": line.ask, **({"options_chance": said} if smile else {}),
            **{name: value for name, value in extras.items() if value is not None}}


def _chance(line: Line) -> float | None:
    """The middle of the two prices, unless they're so far apart that the middle means nothing."""
    bid = line.bid or 0.0
    return None if line.ask is None or line.ask - bid > WIDEST_GAP else tidy((bid + line.ask) / 2)


def _level(line: Line) -> float | None:
    known = [level for level in (line.above, line.below) if level is not None]
    return sum(known) / len(known) if known else None


def _closeness(line: Line, around: float | None) -> float:
    level, chance = _level(line), _chance(line)
    if around is not None and level is not None:
        return abs(level - around)
    return 1.0 if chance is None else abs(chance - 0.5)


def _smiles(terminal: "Terminal", asset: str) -> tuple[list[Smile], list[dict]]:
    markets = [market for market in terminal.catalog.assets().get(asset, []) if market.kind == Kind.OPTIONS]
    smiles, missing = [], []

    def one(place: int) -> Chain | Exception:
        try:
            return feed.chain(terminal, markets[place])
        except Exception as error:
            return error

    with ThreadPoolExecutor(8) as pool:
        for market, chain in zip(markets, pool.map(one, range(len(markets))), strict=True):
            if isinstance(chain, Exception):
                terminal.note(market.source, chain)
                missing.append({"what": f"options on {market.id}", "why": say(chain)})
                continue
            terminal.note(market.source)
            expiries: dict[float, list[Option]] = {}
            for option in chain.options:
                unlikely_side = Side.CALL if option.strike >= option.forward else Side.PUT
                if option.iv and option.forward > 0 and option.expiry > terminal.now() and option.side == unlikely_side:
                    expiries.setdefault(option.expiry, []).append(option)
            smiles += [Smile(market.id, expiry, options[0].forward, sorted((o.strike, o.iv or 0) for o in options))
                       for expiry, options in expiries.items()]
    return smiles, missing


def _options_chance(line: Line, pays_on: PaysOn, smile: Smile, left: float) -> float | None:
    """Once a price reaches a level it's about even whether it ends beyond it, so touching is about twice as likely."""
    over = _ends_above(smile, line.above, left) if line.above is not None else 1.0
    past = _ends_above(smile, line.below, left) if line.below is not None else 0.0
    if over is None or past is None:
        return None
    if pays_on == PaysOn.SETTLE:
        return round(max(over - past, 0.0), 3)
    beyond = over - past
    return round(2 * beyond, 3) if beyond <= 0.5 else None


def _ends_above(smile: Smile, level: float, left: float) -> float | None:
    """What a call just below the level costs, less one just above it, for each dollar between them."""
    low, high = level * (1 - STRIKE_STEP), level * (1 + STRIKE_STEP)
    ivs = [_iv(smile, strike) for strike in (low, high)]
    if ivs[0] is None or ivs[1] is None:
        return None
    cost = price(Side.CALL, smile.forward, low, left, ivs[0]) - price(Side.CALL, smile.forward, high, left, ivs[1])
    return min(max(cost / (high - low), 0.0), 1.0)


def _iv(smile: Smile, strike: float) -> float | None:
    """A straight line between the two nearest strikes. Nothing beyond the last one."""
    for (low, first), (high, second) in zip(smile.ivs, smile.ivs[1:], strict=False):
        if low <= strike <= high:
            return first + (second - first) * (strike - low) / (high - low)
    return None


def _warnings(questions: list[Question], rows: list[dict]) -> list[str]:
    warnings = []
    for question, row in zip(questions, rows, strict=True):
        empty = sum(line["chance"] is None for line in row["lines"])
        if empty:
            warnings.append(f"{empty} of the {len(row['lines'])} lines shown for {question.title!r} on {question.source} "
                            "have no chance given. Their buy and sell prices are too far apart to mean anything.")
    if len({question.decided_by for question in questions}) > 1:
        warnings.append("These aren't all decided by the same price, so one can pay when another at the same level doesn't.")
    if any(line.get("options_chance") is not None for row in rows for line in row["lines"]):
        warnings.append("options_chance is our estimate from option prices. For a touch it's twice the chance of ending "
                        "beyond the level, which is a rule of thumb. A small gap from chance isn't free money.")
    return warnings


def _unsaid(questions: list[Question]) -> list[dict]:
    silent = sorted({question.source for question in questions if question.pays_on == PaysOn.TOUCH
                     and any(line.counting_since is None for line in question.lines)})
    return [{"what": f"when some touches on {source} start to count", "why": "Its list gives no date, so read its rules"}
            for source in silent] + [{"what": f"how old the prices on {source} are", "why": "It doesn't say"}
                                     for source in sorted({q.source for q in questions if q.time is None})]
