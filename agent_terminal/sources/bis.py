"""Bank for International Settlements: what each central bank has set its main rate at. No account needed.

The banks report to it, so the figures come about a week late, and a few come months late.
"""

import csv
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from ..errors import TerminalError
from ..model import Candle, Kind, Link, Market, Quote, TimeFrom, Unit, from_iso, label, number, passage
from ..names import asset_name
from ..net import fetch_text
from . import base

API = "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/D"
STILL_SETTING_DAYS = 180
ENOUGH_TO_PASS_A_HOLIDAY = 30
FED = "US"
BANKS = {"AU": "RBA", "BR": "BCB", "CA": "BOC", "CH": "SNB", "CN": "PBOC", "GB": "BOE", "IN": "RBI", "JP": "BOJ",
         "KR": "BOK", "MX": "BANXICO", "NZ": "RBNZ", "SE": "RIKSBANK", "TR": "CBRT", "XM": "ECB", "ZA": "SARB"}


class Source(base.Source):
    name = "bis"
    about = "The main rate of nearly 40 central banks, roughly a week late. No account needed."

    def __init__(self, config: dict, fetch: Callable[..., Any] = fetch_text) -> None:
        super().__init__(config, fetch)

    def _today(self) -> datetime:
        return datetime.now(UTC)

    def _rows(self, path: str) -> list[dict[str, str]]:
        """A bank that hasn't reported a day has NaN there, and those are left out."""
        rows = list(csv.DictReader(self.fetch(f"{API}{path}&format=csv").splitlines()))
        if rows and "OBS_VALUE" not in rows[0]:
            raise TerminalError("source_error", "The BIS sent something that isn't its table of rates")
        return [row for row in rows if number(row["OBS_VALUE"]) is not None]

    def markets(self) -> list[Market]:
        """Countries that joined the euro or gave up having a rate stopped reporting. The Fed's comes sooner from nyfed."""
        since = (self._today() - timedelta(days=STILL_SETTING_DAYS)).date().isoformat()
        rows = self._rows(f"?startPeriod={since}&lastNObservations={ENOUGH_TO_PASS_A_HOLIDAY}")
        return [self._market(area, row) for area, row in {row["REF_AREA"]: row for row in rows}.items() if area != FED]

    def _market(self, area: str, row: dict[str, str]) -> Market:
        """Named after the bank or the country. Codes such as CL and SE already mean oil and a share."""
        place = label(row["TITLE"].split(" - ")[1])
        ticker = BANKS.get(area) or place.upper().replace(" ", "-")
        return Market(id=f"bis:{area}", source=self.name, symbol=ticker, asset=asset_name("rate", ticker),
                      kind=Kind.OFFICIAL, unit=Unit.PERCENT, link=Link.CONFIRMED,
                      name=" ".join(f"{label(row['SOURCE_REF'])} rate".split()), words=place)

    def quote(self, market: Market) -> Quote:
        rows = self._rows(f"{_area(market)}?lastNObservations={ENOUGH_TO_PASS_A_HOLIDAY}")
        if not rows:
            raise TerminalError("no_price", "The BIS has nothing recent for this bank")
        newest = max(rows, key=lambda row: row["TIME_PERIOD"])
        measures = re.split(r"[;:] from ", newest["COMPILATION"], flags=re.I)[0]
        return Quote(market=market.id, time=from_iso(newest["TIME_PERIOD"]), time_from=TimeFrom.PUBLISHED,
                     last=float(newest["OBS_VALUE"]), note=f"What it measures, from the BIS: {passage(measures)}")

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        if interval != "1d":
            raise self.unsupported(f"{interval} history", intervals=["1d"])
        rows = self._rows(f"{_area(market)}?lastNObservations={limit * 2}&detail=dataonly")
        days = sorted((from_iso(row["TIME_PERIOD"]), float(row["OBS_VALUE"])) for row in rows)
        return [Candle(time=time, close=value) for time, value in days[-limit:]]


def _area(market: Market) -> str:
    return "." + market.id.split(":")[1]
