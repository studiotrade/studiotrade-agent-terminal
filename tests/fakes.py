"""An invented market. No test needs the internet.

NIGHT is a Tuesday at 3:22 am in New York. TESLA trades on two venues, and its real share last traded at CLOSED_AT.
What tests save goes in FOLDER, which is deleted when they finish.
"""

import atexit
import tempfile
from pathlib import Path

from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import Book, Candle, Chain, Kind, Link, Market, Quote, Rate, Terms, TimeFrom, Unit, from_iso
from agent_terminal.sources.base import Source
from agent_terminal.store import Store
from agent_terminal.terminal import Terminal

FOLDER = tempfile.TemporaryDirectory()
atexit.register(FOLDER.cleanup)
NIGHT = from_iso("2026-12-22T08:22:00Z")
MIDDAY = from_iso("2026-12-22T17:00:00Z")
TERMS = Terms(underlying="An invented index", contract_size=1.0, smallest_trade=0.1, quoted_in="USDT",
              exercise="Only at expiry", pays="Cash", settles_on="The index at expiry")


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Venue(Source):
    """Markets and prices are whatever the test says they are."""

    def __init__(self, name, clock, markets):
        super().__init__({})
        self.name, self.clock, self.rows, self.down = name, clock, markets, False
        self.prices, self.ages, self.books, self.contracts, self.happened, self.asked = {}, {}, {}, {}, {}, {}
        self.rates: list = []
        self.open_interest, self.half_gap = {}, 0.0001

    def markets(self):
        if self.down:
            raise TerminalError("unreachable", f"Couldn't reach {self.name}")
        return self.rows

    def quote(self, market):
        if self.down:
            raise TerminalError("unreachable", f"Couldn't reach {self.name}")
        price = self.prices[market.id]
        place = [m.id for m in self.rows].index(market.id)
        return Quote(market=market.id, time=self.clock() - self.ages.get(market.id, 0),
                     bid=price * (1 - self.half_gap), ask=price * (1 + self.half_gap),
                     volume_24h_usd=1000 * (len(self.rows) - place), open_interest_usd=self.open_interest.get(market.id))

    def history(self, market, interval, limit):
        price = self.prices[market.id]
        return [Candle(time=self.clock() - 3600 * n, open=price, high=price, low=price, close=price, volume=1.0)
                for n in range(limit, 0, -1)]

    def funding(self, market, limit):
        return self.rates or [Rate(time=self.clock() - 8 * 3600 * n, rate=0.0001) for n in range(limit, 0, -1)]

    def book(self, market):
        return Book(time=self.clock(), **self.books[market.id])

    def options(self, market):
        if self.down:
            raise TerminalError("unreachable", f"Couldn't reach {self.name}")
        return Chain(time=self.clock() - self.ages.get(market.id, 0), index=100.0, terms=TERMS,
                     options=self.contracts[market.id])

    def questions(self, asset, markets):
        if self.down:
            raise TerminalError("unreachable", f"Couldn't reach {self.name}")
        return self.asked.get(asset, [])

    def events(self, market):
        return self.happened.get(market.id, [])


class Shares(Source):
    name = "alpaca"

    def __init__(self, clock, price, traded, key=True):
        super().__init__({})
        self.clock, self.price, self.traded, self.key = clock, price, traded, key
        self.unknown, self.down = ("TYPO",), False

    def problem(self):
        return None if self.key else "Needs a key"

    def market_for(self, asset, region, name):
        ticker = asset.split(":")[1]
        return Market(id=f"alpaca:{ticker}", source=self.name, symbol=ticker, asset=asset, kind=Kind.STOCK, unit=Unit.USD,
                      link=Link.UNCHECKED, name=name, region=region) if region == "US" else None

    def quote(self, market):
        if self.down:
            raise TerminalError("unreachable", "Couldn't reach alpaca")
        if market.symbol in self.unknown:
            raise TerminalError("not_found", "It answered 404.")
        return Quote(market=market.id, time=self.traded, time_from=TimeFrom.LAST_TRADE, last=self.price)


def market(id, asset, kind="perp", unit="USDT", **more):
    source, symbol = id.split(":", 1)
    return Market(id=id, source=source, symbol=symbol, asset=asset, kind=kind, unit=unit,
                  **{"link": Link.TICKER_ONLY, **more})


def terminal(now=NIGHT, shares=None, **venues):
    clock = Clock(now)
    sources = {name: Venue(name, clock, rows) for name, rows in venues.items()}
    if shares:
        sources["alpaca"] = Shares(clock, *shares)
    made = Terminal(sources, Store(Path(tempfile.mkdtemp(dir=FOLDER.name)) / "t.db"), clock)
    made.clock = clock
    return made


TESLA = {"bybit": [market("bybit:TSLAUSDT", "stock:TSLA", name="Tesla Inc", region="US")],
         "other": [market("other:TSLA", "stock:TSLA", unit="USD")]}
CLOSED_AT = from_iso("2026-12-21T21:00:00Z")


def hear(t, number=None):
    """Wait without waiting, and pass on what comes, as every program that asks does."""
    answer = watch.wait(t, number, 0)
    watch.passed_on(t)
    return answer


def one_market():
    """Just bitcoin, at 100."""
    t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
    t.sources["bybit"].prices = {"bybit:BTCUSDT": 100.0}
    return t


def only_says_where(case, answer, kind, file):
    """The whole answer to an error nobody expected, so a field that quotes the error can't be added unnoticed."""
    case.assertEqual({**answer, "message": "x"}, {"error": "bug", "message": "x"})
    case.assertRegex(answer["message"], rf"\ASomething broke: {kind} in {file}\.py on line \d+\Z")
