"""The few shapes every source fills in.

An asset is the real thing: Tesla, Bitcoin, gold. A market is a place it trades.
Asset names carry their type (`stock:TSLA`, `crypto:STX`) because some tickers,
such as STX, are both a share and a token.
"""

import math
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from .text import tidy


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


OLD_AFTER_SECONDS = 60
REAL = {Kind.STOCK, Kind.OFFICIAL}
NOT_TRADED = {Kind.OFFICIAL, Kind.INDEX, Kind.LOAN}


class Unit(StrEnum):
    """What prices are quoted in. Volume and open interest count the first three as a dollar."""

    USD = "USD"
    USDT = "USDT"
    USDC = "USDC"
    PERCENT = "percent"


class Link(StrEnum):
    """How we know which asset a market tracks: the venue says so, or its name matches and maybe its price does too.

    A share nobody lists is unchecked until it has a price, because it may not exist.
    """

    CONFIRMED = "confirmed"
    TICKER_AND_PRICE = "ticker_and_price"
    TICKER_ONLY = "ticker_only"
    UNCHECKED = "unchecked"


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
            return tidy((self.bid + self.ask) / 2)
        price = self.last or self.mark or self.last
        return None if price is None else tidy(price)

    def last_traded(self, when: float | None) -> "Quote":
        """Without both sides, the price is the last trade, so it needs that trade's time. None if the venue doesn't say."""
        if self.last and not (self.bid and self.ask):
            return replace(self, time=when, time_from=TimeFrom.LAST_TRADE)
        return self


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
    `decided_by` is whose price or word settles it, and `rules` is what a yes needs. `time` is when the prices were
    true. `counting_since` is when a touch starts to count, if known. Given two ends, `ends` is the later one.
    """

    market: str
    ends: float
    decided_by: str
    rules: str = ""
    time: float | None = None
    above: float | None = None
    below: float | None = None
    outcome: str = ""
    bid: float | None = None
    ask: float | None = None
    bid_size: float | None = None
    ask_size: float | None = None
    volume_24h_usd: float | None = None
    counting_since: float | None = None
    may_end_earlier: float | None = None


@dataclass(kw_only=True)
class Question:
    """Lines a venue lists together. Each has its own rules, end and age, because one venue's lines can differ."""

    source: str
    title: str
    pays_on: PaysOn
    lines: list[Line]


@dataclass(kw_only=True)
class Coin:
    """What an account has of one coin. `amount` is negative when more is owed than held. `borrowed` is already taken off it.
    With `is_collateral` false, it doesn't back the positions.

    `listed_as` names markets that are on the same asset, best first. `feed` finds the asset from them, here and below.
    """

    coin: str
    amount: float | None
    worth_usd: float | None = None
    borrowed: float | None = None
    is_collateral: bool = True
    listed_as: tuple[str, ...] = ()
    asset: str = ""


@dataclass(kw_only=True)
class Position:
    """One open position. `size` and `worth_usd` are negative for a short. An empty `size_in` means units of the asset.

    `stop` and `take_profit` are the ones attached to it. `delta` is the venue's own figure. `hedge_side` is long or short
    if one market can hold both at once, empty if it can't, and None if we don't know. The `_changes` are when the venue
    will change its margin or leverage by itself.
    """

    market: str
    listed_as: tuple[str, ...]
    size: float
    size_in: str
    is_option: bool
    being_closed: bool
    entry: float | None = None
    mark: float | None = None
    worth_usd: float | None = None
    profit_usd: float | None = None
    liquidation: float | None = None
    stop: float | None = None
    take_profit: float | None = None
    trailing_stop_distance: float | None = None
    delta: float | None = None
    can_only_shrink: bool = False
    maintenance_margin_changes: float | None = None
    leverage_changes: float | None = None
    hedge_side: str | None = None
    asset: str = ""
    units: float = 1.0

    @property
    def is_long(self) -> bool:
        return self.size > 0


@dataclass(kw_only=True)
class Order:
    """One waiting order. `whole_position` ones have no size. `kind` is what it becomes once it's triggered.

    `untriggered` is only true if the venue says so. `trigger_goes_by` is last, mark or index. `hedge_side` is
    the side it opens or closes, as on a position. `stop` and `take_profit` start once it fills. The ones that turn
    into a limit order have a `_limit`. `priced_by_iv` is a fraction.
    """

    market: str
    listed_as: tuple[str, ...]
    side: str
    kind: str
    size: float | None
    size_in: str
    whole_position: bool
    untriggered: bool
    filled: float | None = None
    price: float | None = None
    trigger: float | None = None
    trigger_type: str | None = None
    triggers_when: str | None = None
    trigger_goes_by: str | None = None
    only_closes: bool | None = None
    stop: float | None = None
    take_profit: float | None = None
    stop_limit: float | None = None
    take_profit_limit: float | None = None
    stop_goes_by: str | None = None
    stop_whole_position: bool | None = None
    may_borrow: bool = False
    priced_by_iv: float | None = None
    placed: float | None = None
    hedge_side: str | None = None
    asset: str = ""
    units: float = 1.0


@dataclass(kw_only=True)
class Holdings:
    """One account at one moment. `unread` says what couldn't be read, or not to the end, and why.

    `coins` or `funding_coins` is None if that part couldn't be read.
    """

    time: float
    worth_usd: float | None
    free_usd: float | None
    maintenance_margin_used_pct: float | None
    coins: list[Coin] | None
    funding_coins: list[Coin] | None
    positions: list[Position]
    orders: list[Order]
    unread: dict[str, str]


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


LONGEST_TEXT = 5000
CUT_SHORT = " ... [cut short by Agent Terminal]"


def as_written(text: Any) -> str:
    """A venue's own words, untouched, because one sign can change what a bet means. Only a very long text is cut."""
    text = str(text or "")
    return text if len(text) <= LONGEST_TEXT else text[:LONGEST_TEXT] + CUT_SHORT
