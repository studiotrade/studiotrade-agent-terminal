"""Bybit: perpetuals and futures on crypto, shares, commodities and currencies, plus spot.

Public data only. Bybit blocks US and mainland China addresses.
"""

from urllib.parse import urlencode

from ..errors import TerminalError
from ..model import CONFIRMED, TICKER, Market, Quote, label, number
from ..names import asset_name, split_bundle
from . import base

API = "https://api.bybit.com/v5/market/"
INTERVALS = {"1m": "1", "5m": "5", "15m": "15", "1h": "60", "4h": "240", "1d": "D"}
KINDS = {"stock": "stock", "ETF": "stock", "commodity": "commodity", "forex": "fx"}


class Source(base.Source):
    name = "bybit"
    about = "Perpetuals, futures and spot. No account needed. Blocked in the US and mainland China."

    def _get(self, path: str, **query) -> dict:
        answer = self.fetch(API + path + "?" + urlencode(query))
        if answer.get("retCode") != 0:
            raise TerminalError("source_error", f"Bybit said: {answer.get('retMsg')}")
        return answer

    def _instruments(self, category: str) -> list[dict]:
        rows, cursor = [], ""
        while True:
            result = self._get("instruments-info", category=category, limit=1000, cursor=cursor)["result"]
            rows += result["list"]
            cursor = result.get("nextPageCursor")
            if not cursor:
                return [row for row in rows if row["status"] == "Trading"]

    def markets(self) -> list[Market]:
        return [self._derivative(row) for row in self._instruments("linear")] + [
            self._spot(row) for row in self._instruments("spot") if row["quoteCoin"] in ("USDT", "USDC", "USD")]

    def _derivative(self, row: dict) -> Market:
        kind = "future" if row["contractType"] == "LinearFutures" else "perp"
        asset_kind = KINDS.get(row.get("symbolType"), "crypto")
        ticker, units = (row["baseCoin"], 1.0) if asset_kind != "crypto" else split_bundle(row["baseCoin"])
        link = TICKER if asset_kind == "crypto" else CONFIRMED
        if asset_kind == "stock":
            ticker = row.get("underlyingTicker") or ticker
            link = CONFIRMED if row.get("underlyingTicker") else TICKER
        return Market(f"bybit:{row['symbol']}", self.name, row["symbol"], asset_name(asset_kind, ticker), kind,
                      row["quoteCoin"], label(row.get("fullName")), row.get("marketRegion") or "", units, link)

    def _spot(self, row: dict) -> Market:
        # Spot and derivatives share symbols on Bybit, so spot ones get a prefix.
        coin, market_id = row["baseCoin"], f"bybit:spot/{row['symbol']}"
        if row.get("symbolType") == "xstocks" and coin.endswith("X"):
            # A tokenized US share. Reinvested dividends make one token slightly more than one share.
            return Market(market_id, self.name, row["symbol"], f"stock:{coin[:-1]}", "token", row["quoteCoin"],
                          region="US", units=number(row.get("xstockMultiplier")) or 1.0, link=TICKER)
        return Market(market_id, self.name, row["symbol"], f"crypto:{coin}", "spot", row["quoteCoin"], link=TICKER)

    @staticmethod
    def _where(market: Market) -> dict:
        return {"category": "spot" if market.id.startswith("bybit:spot/") else "linear", "symbol": market.symbol}

    def quote(self, market: Market) -> Quote:
        answer = self._get("tickers", **self._where(market))
        row = answer["result"]["list"][0]
        perp = market.kind == "perp"
        return Quote(market.id, answer["time"] / 1000, "exchange", number(row["bid1Price"]), number(row["ask1Price"]),
                     number(row["lastPrice"]), number(row.get("markPrice")),
                     number(row.get("fundingRate")) if perp else None,
                     number(row.get("fundingIntervalHour")) if perp else None, number(row.get("turnover24h")))

    def history(self, market: Market, interval: str, limit: int) -> list[dict]:
        rows = self._get("kline", interval=INTERVALS[interval], limit=limit, **self._where(market))["result"]["list"]
        return [{"time": int(r[0]) / 1000, "open": number(r[1]), "high": number(r[2]), "low": number(r[3]),
                 "close": number(r[4]), "volume": number(r[5])} for r in reversed(rows)]

    def funding(self, market: Market, limit: int) -> list[dict]:
        if market.kind != "perp":
            raise self.unsupported("funding")
        rows = self._get("funding/history", limit=min(limit, 200), **self._where(market))["result"]["list"]
        return [{"time": int(r["fundingRateTimestamp"]) / 1000, "rate": number(r["fundingRate"])} for r in reversed(rows)]

    def book(self, market: Market) -> dict:
        result = self._get("orderbook", limit=200, **self._where(market))["result"]
        return {"time": result["ts"] / 1000, "bids": [[float(p), float(s)] for p, s in result["b"]],
                "asks": [[float(p), float(s)] for p, s in result["a"]]}
