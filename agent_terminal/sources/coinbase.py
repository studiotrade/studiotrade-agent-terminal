"""Coinbase: crypto spot in dollars. No account needed, and it works in the US."""

from ..model import Book, Candle, Kind, Link, Market, Quote, Unit, from_iso, number
from . import base

API = "https://api.exchange.coinbase.com/products"
SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400}


class Source(base.Source):
    name = "coinbase"
    about = "Crypto spot in dollars. No account needed."
    trades_usdt_for_dollars = True

    def markets(self) -> list[Market]:
        return [Market(id=f"coinbase:{row['id']}", source=self.name, symbol=row["id"],
                       asset=f"crypto:{row['base_currency']}", kind=Kind.SPOT, unit=Unit(row["quote_currency"]),
                       link=Link.TICKER_ONLY)
                for row in self.fetch(API)
                if row["status"] == "online" and not row["trading_disabled"] and row["quote_currency"] in ("USD", "USDC")]

    def quote(self, market: Market) -> Quote:
        book = self.fetch(f"{API}/{market.symbol}/book?level=1")
        ticker = self.fetch(f"{API}/{market.symbol}/ticker")
        last, volume = number(ticker.get("price")), number(ticker.get("volume"))
        traded = from_iso(ticker["time"]) if ticker.get("time") else None
        return Quote(market=market.id, time=from_iso(book["time"]), last=last,
                     bid=number(book["bids"][0][0]) if book["bids"] else None,
                     ask=number(book["asks"][0][0]) if book["asks"] else None,
                     volume_24h_usd=last * volume if last and volume else None).last_traded(traded)

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        if interval not in SECONDS:
            raise self.unsupported(f"{interval} history", intervals=sorted(SECONDS))
        rows = self.fetch(f"{API}/{market.symbol}/candles?granularity={SECONDS[interval]}")
        return [Candle(time=r[0], low=r[1], high=r[2], open=r[3], close=r[4], volume=r[5]) for r in sorted(rows)][-limit:]

    def book(self, market: Market) -> Book:
        answer = self.fetch(f"{API}/{market.symbol}/book?level=2")
        return Book(time=from_iso(answer["time"]), bids=[(float(p), float(s)) for p, s, _ in answer["bids"][:1000]],
                    asks=[(float(p), float(s)) for p, s, _ in answer["asks"][:1000]])
