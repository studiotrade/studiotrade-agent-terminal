"""Alpaca: the real US shares behind crypto-venue stock markets.

Needs a free key of your own. Use a paper-trading key: this refuses any other kind,
because a live key could place real orders.
"""

import os
from typing import Any
from urllib.parse import quote as escape
from urllib.parse import urlencode

from ..errors import NOT_THERE, TerminalError
from ..hours import closing_time
from ..model import Candle, Kind, Link, Market, Quote, TimeFrom, Unit, from_iso, iso, number
from . import base

API = "https://data.alpaca.markets/v2/stocks/"
FEEDS = {"iex": "Last trade on IEX, one small US exchange",
         "delayed_sip": "Last trade on any US exchange, sent 15 minutes late"}
WHOLE_MARKET_DELAY_SECONDS = 16 * 60
INTERVALS = {"1m": ("1Min", 60), "5m": ("5Min", 300), "15m": ("15Min", 900), "1h": ("1Hour", 3600),
             "4h": ("4Hour", 14400), "1d": ("1Day", 86400)}


class Source(base.Source):
    name = "alpaca"
    about = ("Real US shares. Needs a free paper-trading key. Live trades come from one exchange, IEX, "
             "and the whole market is 15 minutes late.")

    def _keys(self) -> tuple[str, str]:
        return (os.environ.get("ALPACA_KEY") or self.config.get("key") or "",
                os.environ.get("ALPACA_SECRET") or self.config.get("secret") or "")

    about_history = ("These prices are adjusted for splits but not for dividends, so over months they show less than a "
                     "holder really made.")

    def problem(self) -> str | None:
        key, secret = self._keys()
        if not key or not secret:
            return "Needs a free Alpaca paper-trading key. See 'Real share prices' in AGENTS.md."
        if not key.startswith("PK"):
            return "This isn't a paper-trading key (those start with PK). Keys that can trade real money are refused."
        return None

    def _get(self, path: str, **query: Any) -> Any:
        problem = self.problem()
        if problem:
            raise TerminalError("needs_key", problem)
        key, secret = self._keys()
        return self.fetch(API + path + "?" + urlencode(query),
                          headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})

    def market_for(self, asset: str, region: str, name: str) -> Market | None:
        kind, ticker = asset.split(":", 1)
        if kind != "stock" or region != "US":
            return None
        return Market(id=f"alpaca:{ticker}", source=self.name, symbol=ticker, asset=asset, kind=Kind.STOCK, unit=Unit.USD,
                      link=Link.UNCHECKED, name=name, region=region)

    def quote(self, market: Market) -> Quote:
        """A free key gets IEX straight away and the whole market 15 minutes late. Use whichever traded last.

        If one feed doesn't know a share and the other didn't answer, we don't know either.
        """
        trades, problems = [], []
        for feed, note in FEEDS.items():
            try:
                trade = self._get(f"{escape(market.symbol)}/snapshot", feed=feed).get("latestTrade") or {}
            except TerminalError as error:
                problems.append(error)
                continue
            if trade.get("t") and number(trade.get("p")):
                trades.append((from_iso(trade["t"]), float(trade["p"]), note))
        if not trades:
            problems.sort(key=lambda problem: problem.code in NOT_THERE)
            raise problems[0] if problems else TerminalError("no_price", f"Alpaca has no trades for {market.symbol}")
        when, price, note = max(trades)
        return Quote(market=market.id, time=when, time_from=TimeFrom.LAST_TRADE, last=price, note=note)

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        """The whole market, up to 16 minutes ago. Markets are shut most of the week, so this looks back a long way."""
        name, seconds = INTERVALS[interval]
        end = self.now() - WHOLE_MARKET_DELAY_SECONDS
        answer = self._get(f"{escape(market.symbol)}/bars", timeframe=name, limit=limit, sort="desc", feed="sip",
                           start=iso(end - max(seconds * limit * 6, 7 * 86400)), end=iso(end), adjustment="split")
        return [Candle(time=(start := from_iso(r["t"])), open=r["o"], high=r["h"], low=r["l"], close=r["c"], volume=r["v"],
                       complete=(closing_time(start) if interval == "1d" else start + seconds) <= end)
                for r in reversed(answer.get("bars") or [])]
