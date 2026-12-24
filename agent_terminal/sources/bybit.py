"""Bybit: perpetuals and futures on crypto, shares, commodities and currencies, plus spot, options and borrowing rates.

Prices here are public. `bybit_account.py` reads the person's own accounts. Bybit blocks US and mainland China addresses.
"""

from collections.abc import Callable
from dataclasses import replace
from typing import Any
from urllib.parse import urlencode

from ..errors import TerminalError
from ..model import (
    Book,
    Candle,
    Chain,
    Event,
    Happening,
    Holdings,
    Kind,
    Link,
    Market,
    Option,
    Quote,
    Rate,
    Side,
    Terms,
    Unit,
    as_written,
    number,
)
from ..names import asset_name, split_bundle
from ..net import fetch_json
from . import base, bybit_account

API = "https://api.bybit.com/v5/market/"
BORROWING = "https://api.bybit.com/v5/spot-margin-trade/data"
EVERYONE = "No VIP"
HOURS_A_YEAR = 24 * 365
MOST_RATES = 200
INTERVALS = {"1m": "1", "5m": "5", "15m": "15", "1h": "60", "4h": "240", "1d": "D"}
KINDS = {"stock": "stock", "ETF": "stock", "commodity": "commodity", "forex": "fx"}
DOLLARS = set(Unit)
HAPPENINGS = {"ForwardSplit": Happening.SPLIT, "ReverseSplit": Happening.REVERSE_SPLIT,
              "Dividend": Happening.DIVIDEND}


class Source(base.Source):
    name = "bybit"
    about = ("Perpetuals, futures, spot, options and borrowing rates. No account needed. "
             "Blocked in the US and mainland China.")
    trades_usdt_for_dollars = True

    def __init__(self, config: dict, fetch: Callable[..., Any] = fetch_json) -> None:
        """Keys go straight into something that can't show them, and the settings they came from aren't kept."""
        super().__init__({}, fetch)
        self.logins = bybit_account.logins(config, self.secrets)

    def accounts(self) -> list[str]:
        return list(self.logins)

    def holdings(self, account: str) -> Holdings:
        login = self.logins[account]
        if isinstance(login, str):
            raise TerminalError("bad_config", login)
        return bybit_account.Reader(login, self.fetch, self.now).read()

    def _get(self, path: str, **query: Any) -> dict:
        return self._ask(API + path, **query)

    def _ask(self, address: str, **query: Any) -> dict:
        answer = self.fetch(address + "?" + urlencode(query))
        if answer.get("retCode") != 0:
            raise TerminalError("source_error", f"Bybit said: {answer.get('retMsg')}")
        return answer

    def _instruments(self, category: str, **query: str) -> list[dict]:
        cursor = ""
        rows: list[dict] = []
        while True:
            result = self._get("instruments-info", category=category, limit=1000, cursor=cursor, **query)["result"]
            rows += result["list"]
            cursor = result.get("nextPageCursor")
            if not cursor:
                return [row for row in rows if row["status"] == "Trading" and row["quoteCoin"] in DOLLARS]

    def markets(self) -> list[Market]:
        derivatives = [self._derivative(row) for row in self._instruments("linear")]
        on = {row["baseCoin"] for row in self._get("option-base-coins")["result"]["list"]
              if row["hasSymbol"] and row["quoteCoin"] in DOLLARS}
        return [*derivatives, *self._option_sets(derivatives, on), *map(self._spot, self._instruments("spot")),
                *(self._loan(row["currency"]) for row in self._borrowing()[1] if row["borrowable"])]

    def _borrowing(self, **query: str) -> tuple[float, list[dict]]:
        """When it answered, and what an account with no VIP level pays for each coin."""
        answer = self._ask(BORROWING, vipLevel=EVERYONE, **query)
        levels = (answer["result"] or {}).get("vipCoinList") or []
        return answer["time"] / 1000, [row for level in levels if level["vipLevel"] == EVERYONE for row in level["list"]]

    def _loan(self, coin: str) -> Market:
        return Market(id=f"bybit:borrow/{coin}", source=self.name, symbol=f"borrow/{coin}", asset=f"borrow:{coin}",
                      kind=Kind.LOAN, unit=Unit.PERCENT, link=Link.CONFIRMED, name=f"Borrowing {coin}")

    def _option_sets(self, derivatives: list[Market], on: set[str]) -> list[Market]:
        """Options are on the same thing as the perp with that name, so TSLA options are on whatever TSLAUSDT tracks."""
        perps = {market.symbol: market for market in derivatives if market.kind == Kind.PERP}
        return [replace(perps[f"{coin}USDT"], id=f"bybit:options/{coin}", symbol=coin, kind=Kind.OPTIONS)
                for coin in sorted(on) if f"{coin}USDT" in perps]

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
                      name=as_written(row.get("fullName")), region=row.get("marketRegion") or "", units=units, link=link)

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

    def _where(self, market: Market) -> dict:
        if market.kind == Kind.LOAN:
            raise self.unsupported("more than the rate right now")
        return {"category": "spot" if market.id.startswith("bybit:spot/") else "linear", "symbol": market.symbol}

    def _loan_quote(self, market: Market) -> Quote:
        coin = market.symbol.removeprefix("borrow/")
        time, rows = self._borrowing(currency=coin)
        hourly = number(rows[0]["hourlyBorrowRate"]) if rows and rows[0]["borrowable"] else None
        if hourly is None:
            raise TerminalError("no_price", f"Bybit isn't lending {coin} right now")
        most = number(rows[0]["maxBorrowingAmount"])
        return Quote(market=market.id, time=time, last=hourly * HOURS_A_YEAR * 100,
                     note="A yearly rate, not compounded, for an account with no VIP level. Interest is charged every hour."
                     + (f" The most you can borrow is {most:,.10g} {coin}." if most else ""))

    def quote(self, market: Market) -> Quote:
        if market.kind == Kind.LOAN:
            return self._loan_quote(market)
        answer = self._get("tickers", **self._where(market))
        row = answer["result"]["list"][0]
        perp = market.kind == Kind.PERP
        return Quote(market=market.id, time=answer["time"] / 1000, bid=number(row["bid1Price"]),
                     ask=number(row["ask1Price"]), last=number(row["lastPrice"]), mark=number(row.get("markPrice")),
                     funding_rate=number(row.get("fundingRate")) if perp else None,
                     funding_hours=number(row.get("fundingIntervalHour")) if perp else None,
                     volume_24h_usd=number(row.get("turnover24h")),
                     open_interest_usd=number(row.get("singleOpenInterestValue"))).last_traded(None)

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        rows = self._get("kline", interval=INTERVALS[interval], limit=limit, **self._where(market))["result"]["list"]
        return [Candle(time=int(r[0]) / 1000, open=float(r[1]), high=float(r[2]), low=float(r[3]), close=float(r[4]),
                       volume=float(r[5])) for r in reversed(rows)]

    def funding(self, market: Market, limit: int) -> list[Rate]:
        if market.kind != Kind.PERP:
            raise self.unsupported("funding")

        def ask(end: float) -> list[Rate]:
            rows = self._get("funding/history", limit=min(limit, MOST_RATES), endTime=int(end * 1000),
                             **self._where(market))["result"]["list"]
            return [Rate(time=int(r["fundingRateTimestamp"]) / 1000, rate=float(r["fundingRate"])) for r in reversed(rows)]

        return self.back_through(ask, limit)

    def book(self, market: Market) -> Book:
        result = self._get("orderbook", limit=1000, **self._where(market))["result"]
        return Book(time=result["ts"] / 1000, bids=[(float(p), float(s)) for p, s in result["b"]],
                    asks=[(float(p), float(s)) for p, s in result["a"]])

    def options(self, market: Market) -> Chain:
        """Bybit keeps quoting contracts for a while after they expire, so only the ones still trading count."""
        listed = {row["symbol"]: row for row in self._instruments("option", baseCoin=market.symbol)}
        answer = self._get("tickers", category="option", baseCoin=market.symbol)
        rows = [row for row in answer["result"]["list"] if row["symbol"] in listed]
        return Chain(time=answer["time"] / 1000, index=float(rows[0]["indexPrice"]) if rows else None,
                     terms=self._terms(market, listed), options=[self._option(row, listed[row["symbol"]]) for row in rows])

    def events(self, market: Market) -> list[Event]:
        """Bybit keeps these for 14 days."""
        category = "option" if market.kind == Kind.OPTIONS else "linear"
        rows = self._get("corporate-action", category=category, baseCoin=market.symbol.removesuffix(market.unit))
        return [self._event(row) for row in rows["result"]["list"]]

    @staticmethod
    def _event(row: dict) -> Event:
        what, details = HAPPENINGS[row["actionType"]], row["details"]
        amount = details["dividendAmountPerShare"] if what == Happening.DIVIDEND else details["splitFactor"]
        return Event(what=what, time=row["effectiveTime"] / 1000, done=row["status"] == "SUCCESS", amount=float(amount),
                     currency=as_written(details.get("dividendCurrency")))

    @staticmethod
    def _terms(market: Market, listed: dict[str, dict]) -> Terms:
        """From Bybit's help pages: "Introduction to Bybit Options" and "FAQ - PerpOptions"."""
        coin = market.symbol
        underlying = f"{coin} itself, at Bybit's index price"
        if not market.asset.startswith("crypto:"):
            underlying = f"Bybit's {coin}USDT perpetual. These are options on the perp, not on the real thing."
        sizes = [float(row["lotSizeFilter"]["minOrderQty"]) for row in listed.values()]
        return Terms(underlying=underlying, contract_size=1.0, smallest_trade=min(sizes, default=1.0),
                     quoted_in=market.unit, exercise="Only at expiry, and automatic",
                     pays=f"Cash in {market.unit}. Nothing is delivered.",
                     settles_on=f"The average of Bybit's {coin} index over the 30 minutes before expiry")

    @staticmethod
    def _option(row: dict, about: dict) -> Option:
        return Option(market=f"bybit:{row['symbol']}", side=Side(about["optionsType"].lower()),
                      strike=float(row["symbol"].split("-")[2]), expiry=int(about["deliveryTime"]) / 1000,
                      forward=float(row["underlyingPrice"]), bid=offered(row["bid1Price"]), ask=offered(row["ask1Price"]),
                      bid_size=offered(row["bid1Size"]), ask_size=offered(row["ask1Size"]), mark=number(row["markPrice"]),
                      iv=offered(row["markIv"]), bid_iv=offered(row["bid1Iv"]), ask_iv=offered(row["ask1Iv"]),
                      delta=number(row["delta"]), gamma=number(row["gamma"]), vega_per_iv_point=number(row["vega"]),
                      theta_per_day=number(row["theta"]), open_interest=number(row["openInterest"]),
                      volume_24h=number(row["volume24h"]))


def offered(value: str) -> float | None:
    """Bybit writes 0 when nobody is bidding or offering."""
    return number(value) or None
