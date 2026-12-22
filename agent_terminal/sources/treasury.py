"""US Treasury: the official yields, published once each business day. No account needed."""

import csv
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from ..errors import TerminalError
from ..hours import NEW_YORK
from ..model import Candle, Kind, Link, Market, Quote, TimeFrom, Unit, number
from ..names import asset_name
from ..net import fetch_text
from . import base

API = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
FIRST_YEAR = 1990
LENGTH = re.compile(r"([\d.]+) (Mo|Yr)\w*")


class Source(base.Source):
    name = "treasury"
    about = "Official US Treasury yields, once each business day. No account needed."

    def __init__(self, config: dict, fetch: Callable[..., Any] = fetch_text) -> None:
        super().__init__(config, fetch)

    def _this_year(self) -> int:
        return datetime.now(NEW_YORK).year

    def _year(self, year: int) -> list[dict[str, str]]:
        """One row for each day, newest first. A new year has no page until its first business day."""
        try:
            text = self.fetch(f"{API}{year}/all?type=daily_treasury_yield_curve&field_tdr_date_value={year}&_format=csv")
        except TerminalError as error:
            if error.code == "not_found" and year == self._this_year():
                return []
            raise
        rows = list(csv.DictReader(text.splitlines()))
        if not rows or "Date" not in rows[0]:
            raise TerminalError("source_error", "The Treasury sent something that isn't its table of yields")
        return rows

    def _days(self, enough: Callable[[list], bool]) -> list[dict[str, str]]:
        """Go back a year at a time until there's enough."""
        year = self._this_year()
        rows: list[dict[str, str]] = []
        while year >= FIRST_YEAR and not enough(rows):
            rows += self._year(year)
            year -= 1
        return rows

    def markets(self) -> list[Market]:
        latest = self._days(bool)[0]
        return [self._market(column, *found.groups()) for column in latest if (found := LENGTH.fullmatch(column))]

    def _market(self, column: str, length: str, unit: str) -> Market:
        months = unit == "Mo"
        short = "6W" if months and length == "1.5" else f"{length}{'M' if months else 'Y'}"
        return Market(id=f"treasury:{short}", source=self.name, symbol=column, asset=asset_name("yield", f"US{short}"),
                      kind=Kind.OFFICIAL, unit=Unit.PERCENT, link=Link.CONFIRMED,
                      name=f"US {length}-{'month' if months else 'year'} Treasury yield")

    def _yields(self, market: Market, limit: int) -> list[tuple[datetime, float]]:
        """Newest first. A day with no yield for this length is left out."""
        def known(rows: list[dict[str, str]]) -> list[tuple[datetime, float]]:
            return [(datetime.strptime(row["Date"], "%m/%d/%Y"), value) for row in rows
                    if (value := number(row.get(market.symbol))) is not None]
        return known(self._days(lambda rows: len(known(rows)) >= limit))[:limit]

    def quote(self, market: Market) -> Quote:
        """The Treasury works these out from prices at about 3:30 pm in New York."""
        day, value = self._yields(market, 1)[0]
        return Quote(market=market.id, time=day.replace(hour=15, minute=30, tzinfo=NEW_YORK).timestamp(),
                     time_from=TimeFrom.PUBLISHED, last=value)

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        if interval != "1d":
            raise self.unsupported(f"{interval} history", intervals=["1d"])
        return [Candle(time=day.replace(tzinfo=UTC).timestamp(), close=value)
                for day, value in reversed(self._yields(market, limit))]
