"""Hyperliquid: its own crypto perpetuals, plus the shares, commodities and indices other teams list there."""

import re
import threading
import time
from typing import Any

from ..model import Kind, Link, Market, Quote, Unit, label, number
from ..names import asset_name
from . import base

API = "https://api.hyperliquid.xyz/info"
SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
KINDS = {"stocks": "stock", "stock": "stock", "commodities": "commodity", "indices": "index", "fx": "fx",
         "FX": "fx", "crypto": "crypto"}
LISTING = re.compile(r"\((?:Nasdaq|NYSE|NYSE Arca|NYSE American|Cboe BZX): ([A-Z.]+)\)")


class Source(base.Source):
    name = "hyperliquid"
    about = "Perpetuals. No account needed. Its terms restrict people in the US."

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._lock = threading.Lock()
        self._stats: dict[str, tuple[float, dict]] = {}

    def _ask(self, kind: str, **query: Any) -> Any:
        return self.fetch(API, body={"type": kind, **query})

    def markets(self) -> list[Market]:
        labels = dict(self._ask("perpConciseAnnotations"))
        return [self._market(asset["name"], labels.get(asset["name"])) for venue in self._ask("allPerpMetas")
                for asset in venue["universe"] if not asset.get("isDelisted")]

    def _market(self, symbol: str, about: dict | None) -> Market:
        market_id = f"hyperliquid:{symbol}"
        if ":" not in symbol:
            bundle = re.fullmatch(r"k([A-Z]+)", symbol)  # kPEPE is a thousand PEPE
            return Market(id=market_id, source=self.name, symbol=symbol, asset=f"crypto:{bundle[1] if bundle else symbol}",
                          kind=Kind.PERP, unit=Unit.USD, units=1000.0 if bundle else 1.0, link=Link.TICKER_ONLY)
        ticker, about = symbol.split(":")[1], about or {}
        kind = KINDS.get(about.get("category") or "", "other")
        if kind == "stock" and re.fullmatch(r"[A-Z0-9.]+", about.get("displayName") or ""):
            ticker = about["displayName"]
        return Market(id=market_id, source=self.name, symbol=symbol, asset=asset_name(kind, ticker), kind=Kind.PERP,
                      unit=Unit.USD, words=label(" ".join(about.get("keywords") or [])), link=Link.TICKER_ONLY)

    def confirm(self, market: Market) -> Market:
        if ":" not in market.symbol or not market.asset.startswith("stock:"):
            return market
        text = (self._ask("perpAnnotation", coin=market.symbol) or {}).get("description") or ""
        listed = LISTING.search(text)
        if listed and f"stock:{listed[1]}" == market.asset:
            market.link, market.region = Link.CONFIRMED, "US"
        return market

    def _numbers(self, market: Market) -> dict:
        """Mark price, funding and volume. They come for a whole venue at once, so keep them for two seconds."""
        venue = market.symbol.split(":")[0] if ":" in market.symbol else ""
        with self._lock:
            when, rows = self._stats.get(venue, (0, {}))
            if time.monotonic() - when > 2 or not rows:
                meta, numbers = self._ask("metaAndAssetCtxs", **({"dex": venue} if venue else {}))
                rows = {asset["name"]: row for asset, row in zip(meta["universe"], numbers, strict=True)}
                self._stats[venue] = (time.monotonic(), rows)
        return rows.get(market.symbol) or {}

    def quote(self, market: Market) -> Quote:
        row, book = self._numbers(market), self.book(market)
        return Quote(market=market.id, time=book["time"], bid=book["bids"][0][0] if book["bids"] else None,
                     ask=book["asks"][0][0] if book["asks"] else None, mark=number(row.get("markPx")),
                     funding_rate=number(row.get("funding")), funding_hours=1.0,
                     volume_24h_usd=number(row.get("dayNtlVlm")))

    def history(self, market: Market, interval: str, limit: int) -> list[dict]:
        now = time.time()
        rows = self._ask("candleSnapshot", req={"coin": market.symbol, "interval": interval, "endTime": int(now * 1000),
                                                "startTime": int((now - SECONDS[interval] * limit) * 1000)})
        return [{"time": r["t"] / 1000, "open": number(r["o"]), "high": number(r["h"]), "low": number(r["l"]),
                 "close": number(r["c"]), "volume": number(r["v"])} for r in rows][-limit:]

    def funding(self, market: Market, limit: int) -> list[dict]:
        start = int((time.time() - 3600 * min(limit, 500)) * 1000)
        rows = self._ask("fundingHistory", coin=market.symbol, startTime=start)
        return [{"time": r["time"] / 1000, "rate": number(r["fundingRate"])} for r in rows][-limit:]

    def book(self, market: Market) -> dict:
        answer = self._ask("l2Book", coin=market.symbol)
        bids, asks = ([[float(x["px"]), float(x["sz"])] for x in side] for side in answer["levels"])
        return {"time": answer["time"] / 1000, "bids": bids, "asks": asks}
