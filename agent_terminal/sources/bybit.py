"""Bybit: perpetuals and futures on crypto, shares, commodities and currencies, plus spot.

Public data only. Bybit blocks US and mainland China addresses.
"""

from typing import Any
from urllib.parse import urlencode

from ..errors import TerminalError
from ..model import Book, Candle, Kind, Link, Market, Quote, Rate, Unit, label, number
from ..names import asset_name, split_bundle
from . import base

API = "https://api.bybit.com/v5/market/"
INTERVALS = {"1m": "1", "5m": "5", "15m": "15", "1h": "60", "4h": "240", "1d": "D"}
KINDS = {"stock": "stock", "ETF": "stock", "commodity": "commodity", "forex": "fx"}
DOLLARS = set(Unit)


class Source(base.Source):
    name = "bybit"
    about = "Perpetuals, futures and spot. No account needed. Blocked in the US and mainland China."

    def _get(self, path: str, **query: Any) -> dict:
        answer = self.fetch(API + path + "?" + urlencode(query))
        if answer.get("retCode") != 0:
            raise TerminalError("source_error", f"Bybit said: {answer.get('retMsg')}")
        return answer

    def _instruments(self, category: str) -> list[dict]:
        cursor = ""
        rows: list[dict] = []
        while True:
            result = self._get("instruments-info", category=category, limit=1000, cursor=cursor)["result"]
            rows += result["list"]
            cursor = result.get("nextPageCursor")
            if not cursor:
                return [row for row in rows if row["status"] == "Trading" and row["quoteCoin"] in DOLLARS]

    def markets(self) -> list[Market]:
        return [self._derivative(row) for row in self._instruments("linear")] + [
            self._spot(row) for row in self._instruments("spot")]

    def _derivative(self, row: dict) -> Market:
        kind = Kind.FUTURE if row["contractType"] == "LinearFutures" else Kind.PERP
        asset_kind = KINDS.get(row.get("symbolType") or "", "crypto")
        ticker, units = (row["baseCoin"], 1.0) if asset_kind != "crypto" else split_bundle(row["baseCoin"])
        link = Link.TICKER_ONLY if asset_kind == "crypto" else Link.CONFIRMED
        if asset_kind == "stock":
            ticker = row.get("underlyingTicker") or ticker
            link = Link.CONFIRMED if row.get("underlyingTicker") else Link.TICKER_ONLY
        return Market(id=f"bybit:{row['symbol']}", source=self.name, symbol=row["symbol"],
                      asset=asset_name(asset_kind, ticker), kind=kind, unit=Unit(row["quoteCoin"]),
                      name=label(row.get("fullName")), region=row.get("marketRegion") or "", units=units, link=link)

    def _spot(self, row: dict) -> Market:
        """Spot and derivatives share symbols on Bybit, so spot ones get a prefix.

        A tokenized share is worth slightly more than one share, because its dividends are reinvested.
        """
        coin, market_id = row["baseCoin"], f"bybit:spot/{row['symbol']}"
        if row.get("symbolType") == "xstocks" and coin.endswith("X"):
            return Market(id=market_id, source=self.name, symbol=row["symbol"], asset=f"stock:{coin[:-1]}",
                          kind=Kind.TOKEN, unit=Unit(row["quoteCoin"]), region="US",
                          units=number(row.get("xstockMultiplier")) or 1.0, link=Link.TICKER_ONLY)
        return Market(id=market_id, source=self.name, symbol=row["symbol"], asset=f"crypto:{coin}", kind=Kind.SPOT,
                      unit=Unit(row["quoteCoin"]), link=Link.TICKER_ONLY)

    @staticmethod
    def _where(market: Market) -> dict:
        return {"category": "spot" if market.id.startswith("bybit:spot/") else "linear", "symbol": market.symbol}

    def quote(self, market: Market) -> Quote:
        answer = self._get("tickers", **self._where(market))
        row = answer["result"]["list"][0]
        perp = market.kind == Kind.PERP
        return Quote(market=market.id, time=answer["time"] / 1000, bid=number(row["bid1Price"]),
                     ask=number(row["ask1Price"]), last=number(row["lastPrice"]), mark=number(row.get("markPrice")),
                     funding_rate=number(row.get("fundingRate")) if perp else None,
                     funding_hours=number(row.get("fundingIntervalHour")) if perp else None,
                     volume_24h_usd=number(row.get("turnover24h")))

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        rows = self._get("kline", interval=INTERVALS[interval], limit=limit, **self._where(market))["result"]["list"]
        return [Candle(time=int(r[0]) / 1000, open=float(r[1]), high=float(r[2]), low=float(r[3]), close=float(r[4]),
                       volume=float(r[5])) for r in reversed(rows)]

    def funding(self, market: Market, limit: int) -> list[Rate]:
        if market.kind != Kind.PERP:
            raise self.unsupported("funding")
        rows = self._get("funding/history", limit=min(limit, 200), **self._where(market))["result"]["list"]
        return [Rate(time=int(r["fundingRateTimestamp"]) / 1000, rate=float(r["fundingRate"])) for r in reversed(rows)]

    def book(self, market: Market) -> Book:
        result = self._get("orderbook", limit=200, **self._where(market))["result"]
        return Book(time=result["ts"] / 1000, bids=[(float(p), float(s)) for p, s in result["b"]],
                    asks=[(float(p), float(s)) for p, s in result["a"]])
