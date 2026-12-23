"""Hyperliquid: its own crypto perpetuals, the shares, commodities and indices other teams list there, and spot."""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..errors import TerminalError
from ..model import (
    Book,
    Candle,
    Kind,
    Line,
    Link,
    Market,
    PaysOn,
    Question,
    Quote,
    Rate,
    Unit,
    as_written,
    from_iso,
    number,
)
from ..names import asset_name, split_bundle
from . import base

API = "https://api.hyperliquid.xyz/info"
SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
KINDS = {"stocks": "stock", "stock": "stock", "commodities": "commodity", "indices": "index", "fx": "fx", "rates": "yield",
         "FX": "fx", "crypto": "crypto"}
SPOT_TRADED_USD = 10_000
MOST_RATES = 500
LISTING = re.compile(r"\((?:Nasdaq|NYSE|NYSE Arca|NYSE American|Cboe BZX): ([A-Z.]+)\)")


class Source(base.Source):
    name = "hyperliquid"
    about = "Perpetuals and spot. No account needed. Its terms restrict people in the US."

    def _ask(self, kind: str, **query: Any) -> Any:
        return self.fetch(API, body={"type": kind, **query})

    def markets(self) -> list[Market]:
        labels = dict(self._ask("perpConciseAnnotations"))
        perps = [self._market(asset["name"], labels.get(asset["name"])) for venue in self._ask("allPerpMetas")
                 for asset in venue["universe"] if not asset.get("isDelisted")]
        return perps + self._spot()

    def _spot(self) -> list[Market]:
        """Anyone can list a token here under any free name, and most never trade. So only the ones that do are included.

        Bitcoin comes in through a service called Unit, which lists it as UBTC, or Unit Bitcoin. Its other coins match.
        """
        meta, numbers = self._ask("spotMetaAndAssetCtxs")
        tokens, traded = {token["index"]: token for token in meta["tokens"]}, {row["coin"]: row for row in numbers}
        found = []
        for pair in meta["universe"]:
            token, paid_in = (tokens[index] for index in pair["tokens"])
            volume = number(traded.get(pair["name"], {}).get("dayNtlVlm")) or 0
            if paid_in["name"] == Unit.USDC and volume >= SPOT_TRADED_USD:
                name, called = token["name"], as_written(token.get("fullName"))
                coin = name[1:] if name.startswith("U") and called.startswith("Unit ") else name
                found.append(Market(id=f"hyperliquid:spot/{name}", source=self.name, symbol=pair["name"], words=called,
                                    asset=f"crypto:{coin}", kind=Kind.SPOT, unit=Unit.USDC, link=Link.TICKER_ONLY))
        return found

    def _market(self, symbol: str, about: dict | None) -> Market:
        market_id = f"hyperliquid:{symbol}"
        if ":" not in symbol:
            ticker, units = split_bundle(symbol)
            return Market(id=market_id, source=self.name, symbol=symbol, asset=f"crypto:{ticker}",
                          kind=Kind.PERP, unit=Unit.USD, units=units, link=Link.TICKER_ONLY)
        ticker, about = symbol.split(":")[1], about or {}
        kind = KINDS.get(about.get("category") or "", "other")
        if kind == "stock" and re.fullmatch(r"[A-Z0-9.]+", about.get("displayName") or ""):
            ticker = about["displayName"]
        return Market(id=market_id, source=self.name, symbol=symbol, asset=asset_name(kind, ticker), kind=Kind.PERP,
                      unit=Unit.USD, words=as_written(" ".join(about.get("keywords") or [])), link=Link.TICKER_ONLY)

    def confirm(self, market: Market) -> Market:
        if ":" not in market.symbol or not market.asset.startswith("stock:"):
            return market
        text = (self._ask("perpAnnotation", coin=market.symbol) or {}).get("description") or ""
        listed = LISTING.search(text)
        if listed and f"stock:{listed[1]}" == market.asset:
            market.link, market.region = Link.CONFIRMED, "US"
        return market

    def _numbers(self, market: Market) -> dict:
        """Mark price, funding and volume. They come for a whole venue at once."""
        venue = market.symbol.split(":")[0] if ":" in market.symbol else ""

        def ask() -> dict:
            if market.kind == Kind.SPOT:
                return {row["coin"]: row for row in self._ask("spotMetaAndAssetCtxs")[1]}
            meta, numbers = self._ask("metaAndAssetCtxs", **({"dex": venue} if venue else {}))
            return {asset["name"]: row for asset, row in zip(meta["universe"], numbers, strict=True)}

        return self.keep(f"{venue} {market.kind}", ask).get(market.symbol) or {}

    def quote(self, market: Market) -> Quote:
        """Its open interest adds buyers and sellers together. It doesn't say so, but its public accounts add up that way."""
        row, book = self._numbers(market), self.book(market)
        contracts, mark = number(row.get("openInterest")), number(row.get("markPx"))
        return Quote(market=market.id, time=book.time, bid=book.bids[0][0] if book.bids else None,
                     ask=book.asks[0][0] if book.asks else None, mark=mark,
                     funding_rate=number(row.get("funding")), funding_hours=1.0 if market.kind == Kind.PERP else None,
                     volume_24h_usd=number(row.get("dayNtlVlm")),
                     open_interest_usd=None if contracts is None or mark is None else contracts * mark / 2)

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        now = time.time()
        rows = self._ask("candleSnapshot", req={"coin": market.symbol, "interval": interval, "endTime": int(now * 1000),
                                                "startTime": int((now - SECONDS[interval] * limit) * 1000)})
        return [Candle(time=r["t"] / 1000, open=float(r["o"]), high=float(r["h"]), low=float(r["l"]), close=float(r["c"]),
                       volume=float(r["v"])) for r in rows][-limit:]

    def funding(self, market: Market, limit: int) -> list[Rate]:
        if market.kind != Kind.PERP:
            raise self.unsupported("funding")

        def ask(end: float) -> list[Rate]:
            start = end - 3600 * min(limit, MOST_RATES - 1)
            rows = self._ask("fundingHistory", coin=market.symbol, startTime=int(start * 1000), endTime=int(end * 1000))
            return [Rate(time=r["time"] / 1000, rate=float(r["fundingRate"])) for r in rows]

        return self.back_through(ask, limit)

    def book(self, market: Market) -> Book:
        answer = self._ask("l2Book", coin=market.symbol)
        bids, asks = ([(float(x["px"]), float(x["sz"])) for x in side] for side in answer["levels"])
        return Book(time=answer["time"] / 1000, bids=bids, asks=asks)

    def questions(self, asset: str, markets: list[Market]) -> list[Question] | None:
        """Hyperliquid lists each line on its own, so put the ones that share an end and a price together.

        One that has just ended can still be listed after its orders are gone, and asking for those is an error.
        """
        if not markets:
            return None
        ours = {market.symbol: market for market in markets}
        found: dict[tuple, list[tuple[dict, float]]] = {}
        for listed in self._ask("outcomeMeta")["outcomes"]:
            terms = dict(part.split(":", 1) for part in listed["description"].split("|") if ":" in part)
            market = ours.get(terms.get("perp") or terms.get("underlying") or "")
            level = number(terms.get("target") or terms.get("threshold") or terms.get("targetPrice"))
            if market and level and (ends := _when(terms.get("time") or terms["expiry"])) > self.now():
                touch = listed["name"] == "template:priceTouch"
                price = as_written(terms.get("priceDescription")) or f"{market.symbol} perp mark"
                found.setdefault((touch, ends, price, market.id), []).append((listed, level))
        with ThreadPoolExecutor(8) as pool:
            return list(pool.map(lambda item: self._question(ours, *item), found.items()))

    def _question(self, ours: dict[str, Market], shared: tuple, listed: list[tuple[dict, float]]) -> Question:
        touch, ends, price, market_id = shared
        symbol = market_id.split(":", 1)[1]
        mark = number(self._numbers(ours[symbol]).get("markPx")) if touch else None
        if touch and mark is None:
            raise TerminalError("no_price", f"It has no price for {symbol}, so it isn't clear which side each touch is on")
        lines, times = [], []
        for outcome, level in listed:
            book = self.book(Market(id=market_id, source=self.name, symbol=f"#{outcome['outcome'] * 10}",
                                    asset=ours[symbol].asset, kind=Kind.PERP, unit=Unit.USD, link=Link.CONFIRMED))
            times.append(book.time)
            below = touch and mark is not None and level < mark
            (bid, bid_size), (ask, ask_size) = (side[0] if side else (None, None) for side in (book.bids, book.asks))
            lines.append(Line(market=f"hyperliquid:#{outcome['outcome'] * 10}", above=None if below else level,
                              below=level if below else None, bid=bid, ask=ask, bid_size=bid_size, ask_size=ask_size))
        return Question(source=self.name, title=f"{symbol} {'touches' if touch else 'ends above'}",
                        pays_on=PaysOn.TOUCH if touch else PaysOn.SETTLE,
                        ends=ends,
                        decided_by=price, lines=lines, time=min(times),
                        rules=as_written(listed[0][0]["description"]))


def _when(text: str) -> float:
    """Its times look like 20261225-0800."""
    return from_iso(f"{text[:4]}-{text[4:6]}-{text[6:8]}T{text[9:11]}:{text[11:13]}:00Z")
