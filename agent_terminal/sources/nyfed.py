"""New York Fed: what the Fed has set, what overnight dollars cost, and the cash parked with it. No account needed."""

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import NamedTuple
from urllib.parse import urlencode

from ..errors import TerminalError
from ..hours import NEW_YORK, fed_holidays, next_working_day, sofr_holidays
from ..model import Candle, Kind, Link, Market, Quote, TimeFrom, Unit, from_iso
from . import base

API = "https://markets.newyorkfed.org/api/"
FED_FUNDS = "rates/unsecured/effr/search.json"
SECURED = "rates/secured/sofr/search.json"
REVERSE_REPO = "rp/reverserepo/propositions/search.json"
PRACTICE = "small value exercise"
LONGEST_BREAK_DAYS = 10


class Figure(NamedTuple):
    """`known_at` is when a day's figure is out, in New York. If it has `holidays`, that's on the next working day."""

    asset: str
    name: str
    path: str
    field: str
    known_at: time
    holidays: Callable[[int], set[date]] | None = None
    unit: Unit = Unit.PERCENT
    note: str = ""


FIGURES = {
    "TARGET": Figure("rate:FED", "Fed target rate", FED_FUNDS, "targetRateTo", time(0),
                     note="The Fed sets a range, and this is the top of it. The bottom is {targetRateFrom:g}. "
                          "A change shows up here about two business days after it's announced."),
    "EFFR": Figure("rate:EFFR", "Fed funds rate (overnight loans with no collateral)", FED_FUNDS, "percentRate",
                   time(9), fed_holidays),
    "SOFR": Figure("rate:SOFR", "SOFR (overnight loans against Treasuries)", SECURED, "percentRate",
                   time(8), sofr_holidays),
    "RRP": Figure("cash:RRP", "Reverse repo (cash parked at the Fed overnight)", REVERSE_REPO, "totalAmtAccepted",
                  time(13, 15), unit=Unit.USD, note="This is an amount of money in dollars. It isn't a price or a rate."),
}


class Source(base.Source):
    name = "nyfed"
    about = "The Fed's target rate, overnight dollar rates and reverse repo, once each business day. No account needed."
    knows_its_own_list = True

    def markets(self) -> list[Market]:
        return [Market(id=f"nyfed:{symbol}", source=self.name, symbol=symbol, asset=figure.asset, kind=Kind.OFFICIAL,
                       unit=figure.unit, link=Link.CONFIRMED, name=figure.name) for symbol, figure in FIGURES.items()]

    def _today(self) -> datetime:
        return datetime.now(NEW_YORK)

    def _days(self, figure: Figure, limit: int) -> list[dict]:
        """Newest first. Some days have a practice run beside the real reverse repo, so those are left out."""
        first = self._today() - timedelta(days=limit * 1.5 + LONGEST_BREAK_DAYS)
        answer = self.fetch(API + figure.path + "?" + urlencode({"startDate": first.date().isoformat()}))
        rows = answer["repo"]["operations"] if figure.path == REVERSE_REPO else answer["refRates"]
        kept = [{**row, "day": row.get("effectiveDate") or row["operationDate"]} for row in rows
                if row.get(figure.field) is not None and PRACTICE not in (row.get("note") or "").lower()]
        if not kept:
            raise TerminalError("no_price", "The New York Fed has nothing recent for this")
        return sorted(kept, key=lambda row: row["day"], reverse=True)[:limit]

    def quote(self, market: Market) -> Quote:
        figure = FIGURES[market.symbol]
        row = self._days(figure, 1)[0]
        day = date.fromisoformat(row["day"])
        out = next_working_day(day, figure.holidays) if figure.holidays else day
        known = min(datetime.combine(out, figure.known_at, NEW_YORK), self._today())
        return Quote(market=market.id, time=known.timestamp(), time_from=TimeFrom.PUBLISHED, last=float(row[figure.field]),
                     note=figure.note.format(**row))

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        if interval != "1d":
            raise self.unsupported(f"{interval} history", intervals=["1d"])
        figure = FIGURES[market.symbol]
        return [Candle(time=from_iso(row["day"]), close=float(row[figure.field]))
                for row in reversed(self._days(figure, limit))]
