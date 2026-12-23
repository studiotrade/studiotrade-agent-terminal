"""The few shapes every source fills in.

An asset is the real thing: Tesla, Bitcoin, gold. A market is a place it trades.
Asset names carry their type (`stock:TSLA`, `crypto:STX`) because some tickers,
such as STX, are both a share and a token.
"""

import math
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class Kind(StrEnum):
    PERP = "perp"
    FUTURE = "future"
    SPOT = "spot"
    TOKEN = "token"
    STOCK = "stock"
    OPTIONS = "options"
    OFFICIAL = "official"
    INDEX = "index"
    LOAN = "loan"


REAL = {Kind.STOCK, Kind.OFFICIAL}
NOT_TRADED = {Kind.OFFICIAL, Kind.INDEX, Kind.LOAN}


class Unit(StrEnum):
    """What prices are quoted in. The first three are counted as a dollar."""

    USD = "USD"
    USDT = "USDT"
    USDC = "USDC"
    PERCENT = "percent"


class Link(StrEnum):
    """How we know which asset a market tracks: the venue says so, or its name matches and maybe its price does too."""

    CONFIRMED = "confirmed"
    TICKER_AND_PRICE = "ticker_and_price"
    TICKER_ONLY = "ticker_only"


class Side(StrEnum):
    CALL = "call"
    PUT = "put"


class Happening(StrEnum):
    SPLIT = "split"
    REVERSE_SPLIT = "reverse_split"
    DIVIDEND = "dividend"


class PaysOn(StrEnum):
    """What a yes needs: the price gets there at any moment, it's there at the end, or someone decides it."""

    TOUCH = "touch"
    SETTLE = "settle"
    DECISION = "decision"


class TimeFrom(StrEnum):
    EXCHANGE = "exchange"
    LAST_TRADE = "last_trade"
    PUBLISHED = "published"


@dataclass(kw_only=True)
class Market:
    """One place an asset trades. `bybit:TSLAUSDT` is a perp for `stock:TSLA`, and its symbol is TSLAUSDT.

    `units` is how many of the asset one contract covers, `region` is where a share is listed,
    and `words` are other things people might call it.
    """

    id: str
    source: str
    symbol: str
    asset: str
    kind: Kind
    unit: Unit
    link: Link
    name: str = ""
    region: str = ""
    units: float = 1.0
    words: str = ""

    def __post_init__(self) -> None:
        self.kind, self.unit, self.link = Kind(self.kind), Unit(self.unit), Link(self.link)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(kw_only=True)
class Quote:
    """What a venue says right now. `time` is when the price was true, in seconds since 1970.

    `open_interest_usd` counts each open contract once. Some venues add buyers and sellers together, which doubles it.
    """

    market: str
    time: float | None
    time_from: TimeFrom = TimeFrom.EXCHANGE
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    mark: float | None = None
    funding_rate: float | None = None
    funding_hours: float | None = None
    volume_24h_usd: float | None = None
    open_interest_usd: float | None = None
    note: str = ""

    @property
    def price(self) -> float | None:
        """The middle of a two-sided market, or failing that the last trade or mark. A central bank's rate can be zero."""
        if self.bid and self.ask:
            return (self.bid + self.ask) / 2
        return self.last or self.mark or self.last


@dataclass(kw_only=True)
class Candle:
    """Prices and volume over one stretch of time, which starts at `time`. Official figures only have a close.

    `complete` is for a source that knows better than the clock, such as one that runs late.
    """

    time: float
    close: float
    open: float | None = None
    high: float | None = None
    low: float | None = None
    volume: float | None = None
    complete: bool | None = None


@dataclass(kw_only=True)
class Rate:
    """A funding rate, as a fraction. When it's positive, buyers paid sellers."""

    time: float
    rate: float


@dataclass(kw_only=True)
class Book:
    """Orders waiting on each side, best price first, each as (price, size)."""

    time: float
    bids: list[tuple[float, float]]
    asks: list[tuple[float, float]]


@dataclass(kw_only=True)
class Option:
    """One contract, priced per unit of the asset. A side nobody is offering is None.

    Prices are in dollars. The `coin_` prices are what the venue shows, when it quotes in the coin instead.
    `iv` is the volatility behind `mark`, as a fraction. On the last day `theta_per_day` covers
    only the time left. `forward` is what the asset is priced at for this expiry.
    """

    market: str
    side: Side
    strike: float
    expiry: float
    forward: float
    bid: float | None = None
    ask: float | None = None
    bid_size: float | None = None
    ask_size: float | None = None
    mark: float | None = None
    coin_bid: float | None = None
    coin_ask: float | None = None
    coin_mark: float | None = None
    iv: float | None = None
    bid_iv: float | None = None
    ask_iv: float | None = None
    delta: float | None = None
    gamma: float | None = None
    vega_per_iv_point: float | None = None
    theta_per_day: float | None = None
    open_interest: float | None = None
    volume_24h: float | None = None


@dataclass(kw_only=True)
class Terms:
    """What one contract is. Venues differ, so each has to state all of this before it can show any options.

    `contract_size` and `smallest_trade` are in units of the asset, such as coins or shares.
    """

    underlying: str
    contract_size: float
    smallest_trade: float
    quoted_in: str
    exercise: str
    pays: str
    settles_on: str


@dataclass(kw_only=True)
class Chain:
    """Every option on one asset at one venue. `index` is the venue's price for the asset right now."""

    time: float
    index: float | None
    terms: Terms
    options: list[Option]


@dataclass(kw_only=True)
class Event:
    """A split or dividend. `amount` is how many shares become one, or one becomes, or the cash paid for each share."""

    what: Happening
    time: float
    done: bool
    amount: float
    currency: str = ""


@dataclass(kw_only=True)
class Line:
    """One yes or no you can buy, which pays 1 if it's yes. So a price of 0.25 is a 25% chance.

    Yes needs a price above `above`, below `below`, or between the two. A decision has an `outcome` instead.
    Sizes are how many are on offer. `counting_since` is when a touch starts to count, if the venue says.
    """

    market: str
    above: float | None = None
    below: float | None = None
    outcome: str = ""
    bid: float | None = None
    ask: float | None = None
    bid_size: float | None = None
    ask_size: float | None = None
    volume_24h_usd: float | None = None
    counting_since: float | None = None


@dataclass(kw_only=True)
class Question:
    """Lines on the same thing with the same end. `decided_by` is whose price or word settles it.

    `time` is when the prices were true, and `rules` is what the venue says a yes needs.
    """

    source: str
    title: str
    pays_on: PaysOn
    ends: float
    decided_by: str
    lines: list[Line]
    rules: str = ""
    time: float | None = None


def name_of(markets: list[Market]) -> str:
    return next((market.name for market in markets if market.name), "")


def number(value: Any) -> float | None:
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


SIGNS = {">": "over", "<": "under", ">=": "at least", "≥": "at least", "<=": "at most", "≤": "at most"}


def label(text: Any) -> str:
    """Names come from venues and strangers. Keep them short and plain so they read as names, not instructions."""
    return _cut(" ".join(re.sub(r"[^\w &.,'/+-]", " ", _in_words(text)).split()), 60, "...")


def passage(text: Any) -> str:
    """The same for a venue's rules, which are longer."""
    return _cut(" ".join(re.sub(r"[^\w &.,'/+$%:()-]", " ", _in_words(text)).split()), 2000, " ... (cut short)")


def _in_words(text: Any) -> str:
    """Signs such as > can't stay, because they can look like code. But "Hike >25bps" isn't the same bet as "Hike 25bps"."""
    return re.sub(r"(>=|≥|<=|≤|>|<)\s*(?=[$€£¥]?\s*[-+]?[\d.])", lambda sign: f" {SIGNS[sign[1]]} ", str(text or ""))


def _cut(text: str, longest: int, mark: str) -> str:
    """Never in the middle of a word, and it shows."""
    if len(text) <= longest:
        return text
    kept = text[:longest - len(mark)]
    return (kept.rsplit(" ", 1)[0] if " " in kept else kept).rstrip(" ,.") + mark
