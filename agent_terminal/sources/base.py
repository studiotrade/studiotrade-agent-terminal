from collections.abc import Callable
from typing import Any

from ..errors import TerminalError
from ..model import Market, Quote
from ..net import fetch_json


class Source:
    """What a source has to answer. Leave out anything it can't do."""

    name = ""
    about = ""

    def __init__(self, config: dict, fetch: Callable[..., Any] = fetch_json) -> None:
        self.config = config
        self.fetch = fetch

    def problem(self) -> str | None:
        """Why this source can't be used yet, such as a missing key."""
        return None

    def markets(self) -> list[Market]:
        """Every market this source lists."""
        return []

    def market_for(self, asset: str, region: str, name: str) -> Market | None:
        """For sources that answer by ticker and don't publish a list."""
        return None

    def confirm(self, market: Market) -> Market:
        """Ask the venue what a market really tracks, when only the names match."""
        return market

    def quote(self, market: Market) -> Quote:
        raise self.unsupported("prices")

    def history(self, market: Market, interval: str, limit: int) -> list[dict]:
        """Oldest first: time, open, high, low, close, volume."""
        raise self.unsupported("price history")

    def funding(self, market: Market, limit: int) -> list[dict]:
        """Oldest first: time, rate."""
        raise self.unsupported("funding")

    def book(self, market: Market) -> dict:
        """time, bids and asks. Best price first, each as [price, size]."""
        raise self.unsupported("an order book")

    def unsupported(self, what: str, **details: Any) -> TerminalError:
        return TerminalError("not_available", f"{self.name} doesn't offer {what} for this market", **details)
