"""Deribit: options, perpetuals, futures and spot. No account needed.

Its older contracts, such as BTC-PERPETUAL, are sized in dollars and paid in the coin. The rest are sized in the asset.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..errors import TerminalError
from ..greeks import greeks, volatility
from ..model import Book, Candle, Chain, Kind, Link, Market, Option, Quote, Rate, Side, Terms, TimeFrom, Unit, number
from ..names import asset_name, split_bundle
from . import base

API = "https://www.deribit.com/api/v2/public/get_"
SETTLED_IN = {"BTC": Unit.USD, "ETH": Unit.USD, "USDC": Unit.USDC}
KINDS = {"crypto": "crypto", "equity": "stock", "equity_etf": "stock", "preipo": "stock", "commodity": "commodity",
         "crypto_index": "index"}
CANDLES = {"1m": ("1", 60), "5m": ("5", 300), "15m": ("15", 900), "1h": ("60", 3600), "1d": ("1D", 86400)}
TRADED = {"future": Kind.FUTURE, "spot": Kind.SPOT}
VOLATILITY = {"BTC": "bitcoin", "ETH": "ether"}
VOLATILITY_CANDLES = {"1m": ("60", 60), "1h": ("3600", 3600), "1d": ("1D", 86400)}
HOUR, MINUTE = 3600, 60
MOST_RATES = 700


class Source(base.Source):
    name = "deribit"
    about = "Options, perpetuals, futures and spot. No account needed. Its terms restrict people in the US."

    def _get(self, path: str) -> Any:
        return self.fetch(API + path)["result"]

    def markets(self) -> list[Market]:
        """Deribit limits how often it can be asked for a list, so this gets all of them at once."""
        listed = self._get("instruments?currency=any")
        return [*(self._volatility_index(coin) for coin in VOLATILITY),
                *self._option_sets([row for row in listed if row["kind"] == "option"]),
                *(self._market(row) for row in listed if row["kind"] in TRADED and row["quote_currency"] in set(Unit)
                  and row["state"] == "open")]

    def _volatility_index(self, coin: str) -> Market:
        """What option prices say about the next 30 days, the way VIX does for US shares."""
        return Market(id=f"deribit:{coin}-DVOL", source=self.name, symbol=f"{coin}-DVOL",
                      asset=f"index:{coin}DVOL", kind=Kind.INDEX,
                      unit=Unit.PERCENT, link=Link.CONFIRMED, name=f"Deribit volatility index for {VOLATILITY[coin]}",
                      words=f"DVOL {coin}")

    def _volatility(self, market: Market, resolution: str, seconds: float) -> list[Candle]:
        now = time.time()
        rows = self._get(f"volatility_index_data?currency={market.symbol.split('-')[0]}&resolution={resolution}"
                         f"&start_timestamp={(now - seconds) * 1000:.0f}&end_timestamp={now * 1000:.0f}")["data"]
        return [Candle(time=start / 1000, open=opened, high=high, low=low, close=close)
                for start, opened, high, low, close in rows]

    def _market(self, row: dict) -> Market:
        kind = KINDS.get(row["underlying_type"], "other")
        ticker, units = split_bundle(row["base_currency"]) if kind == "crypto" else (row["base_currency"], 1.0)
        traded_as = Kind.PERP if row.get("settlement_period") == "perpetual" else TRADED[row["kind"]]
        return Market(id=f"deribit:{row['instrument_name']}", source=self.name, symbol=row["instrument_name"],
                      asset=asset_name(kind, ticker), kind=traded_as, unit=Unit(row["quote_currency"]), units=units,
                      link=Link.TICKER_ONLY)

    def _option_sets(self, listed: list[dict]) -> list[Market]:
        """BTC and BTC_USDC are two separate sets of options on bitcoin: one paid in bitcoin and one in USDC."""
        found = {}
        for row in listed:
            family = row["instrument_name"].split("-")[0]
            if row["settlement_currency"] in SETTLED_IN:
                found[family] = Market(id=f"deribit:options/{family}", source=self.name, symbol=family,
                                       asset=f"crypto:{row['base_currency']}", kind=Kind.OPTIONS,
                                       unit=SETTLED_IN[row["settlement_currency"]], link=Link.TICKER_ONLY)
        return list(found.values())

    def quote(self, market: Market) -> Quote:
        """`funding_8h` is what was paid over the last eight hours. Deribit collects it all the time, a little at a time.

        It answers about five questions a second, so this asks for every price at once.
        """
        if market.kind == Kind.INDEX:
            newest = self._volatility(market, "1", MINUTE)
            if not newest:
                raise TerminalError("no_price", f"Deribit has published nothing for {market.id} in the last minute")
            return Quote(market=market.id, time=newest[-1].time, time_from=TimeFrom.PUBLISHED, last=newest[-1].close)
        perp, kind = market.kind == Kind.PERP, "spot" if market.kind == Kind.SPOT else "future"
        listed_under = "USDC" if market.unit == Unit.USDC else market.symbol.split("-")[0].split("_")[0]
        rows = self.keep(f"{listed_under} {kind}", lambda: self._get(
            f"book_summary_by_currency?currency={listed_under}&kind={kind}"))
        row = next((row for row in rows if row["instrument_name"] == market.symbol), None)
        if not row:
            raise TerminalError("no_price", f"Deribit has no price for {market.symbol}")
        contracts, mark = number(row.get("open_interest")), number(row["mark_price"])
        worth = 1.0 if sized_in_dollars(market) else mark
        return Quote(market=market.id, time=row["creation_timestamp"] / 1000, bid=number(row["bid_price"]),
                     ask=number(row["ask_price"]), last=number(row["last"]), mark=mark,
                     funding_rate=number(row.get("funding_8h")) if perp else None, funding_hours=8.0 if perp else None,
                     volume_24h_usd=number(row.get("volume_usd")),
                     open_interest_usd=None if contracts is None or worth is None else contracts * worth).last_traded(None)

    def history(self, market: Market, interval: str, limit: int) -> list[Candle]:
        """Its days start at 08:00 UTC, except for the volatility index, where they start at midnight."""
        offered = VOLATILITY_CANDLES if market.kind == Kind.INDEX else CANDLES
        if interval not in offered:
            raise self.unsupported(f"{interval} history", intervals=list(offered))
        resolution, seconds = offered[interval]
        if market.kind == Kind.INDEX:
            return self._volatility(market, resolution, seconds * (limit + 1))[-limit:]
        now = time.time()
        rows = self._get(f"tradingview_chart_data?instrument_name={market.symbol}&resolution={resolution}"
                         f"&start_timestamp={(now - seconds * (limit + 1)) * 1000:.0f}&end_timestamp={now * 1000:.0f}")
        return [Candle(time=start / 1000, open=opened, high=high, low=low, close=close, volume=volume)
                for start, opened, high, low, close, volume in zip(
                    *(rows[name] for name in ("ticks", "open", "high", "low", "close", "volume")), strict=True)][-limit:]

    def funding(self, market: Market, limit: int) -> list[Rate]:
        if market.kind != Kind.PERP:
            raise self.unsupported("funding")

        def ask(end: float) -> list[Rate]:
            rows = self._get(f"funding_rate_history?instrument_name={market.symbol}&end_timestamp={end * 1000:.0f}"
                             f"&start_timestamp={(end - HOUR * (min(limit, MOST_RATES) + 1)) * 1000:.0f}")
            return [Rate(time=row["timestamp"] / 1000, rate=row["interest_1h"]) for row in rows]

        return self.back_through(ask, limit)

    def book(self, market: Market) -> Book:
        answer = self._get(f"order_book?depth=1000&instrument_name={market.symbol}")
        bids, asks = ([(price, size / price if sized_in_dollars(market) else size) for price, size in answer[side]]
                      for side in ("bids", "asks"))
        return Book(time=answer["timestamp"] / 1000, bids=bids, asks=asks)

    def options(self, market: Market) -> Chain:
        settled_in = "USDC" if market.unit == Unit.USDC else market.symbol
        with ThreadPoolExecutor(3) as pool:
            listing = pool.submit(self._get, f"instruments?currency={settled_in}&kind=option")
            summary = pool.submit(self._get, f"book_summary_by_currency?currency={settled_in}&kind=option")
            index = pool.submit(self._get, f"index_price?index_name={index_name(market)}")
            now = index.result()["index_price"]
            listed = {row["instrument_name"]: row for row in listing.result()
                      if row["instrument_name"].startswith(market.symbol + "-") and row["state"] == "open"}
            rows = [row for row in summary.result() if row["instrument_name"] in listed]
        return Chain(time=min((row["creation_timestamp"] for row in rows), default=0) / 1000, index=now,
                     terms=self._terms(market, settled_in, list(listed.values())),
                     options=[self._option(row, listed[row["instrument_name"]], now) for row in rows])

    @staticmethod
    def _terms(market: Market, settled_in: str, listed: list[dict]) -> Terms:
        """From Deribit's pages "Inverse Options", "Linear USDC Options" and "Change To Inverse Option Delivery Process"."""
        coin = market.asset.split(":")[1]
        coins = "" if settled_in == "USDC" else f" You buy them with {settled_in} too, and delta doesn't count those coins."
        return Terms(underlying=f"{coin} itself, at Deribit's index price",
                     contract_size=max((float(row["contract_size"]) for row in listed), default=1.0),
                     smallest_trade=min((float(row["min_trade_amount"]) for row in listed), default=1.0),
                     quoted_in=settled_in, exercise="Only at expiry, and automatic",
                     pays=f"{settled_in}, by way of a futures contract that settles straight away.{coins}",
                     settles_on=f"The average of Deribit's {coin} index over the 30 minutes before expiry")

    @staticmethod
    def _option(row: dict, about: dict, index: float) -> Option:
        """Deribit leaves the Greeks out of its full list, so they're worked out here from its own volatility.

        A price in coins costs that many coins at today's index. Its volatility comes from the forward, as Deribit does it.
        """
        in_coins = about["instrument_type"] == "reversed"
        side, forward, strike = Side(about["option_type"]), row["underlying_price"], about["strike"]
        seconds = (about["expiration_timestamp"] - row["creation_timestamp"]) / 1000
        iv = round(row["mark_iv"] / 100, 6) if row["mark_iv"] else None
        bid, ask, mark = row["bid_price"], row["ask_price"], row["mark_price"]

        def dollars(price: float | None) -> float | None:
            return price * index if in_coins and price is not None else price

        def implied(price: float | None) -> float | None:
            if price is None or seconds <= 0:
                return None
            return volatility(side, forward, strike, seconds, price * forward if in_coins else price)

        return Option(market=f"deribit:{row['instrument_name']}", side=side, strike=strike,
                      expiry=about["expiration_timestamp"] / 1000, forward=forward,
                      bid=dollars(bid), ask=dollars(ask), mark=dollars(mark),
                      coin_bid=bid if in_coins else None, coin_ask=ask if in_coins else None,
                      coin_mark=mark if in_coins else None, iv=iv, bid_iv=implied(bid), ask_iv=implied(ask),
                      open_interest=row["open_interest"], volume_24h=row["volume"],
                      **(greeks(side, forward, strike, seconds, iv) if iv and seconds > 0 else {}))


def sized_in_dollars(market: Market) -> bool:
    return market.unit == Unit.USD


def index_name(market: Market) -> str:
    """BTC options follow btc_usd, and BTC_USDC options follow btc_usdc."""
    return market.symbol.lower() if "_" in market.symbol else f"{market.symbol.lower()}_usd"
