"""What a stablecoin is worth in dollars, so prices in different ones can be compared."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .model import Kind, Quote, Unit
from .text import tidy

if TYPE_CHECKING:
    from .terminal import Terminal

KEEP_SECONDS = 60


@dataclass(frozen=True)
class Dollars:
    """USDC counts as a dollar, because Coinbase swaps one for the other. USDT has its own price."""

    usdt: float | None

    def worth(self, unit: str) -> float:
        return (self.usdt or 1.0) if unit == Unit.USDT else 1.0

    def note(self, units: set[str]) -> list[str]:
        parts = []
        if Unit.USDT in units:
            parts.append(f"USDT is worth ${self.usdt:.4f} right now, and comparisons use that." if self.usdt
                         else "USDT is counted as one dollar, because no source has a price for it right now.")
        if Unit.USDC in units:
            parts.append("USDC is counted as one dollar.")
        return [" ".join(parts)] if parts else []


def dollars(terminal: "Terminal", units: set[str]) -> Dollars:
    """Uses the busiest place that trades USDT for real dollars. Only asks when something is priced in USDT."""
    if Unit.USDT not in units:
        return Dollars(None)
    saved = terminal.store.load("usdt", KEEP_SECONDS, terminal.now())
    if saved:
        return Dollars(saved)
    markets = [market for market in terminal.catalog.assets().get("crypto:USDT", [])
               if market.unit == Unit.USD and market.kind == Kind.SPOT]
    quotes = [quote for _, quote in terminal.quotes(markets) if isinstance(quote, Quote) and quote.bid and quote.ask]
    if not quotes:
        return Dollars(None)
    price = tidy(max(quotes, key=lambda quote: quote.volume_24h_usd or 0).price or 0)
    terminal.store.save("usdt", price, terminal.now())
    return Dollars(price)
