"""Alpaca: the real US shares behind crypto-venue stock markets.

Needs a free key of your own. Use a paper-trading key: this refuses any other kind,
because a live key could place real orders.
"""

import os
import time
from typing import Any
from urllib.parse import quote as escape
from urllib.parse import urlencode

from ..errors import TerminalError
from ..model import Candle, Kind, Link, Market, Quote, TimeFrom, Unit, from_iso, iso, number
from . import base

API = "https://data.alpaca.markets/v2/stocks/"
INTERVALS = {"1m": ("1Min", 60), "5m": ("5Min", 300), "15m": ("15Min", 900), "1h": ("1Hour", 3600),
             "4h": ("4Hour", 14400), "1d": ("1Day", 86400)}


class Source(base.Source):
    name = "alpaca"
    about = "Real US shares. Needs a free paper-trading key. Free live prices come from one exchange, IEX."

    def _keys(self) -> tuple[str, str]:
        return (os.environ.get("ALPACA_KEY") or self.config.get("key") or "",
                os.environ.get("ALPACA_SECRET") or self.config.get("secret") or "")

    def problem(self) -> str | None:
        key, secret = self._keys()
        if not key or not secret:
            return "Needs a free Alpaca paper-trading key. See 'Real share prices' in the README."
        if not key.startswith("PK"):
            return "This isn't a paper-trading key (those start with PK). Keys that can trade real money are refused."
        return None

    def _get(self, path: str, **query: Any) -> Any:
        problem = self.problem()
        if problem:
            raise TerminalError("needs_key", problem)
        key, secret = self._keys()
        return self.fetch(API + path + "?" + urlencode({"feed": "iex", **query}),
                          headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})

    def market_for(self, asset: str, region: str, name: str) -> Market | None:
        kind, ticker = asset.split(":", 1)
        if kind != "stock" or region != "US":
            return None
        return Market(id=f"alpaca:{ticker}", source=self.name, symbol=ticker, asset=asset, kind=Kind.STOCK, unit=Unit.USD,
                      link=Link.CONFIRMED, name=name, region=region)

    def quote(self, market: Market) -> Quote:
        answer = self._get(f"{escape(market.symbol)}/snapshot")
        trade = answer.get("latestTrade") or {}
        return Quote(market=market.id, time=from_iso(trade["t"]) if trade.get("t") else None,
                     time_from=TimeFrom.LAST_TRADE, last=number(trade.get("p")),
                     note="Last trade on IEX, one small US exchange")

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        """Markets are shut most of the week, so this looks back much further than it seems to need."""
        name, seconds = INTERVALS[interval]
        start = iso(time.time() - max(seconds * limit * 6, 7 * 86400))
        answer = self._get(f"{escape(market.symbol)}/bars", timeframe=name, limit=limit, sort="desc", start=start,
                           adjustment="split")
        return [Candle(time=from_iso(r["t"]), open=r["o"], high=r["h"], low=r["l"], close=r["c"], volume=r["v"])
                for r in reversed(answer.get("bars") or [])]
