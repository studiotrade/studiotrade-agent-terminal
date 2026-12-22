"""The few shapes every source fills in.

An asset is the real thing: Tesla, Bitcoin, gold. A market is a place it trades.
Asset names carry their type (`stock:TSLA`, `crypto:STX`) because some tickers,
such as STX, are both a share and a token.
"""

import math
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

# How we know which asset a market tracks.
CONFIRMED = "confirmed"  # the venue says so
PRICE = "ticker_and_price"  # the names match, and it trades at the same price as the others
TICKER = "ticker_only"  # the names match, and nothing else backs it up


@dataclass
class Market:
    id: str  # bybit:TSLAUSDT
    source: str  # bybit
    symbol: str  # what the venue calls it
    asset: str  # stock:TSLA
    kind: str  # perp, future, spot, token or stock
    unit: str  # USD, USDT or USDC
    name: str = ""  # Tesla Inc
    region: str = ""  # for stocks: US, HK, KR...
    units: float = 1.0  # how many of the asset one contract covers
    link: str = CONFIRMED
    words: str = ""  # other words people might search for

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Quote:
    market: str
    time: float | None = None  # seconds since 1970, when the price was true
    time_from: str = "exchange"  # exchange, last_trade or received
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    mark: float | None = None
    funding_rate: float | None = None
    funding_hours: float | None = None  # how often that rate is paid
    volume_24h_usd: float | None = None
    note: str = ""

    @property
    def price(self) -> float | None:
        """The middle of a two-sided market, or failing that the last trade or mark."""
        if self.bid and self.ask:
            return (self.bid + self.ask) / 2
        return self.last or self.mark


def name_of(markets: list[Market]) -> str:
    return next((market.name for market in markets if market.name), "")


def number(value) -> float | None:
    """Turn a venue's text into a number. Missing stays missing, never zero."""
    if value is None or value == "":
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def iso(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def from_iso(text: str) -> float:
    moment = datetime.fromisoformat(text)
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()


def label(text) -> str:
    """Names come from venues and strangers. Keep them short and plain so they read as names, not instructions."""
    return re.sub(r"[^\w &.,'/+-]", " ", str(text or ""))[:60].strip()
