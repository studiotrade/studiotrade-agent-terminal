"""Knows every asset and which markets track it."""

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from . import feed
from .errors import TerminalError
from .model import Kind, Link, Market, iso, name_of
from .names import MARKET_WORDS, asset_name, is_called, one_option, to_search, with_a_dot
from .sources.base import Source
from .text import say

if TYPE_CHECKING:
    from .terminal import Terminal

TICKER = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")
KINDS = ("stock", "crypto", "commodity", "index", "fx", "yield", "rate", "cash", "other")
LIST_GOOD_FOR_SECONDS = 6 * 3600
LOOK_AGAIN_SECONDS = 600
LOOK_AGAIN_AFTER_A_PROBLEM_SECONDS = 60


class Catalog:
    def __init__(self, terminal: "Terminal") -> None:
        self.terminal = terminal
        self.problems: list[dict] = []
        self._markets: list[Market] = []
        self._until = 0.0
        self._lock = threading.Lock()

    def markets(self) -> list[Market]:
        """Every market from every source. Each source's list is saved, so looking again is cheap."""
        with self._lock:
            if self.terminal.now() >= self._until:
                self.problems = []
                usable = [source for source in self.terminal.sources.values() if not source.problem()]
                with ThreadPoolExecutor(8) as pool:
                    self._markets = [market for markets in pool.map(self._list_markets, usable) for market in markets]
                self._until = self.terminal.now() + (
                    LOOK_AGAIN_AFTER_A_PROBLEM_SECONDS if self.problems else LOOK_AGAIN_SECONDS)
            return self._markets

    def _list_markets(self, source: Source) -> list[Market]:
        key = _key("markets", source.name)
        saved = self.terminal.store.load(key, LIST_GOOD_FOR_SECONDS, self.terminal.now())
        if saved is None:
            try:
                saved = [market.as_dict() for market in source.markets()]
                self.terminal.store.save(key, saved, self.terminal.now())
                self.terminal.note(source.name)
            except Exception as error:
                self.terminal.note(source.name, error)
                saved = self.terminal.store.load(key) or []
                when = iso(self.terminal.store.saved_at(key))
                age = f"using its list from {when}" if saved else "none of its markets are included"
                self.problems.append({"source": source.name, "problem": f"{say(error).rstrip('.')}. So {age}."})
        return [Market(**row) for row in saved]

    def assets(self) -> dict[str, list[Market]]:
        assets: dict[str, list[Market]] = {}
        for market in self.markets():
            assets.setdefault(market.asset, []).append(market)
        return assets

    def search(self, text: str) -> list[str]:
        """Asset names that fit, best kind of match first."""
        text, assets = text.strip(), self.assets()
        upper = text.upper()
        by_id = next((name for name in assets if name.upper() == upper), None)
        if by_id:
            return [by_id]
        names = {asset_name(kind, upper) for kind in KINDS}
        found = [name for name in assets if name in names]
        if not found:
            found = [name for name, markets in assets.items() if any(m.symbol.upper() == upper for m in markets)]
        if not found:
            found = [name for name, markets in assets.items() if any(m.name.upper() == upper for m in markets)]
        if not found and len(text) > 2:
            words = to_search(upper)
            found = [name for name, markets in assets.items()
                     if any(_matches(words, f"{m.name} {m.words}") for m in markets)]
        return sorted(found, key=lambda name: -len(assets[name]))

    def resolve(self, target: str, options: bool = False) -> tuple[str, list[Market]]:
        """The asset, and either everywhere it has a price or everywhere it has options."""
        asset, markets = self._resolve(target)
        wanted = [market for market in markets if (market.kind == Kind.OPTIONS) == options]
        if wanted:
            return asset, wanted
        if options:
            raise TerminalError("no_options", f"No connected source has options on {asset}. These have them.",
                                choices=sorted({m.asset for m in self.markets() if m.kind == Kind.OPTIONS}))
        raise TerminalError("use_options", f"{target} is a set of options. Use the options command for it.")

    def _resolve(self, target: str) -> tuple[str, list[Market]]:
        """One asset and its markets, or just one market if that's what was named.

        Some sources, such as Alpaca, don't publish a list, so they're asked by name. A market whose venue doesn't say
        what it is can't make a plain ticker unclear, though find still shows it.
        """
        target = with_a_dot(target)
        named = self.market(target)
        if named:
            return named.asset, [named]
        if option := one_option(target):
            coin, expiry, strike = option
            raise TerminalError("use_options", f"{target} is a single option. See it with: options {coin} --expiry {expiry} "
                                f"--around {strike}")
        found = self.search(target)
        called = [name for name in found if self._is_called(name, target)]
        called = [name for name in called if not name.startswith("other:")] or called
        share = None if called else self._unlisted(target)
        if share:
            return share.asset, [share]
        if not found:
            silent = ", ".join(problem["source"] for problem in self.problems)
            unsure = f". It may still exist, because these didn't answer: {silent}" if silent else ""
            raise TerminalError("not_found", f"No market found for {target!r}{unsure}", problems=self.terminal.problems())
        if len(called) == 1:
            return called[0], self._linked(called[0])
        why = "could be more than one thing" if called else "isn't the name of anything here, but these mention it"
        raise TerminalError("which_one", f"{target!r} {why}. If you meant one of them, ask again with its asset.",
                            choices=[self._describe(name, self.assets()[name]) for name in (called or found)[:12]])

    def market(self, target: str) -> Market | None:
        """The one market with this id, such as bybit:TSLAUSDT, or alpaca:HYG from a source that has no list."""
        listed = next((market for market in self.markets() if market.id.upper() == target.strip().upper()), None)
        source = self.terminal.sources.get(target.split(":")[0])
        if listed or not source or ":" not in target:
            return listed
        return source.market_for(f"stock:{target.split(':', 1)[1].upper()}", "US", "")

    def _unlisted(self, target: str) -> Market | None:
        """A share nobody lists here but a source knows. It has to have a price, so a typo doesn't pass for a share."""
        ticker = target.strip().upper()
        if ticker in MARKET_WORDS or not TICKER.fullmatch(ticker := ticker.removeprefix("STOCK:")):
            return None
        for source in self.terminal.sources.values():
            share = None if source.problem() else source.market_for(f"stock:{ticker}", "US", "")
            try:
                if share and feed.quote(self.terminal, share).price:
                    return share
            except TerminalError as error:
                if error.code not in ("not_found", "no_price"):
                    raise
        return None

    def _is_called(self, asset: str, text: str) -> bool:
        """Some tokens have a name that means something else in markets, such as CORN. Ask for those in full.

        The same goes for what a coin costs to borrow, which isn't its price.
        """
        text = text.strip().upper()
        kind, ticker = asset.upper().split(":", 1)
        if text == asset.upper():
            return True
        if text in MARKET_WORDS:
            return kind != "CRYPTO" and text == ticker
        return (kind.lower() in KINDS and asset_name(kind.lower(), text).upper() == asset.upper()) or any(
            text == market.symbol.upper() or is_called(market.name, text) for market in self.assets()[asset])

    def _linked(self, asset: str) -> list[Market]:
        """All markets for an asset, checked with the venue where only the names match, plus the real share."""
        markets = [Market(**market.as_dict()) for market in self.assets()[asset]]
        if asset.startswith("stock:"):
            with ThreadPoolExecutor(8) as pool:
                markets = list(pool.map(self._confirm, markets))
            region = next((m.region for m in markets if m.region), "")
            name = name_of(markets)
            for source in self.terminal.sources.values():
                real = None if source.problem() else source.market_for(asset, region, name)
                if real:
                    markets.append(real)
        return markets

    def _confirm(self, market: Market) -> Market:
        if market.link != Link.TICKER_ONLY:
            return market
        key = _key("checked", market.id)
        saved = self.terminal.store.load(key, 7 * 86400, self.terminal.now())
        if saved:
            return Market(**saved)
        try:
            market = self.terminal.sources[market.source].confirm(market)
            self.terminal.store.save(key, market.as_dict(), self.terminal.now())
        except Exception as error:
            self.terminal.note(market.source, error)
        return market

    @staticmethod
    def _describe(asset: str, markets: list[Market]) -> dict:
        name = name_of(markets)
        return {"asset": asset, **({"name": name} if name else {}), "markets": len(markets), "example": markets[0].id}

    def find(self, text: str) -> dict:
        """The asset and every market it trades on."""
        query, text = text, with_a_dot(text)
        found = self.search(text)
        named = any(self._is_called(asset, text) for asset in found)
        only = None if named else self.market(text) or self._unlisted(text)
        groups = [(only.asset, [only])] if only else [
            (asset, self._linked(asset) if len(found) <= 3 else self.assets()[asset]) for asset in found[:8]]
        results = []
        for asset, markets in groups:
            results.append({**self._describe(asset, markets), "markets": [
                {"market": m.id, "kind": m.kind, "unit": m.unit, "link": m.link,
                 **({"units": m.units} if m.units != 1 else {})} for m in markets]})
        more = {"more": len(found) - 8} if len(found) > 8 and not only else {}
        warnings = [f"Nothing here is called {text!r}. These only mention it."] if found and not named and not only else []
        return self.terminal.answer({"query": query, "found": results, **more}, warnings)


def _matches(words: list[str], text: str) -> bool:
    """Each word starts some word of the text."""
    return bool(words) and all(any(have.startswith(word) for have in to_search(text)) for word in words)


def _key(what: str, name: str) -> str:
    """Includes what a market can be, so an update never reads anything saved in an older shape."""
    return f"{what}:{name}:{'-'.join([*Market.__dataclass_fields__, *Kind])}"
