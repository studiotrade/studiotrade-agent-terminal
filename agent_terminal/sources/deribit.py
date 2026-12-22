"""Deribit: options on crypto, paid in the coin itself or in USDC. No account needed."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..greeks import greeks, volatility
from ..model import Chain, Kind, Link, Market, Option, Side, Terms, Unit
from . import base

API = "https://www.deribit.com/api/v2/public/get_"
SETTLED_IN = {"BTC": Unit.USD, "ETH": Unit.USD, "USDC": Unit.USDC}


class Source(base.Source):
    name = "deribit"
    about = "Options on crypto, paid in the coin itself or in USDC. No account needed. Its terms restrict people in the US."

    def _get(self, path: str) -> Any:
        return self.fetch(API + path)["result"]

    def markets(self) -> list[Market]:
        """BTC and BTC_USDC are two separate sets of options on bitcoin: one paid in bitcoin and one in USDC."""
        found = {}
        for row in self._get("instruments?currency=any&kind=option"):
            family = row["instrument_name"].split("-")[0]
            if row["settlement_currency"] in SETTLED_IN:
                found[family] = Market(id=f"deribit:options/{family}", source=self.name, symbol=family,
                                       asset=f"crypto:{row['base_currency']}", kind=Kind.OPTIONS,
                                       unit=SETTLED_IN[row["settlement_currency"]], link=Link.TICKER_ONLY)
        return list(found.values())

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


def index_name(market: Market) -> str:
    """BTC options follow btc_usd, and BTC_USDC options follow btc_usdc."""
    return market.symbol.lower() if "_" in market.symbol else f"{market.symbol.lower()}_usd"
