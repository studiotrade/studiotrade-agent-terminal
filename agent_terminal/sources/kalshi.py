"""Kalshi: what people pay for a yes on where a price will go, or on what a central bank will do.

The same address takes orders under another path. Only its list of events is read.
"""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from ..errors import TerminalError
from ..model import Line, Market, PaysOn, Question, from_iso, label, number, passage
from . import base

API = "https://api.elections.kalshi.com/trade-api/v2/events?status=open&with_nested_markets=true&limit=200&series_ticker="
WAIT_WHEN_BUSY_SECONDS = 1


class Series(NamedTuple):
    touch: tuple[str, ...] = ()
    settle: tuple[str, ...] = ()
    decision: tuple[str, ...] = ()


COINS = ("BNB", "BTC", "DOGE", "ETH", "HYPE", "NEAR", "SOL", "TON", "XRP", "ZEC")
SERIES = {f"crypto:{coin}": Series((f"KX{coin}MAXMON", f"KX{coin}MINMON", f"KX{coin}MAXY", f"KX{coin}MINY"),
                                   (f"KX{coin}D", f"KX{coin}Y")) for coin in COINS}
SERIES |= {f"commodity:{metal}": Series((f"KX{metal}HIGHM", f"KX{metal}LOWM"),
                                        (f"KX{metal}D", f"KX{metal}W", f"KX{metal}MON"))
           for metal in ("BRENT", "COPPER", "GOLD", "NATGAS", "PALLADIUM", "PLATINUM", "SILVER")}
SERIES |= {f"yield:US{years}Y": Series((f"KX{years}YRDIRHM", f"KX{years}YRDIRLM"), (f"KXUST{years}AD", f"KXNOTE{years}Y"))
           for years in (2, 5, 7, 10, 30)}
SERIES |= {
    "commodity:WTI": Series(("KXWTIHIGHM", "KXWTILOWM", "KXWTIMAX", "KXWTIMIN"), ("KXWTI", "KXWTIW")),
    "index:SP500": Series(("KXINXMAXMON", "KXINXMINMON", "KXINXMAXY", "KXINXMINY"), ("KXINXU", "KXINXY")),
    "index:DXY": Series(("KXDXYHIT",)),
    "fx:EURUSD": Series((), ("KXEURUSD", "KXEURUSDAW")),
    "fx:USDJPY": Series((), ("KXUSDJPY",)),
    "rate:FED": Series(decision=("KXFEDDECISION",)),
    "rate:BOJ": Series(decision=("KXCBDECISIONJAPAN",)),
    "rate:ECB": Series(decision=("KXCBDECISIONEU",)),
    "rate:BOE": Series(decision=("KXCBDECISIONENGLAND",)),
}


class Source(base.Source):
    name = "kalshi"
    about = "Odds on prices and central bank decisions. No account needed. It's a US exchange."

    def questions(self, asset: str, markets: list[Market]) -> list[Question]:
        wanted = [(ticker, PaysOn(kind)) for kind, tickers in SERIES.get(asset, Series())._asdict().items()
                  for ticker in tickers]
        with ThreadPoolExecutor(4) as pool:
            found = pool.map(lambda series: self._series(*series), wanted)
        return [question for questions in found for question in questions]

    def _series(self, ticker: str, pays_on: PaysOn) -> list[Question]:
        try:
            answer = self.fetch(API + ticker)
        except TerminalError as error:
            if error.code != "too_many_requests":
                raise
            time.sleep(WAIT_WHEN_BUSY_SECONDS)
            answer = self.fetch(API + ticker)
        found = [(event, [market for market in event.get("markets") or [] if market["status"] == "active"])
                 for event in answer["events"]]
        return [_question(event, markets, pays_on) for event, markets in found if markets]


def _question(event: dict, markets: list[dict], pays_on: PaysOn) -> Question:
    first = markets[0]
    return Question(source="kalshi", title=passage(event["title"]), pays_on=pays_on,
                    ends=max(from_iso(market["close_time"]) for market in markets),
                    decided_by=label(" and ".join(source["name"] for source in event.get("settlement_sources") or [])),
                    rules=passage(f"{first['rules_primary']} {first.get('rules_secondary') or ''}"),
                    lines=[_line(market, pays_on) for market in markets])


def _line(market: dict, pays_on: PaysOn) -> Line:
    """It shows 0 when nobody is buying and 1 when nobody is selling, and neither is a price."""
    bid, ask = number(market.get("yes_bid_dollars")) or None, number(market.get("yes_ask_dollars")) or None
    counts_from_opening = re.search(r"issuance|starting|after \d", market["rules_primary"])
    return Line(market=f"kalshi:{market['ticker']}", above=number(market.get("floor_strike")),
                below=number(market.get("cap_strike")),
                outcome=label(market["yes_sub_title"]) if pays_on == PaysOn.DECISION else "",
                bid=bid, ask=None if ask == 1 else ask, bid_size=number(market.get("yes_bid_size_fp")) if bid else None,
                ask_size=number(market.get("yes_ask_size_fp")) if ask != 1 else None,
                counting_since=from_iso(market["open_time"]) if pays_on == PaysOn.TOUCH and counts_from_opening else None)
