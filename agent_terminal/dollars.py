"""What a stablecoin is worth in dollars, so prices in different ones can be compared."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .model import OLD_AFTER_SECONDS, Kind, Market, Quote, Unit
from .text import tidy

if TYPE_CHECKING:
    from .terminal import Terminal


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
    """Uses the busiest place that trades USDT for real dollars and has a recent price. Only asks when it's needed."""
    if Unit.USDT not in units:
        return Dollars(None)
    saved = terminal.store.load("usdt", OLD_AFTER_SECONDS, terminal.now())
    if saved:
        return Dollars(saved)
    quotes = _recent(terminal, terminal.catalog.markets_for_usdt()) or _recent(terminal, terminal.catalog.markets())
    if not quotes:
        return Dollars(None)
    busiest = max(quotes, key=lambda quote: quote.volume_24h_usd or 0)
    price = tidy(busiest.price or 0)
    terminal.store.save("usdt", price, min(busiest.time or 0, terminal.now()))
    return Dollars(price)


def _recent(terminal: "Terminal", markets: list[Market]) -> list[Quote]:
    places = [market for market in markets
              if market.asset == "crypto:USDT" and market.unit == Unit.USD and market.kind == Kind.SPOT]
    return [quote for _, quote in terminal.quotes(places) if isinstance(quote, Quote) and quote.bid and quote.ask
            and quote.time is not None and terminal.now() - quote.time <= OLD_AFTER_SECONDS]
