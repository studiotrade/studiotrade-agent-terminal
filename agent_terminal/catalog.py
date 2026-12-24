"""Knows every asset and which markets track it."""

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING

from . import feed
from .errors import NOT_THERE, TerminalError
from .model import Kind, Link, Market, iso, name_of
from .names import COINS_FIRST, KNOWN_SHARES, MARKET_WORDS, asset_name, is_called, one_option, to_search, with_a_dot
from .sources.base import Source
from .text import say

if TYPE_CHECKING:
    from .terminal import Terminal

TICKER = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")
KINDS = ("stock", "crypto", "commodity", "index", "fx", "yield", "rate", "cash", "other")
LIST_GOOD_FOR_SECONDS = 6 * 3600
LOOK_AGAIN_SECONDS = 600
LOOK_AGAIN_AFTER_A_PROBLEM_SECONDS = 60
ASK_ABOUT_A_SHARE_AGAIN_SECONDS = 86400


@dataclass
class Listed:
    """One source's markets, and why they may be old or not there. Each has its own lock, so none waits for another."""

    markets: list[Market] = field(default_factory=list)
    problem: str = ""
    until: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)


class Catalog:
    def __init__(self, terminal: "Terminal") -> None:
        self.terminal = terminal
        self._listed: dict[str, Listed] = {}

    @property
    def problems(self) -> list[dict]:
        """Only for the sources that have been asked, and only until it's time to ask them again."""
        return [{"source": name, "problem": listed.problem} for name, listed in sorted(self._listed.items())
                if listed.problem and self.terminal.now() < listed.until]

    def markets(self) -> list[Market]:
        """Every market from every source."""
        return self._markets_from(list(self.terminal.sources.values()))

    def markets_for_usdt(self, usual: bool) -> list[Market]:
        """Every market from the sources that say they trade USDT for dollars, or from the rest."""
        return self._markets_from([source for source in self.terminal.sources.values()
                                   if source.trades_usdt_for_dollars == usual])

    def listed_on(self, name: str) -> dict[str, Market]:
        """One source's own list, by id. If it can't be had, `problems` says so."""
        return {market.id: market for market in self._markets_on(self.terminal.sources[name])}

    def _markets_from(self, sources: list[Source]) -> list[Market]:
        """Asked all at once, and not in a pool, because Python waits for a pool before a program can end."""
        usable = [source for source in sources if not source.problem()]
        lists: dict[str, list[Market] | BaseException] = {}

        def one(source: Source) -> None:
            try:
                lists[source.name] = self._markets_on(source)
            except BaseException as error:
                lists[source.name] = error

        threads = [threading.Thread(target=one, args=(source,), daemon=True) for source in usable]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        markets = []
        for source in usable:
            listed = lists[source.name]
            if isinstance(listed, BaseException):
                raise listed
            markets += listed
        return markets

    def _markets_on(self, source: Source) -> list[Market]:
        """Each source's list is saved, so looking again is cheap."""
        listed = self._listed.setdefault(source.name, Listed())
        with listed.lock:
            if self.terminal.now() >= listed.until:
                listed.markets, listed.problem = self._list_markets(source)
                listed.until = self.terminal.now() + (
                    LOOK_AGAIN_AFTER_A_PROBLEM_SECONDS if listed.problem else LOOK_AGAIN_SECONDS)
            return listed.markets

    def _list_markets(self, source: Source) -> tuple[list[Market], str]:
        key, problem = _key("markets", source.name), ""
        saved = self.terminal.store.load(key, LIST_GOOD_FOR_SECONDS, self.terminal.now())
        if saved is None:
            listed = feed.attempt(partial(feed.listed, self.terminal, source.name))
            if isinstance(listed, Exception):
                saved = self.terminal.store.load(key) or []
                when = iso(self.terminal.store.saved_at(key))
                age = f"using its list from {when}" if saved else "none of its markets are included"
                problem = f"{say(listed).rstrip('.')}. So {age}."
            else:
                saved = listed
                self.terminal.store.save(key, saved, self.terminal.now())
        markets = [Market(**row) for row in saved]
        kept_for_shares = [market.id for market in markets if self._is_a_share_elsewhere(market.id, source)]
        if kept_for_shares:
            markets = [market for market in markets if market.id not in kept_for_shares]
            problem = (f"{problem} These can't be used, because their names are kept for another source's shares: "
                       f"{', '.join(kept_for_shares)}. Start them with {source.name}: instead.").strip()
        return markets, problem

    def _is_a_share_elsewhere(self, name: str, source: Source) -> bool:
        """A source of shares takes any name that starts with its own for a share, so nobody else can use one."""
        prefix, _, ticker = name.strip().upper().partition(":")
        owner = self._source_called(prefix)
        return owner is not None and owner is not source and _share(owner, ticker) is not None

    def _source_called(self, name: str) -> Source | None:
        return next((source for source in self.terminal.sources.values() if source.name.lower() == name.lower()), None)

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

    def resolve(self, target: str, options: bool = False) -> tuple[str, list[Market], list[dict]]:
        """The asset, either everywhere it has a price or everywhere it has options, and what we're unsure of."""
        asset, markets, unsure = self._resolve(target)
        wanted = [market for market in markets if (market.kind == Kind.OPTIONS) == options]
        if wanted:
            return asset, wanted, unsure
        if options:
            raise TerminalError("no_options", f"No connected source has options on {asset}. These have them.",
                                choices=sorted({m.asset for m in self.markets() if m.kind == Kind.OPTIONS}))
        raise TerminalError("use_options", f"{target} is a set of options. Use the options command for it.")

    def _resolve(self, target: str) -> tuple[str, list[Market], list[dict]]:
        """One asset and its markets, or just one market if that's what was named.

        Some sources, such as Alpaca, don't publish a list, so they're asked by name. A market whose venue doesn't say
        what it is can't make a plain ticker unclear, though find still shows it.
        """
        target = with_a_dot(target)
        named = self.market(target)
        if named:
            return named.asset, [named], []
        if option := one_option(target):
            coin, expiry, strike = option
            raise TerminalError("use_options", f"{target} is a single option. See it with: options {coin} --expiry {expiry} "
                                f"--around {strike}")
        found = self.search(target)
        called = [name for name in found if self._is_called(name, target)]
        called = [name for name in called if not name.startswith("other:")] or called
        share = None if called else self._unlisted(target)
        if share:
            return share.asset, [share], []
        if not found:
            incomplete = ", ".join(problem["source"] for problem in self.problems)
            maybe = f". It may still exist, because we don't have the full list from: {incomplete}" if incomplete else ""
            for name, why in self._needs_a_key(target).items():
                maybe += f". {name} might have it. {why}"
            raise TerminalError("not_found", f"No market found for {target!r}{maybe}", problems=self.terminal.problems())
        namesake, unsure = self._namesake(target, called)
        if len(called) == 1 and not namesake:
            return called[0], self._linked(called[0]), unsure
        why = "could be more than one thing" if called else "isn't the name of anything here, but these mention it"
        raise TerminalError("which_one", f"{target!r} {why}. If you meant one of them, ask again with its asset.",
                            choices=[self._describe(name, self.assets()[name]) for name in (called or found)[:12]]
                            + [self._describe(*share) for share in namesake.items()],
                            **({"missing": unsure} if unsure else {}))

    def _namesake(self, target: str, called: list[str]) -> tuple[dict[str, list[Market]], list[dict]]:
        """A US share with the ticker that was typed, when a coin was found and no share, or a note about it.

        The biggest coins are what people mean by their tickers, even though some share one with a fund. The name of a
        market, such as FUSDT, isn't a ticker. CL means oil to nearly everyone, so its share only gets a note.
        """
        ticker = target.strip().upper()
        if ticker in KNOWN_SHARES and called == [asset_name("commodity", ticker)]:
            return {}, [{"what": f"whether you meant {KNOWN_SHARES[ticker]}, the US share called {ticker}",
                         "why": f"This is {called[0]}. If you meant the share, ask for stock:{ticker}."}]
        asset, coins = f"stock:{ticker}", [name.partition(":")[2] for name in called if name.startswith("crypto:")]
        symbols = {market.symbol.upper() for name in called for market in self.assets()[name]}
        if not coins or asset in called or COINS_FIRST & {*coins} or not TICKER.fullmatch(ticker) or (
                ticker in symbols and ticker not in coins):
            return {}, []
        shares = [share for source in self.terminal.sources.values()
                  if not source.problem() and (share := _share(source, ticker))]
        checked = self._exists(asset) if shares else None
        shares = [replace(share, link=Link.CONFIRMED) if share.source == checked else share for share in shares]
        exists = ticker in KNOWN_SHARES or checked
        if exists is None:
            return {}, [{"what": f"whether {ticker} is also a US share",
                         "why": f"This is {' or '.join(called)}. If you meant a share, ask for {asset}."}]
        return {asset: shares} if exists else {}, []

    def _exists(self, asset: str) -> str | None:
        """The source that has a price for a share. Empty if none does, or None if we can't tell, asked again in a minute."""
        now, store = self.terminal.now(), self.terminal.store
        saved = store.load(f"exists:{asset}", ASK_ABOUT_A_SHARE_AGAIN_SECONDS, now)
        if saved is None and not store.load(f"unanswered:{asset}", LOOK_AGAIN_AFTER_A_PROBLEM_SECONDS, now):
            try:
                share = self._unlisted(asset)
                saved = share.source if share else ""
                store.save(f"exists:{asset}", saved, now)
            except Exception:
                store.save(f"unanswered:{asset}", True, now)
        return saved

    def _needs_a_key(self, target: str) -> dict[str, str]:
        """Sources that might know this share if they had a key, and what each one needs."""
        ticker = target.strip().upper().removeprefix("STOCK:")
        return {source.name: problem for source in self.terminal.sources.values()
                if TICKER.fullmatch(ticker) and (problem := source.problem()) and _share(source, ticker)}

    def market(self, target: str) -> Market | None:
        """The one market with this id, such as bybit:TSLAUSDT, or alpaca:HYG from a source that has no list."""
        name, _, symbol = target.strip().partition(":")
        source = self._source_called(name)
        if not symbol:
            return None
        listed = self._markets_on(source) if source and not source.problem() else []
        own = _named(target, listed) or (_share(source, symbol.upper()) if source else None)
        return own or _named(target, self.markets())

    def _unlisted(self, target: str) -> Market | None:
        """A share nobody lists here but a source knows. It has to have a price, so a typo doesn't pass for a share.

        If one source fails, the others are still asked. It's only raised if none of them has the share.
        """
        ticker = target.strip().upper()
        if ticker in MARKET_WORDS or not TICKER.fullmatch(ticker := ticker.removeprefix("STOCK:")):
            return None
        problems = []
        for source in self.terminal.sources.values():
            share = None if source.problem() else _share(source, ticker)
            try:
                if share and (confirmed := self._with_a_price(share)):
                    return confirmed
            except TerminalError as error:
                problems.append(error)
        if problems:
            raise problems[0]
        return None

    def _with_a_price(self, share: Market) -> Market | None:
        try:
            if feed.quote(self.terminal, share).price:
                return replace(share, link=Link.CONFIRMED)
        except TerminalError as error:
            if error.code not in NOT_THERE:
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
                real = None if source.problem() else _share_on(source, asset, region, name)
                if real:
                    markets.append(real)
        return markets

    def _confirm(self, market: Market) -> Market:
        """Saves only what the venue told us. The rest, such as a token's multiplier, always comes from its list."""
        if market.link != Link.TICKER_ONLY:
            return market
        key, before = _key("learned", market.id), market.as_dict()
        saved = self.terminal.store.load(key, 7 * 86400, self.terminal.now())
        if saved is not None:
            return replace(market, **saved)
        confirmed = feed.attempt(partial(feed.confirm, self.terminal, market))
        if isinstance(confirmed, Exception):
            return market
        learned = {name: value for name, value in confirmed.as_dict().items() if value != before[name]}
        self.terminal.store.save(key, learned, self.terminal.now())
        return confirmed

    @staticmethod
    def _describe(asset: str, markets: list[Market]) -> dict:
        kind, _, ticker = asset.partition(":")
        name = name_of(markets) or (KNOWN_SHARES.get(ticker) if kind == "stock" else None)
        return {"asset": asset, **({"name": name} if name else {}), "markets": len(markets),
                **({"example": markets[0].id} if markets else {})}

    def find(self, text: str) -> dict:
        """The asset and every market it trades on."""
        query, text = text, with_a_dot(text)
        only, untold = self.market(text), []
        if only and only.link == Link.UNCHECKED and not self.terminal.sources[only.source].problem():
            priced = feed.attempt(partial(self._with_a_price, only))
            if isinstance(priced, Exception):
                untold = [{"what": f"whether {text} exists", "why": say(priced)}]
            else:
                only = priced
        found = [] if only else self.search(text)
        called = [asset for asset in found if self._is_called(asset, text)]
        only = only or (None if called else self._unlisted(text))
        namesake, unsure = self._namesake(text, called)
        groups = [(only.asset, [only])] if only else [
            (asset, self._linked(asset) if len(found) <= 3 else self.assets()[asset]) for asset in found[:8]]
        groups += namesake.items()
        unsure += untold
        if not groups:
            unsure += [{"what": f"{text} on {name}", "why": why} for name, why in self._needs_a_key(text).items()]
        results = []
        for asset, markets in groups:
            results.append({**self._describe(asset, markets), "markets": [
                {"market": m.id, "kind": m.kind, "unit": m.unit, "link": m.link,
                 **({"units": m.units} if m.units != 1 else {})} for m in markets]})
        more = {"more": len(found) - 8} if len(found) > 8 and not only else {}
        warnings = [f"Nothing here is called {text!r}. These only mention it."] if found and not called and not only else []
        return self.terminal.answer({"query": query, "found": results, **more}, warnings, unsure)


def _share(source: Source, ticker: str) -> Market | None:
    """The US share with this ticker, from a source that has no list. It may not exist."""
    return _share_on(source, f"stock:{ticker}", "US", "")


def _share_on(source: Source, asset: str, region: str, name: str) -> Market | None:
    """Named after the source and the ticker, so asking for it by name comes back to the same share."""
    share = source.market_for(asset, region, name)
    return share and replace(share, id=f"{source.name}:{asset.partition(':')[2]}")


def _named(target: str, markets: list[Market]) -> Market | None:
    return next((market for market in markets if market.id.upper() == target.strip().upper()), None)


def _matches(words: list[str], text: str) -> bool:
    """Each word starts some word of the text."""
    return bool(words) and all(any(have.startswith(word) for have in to_search(text)) for word in words)


def _key(what: str, name: str) -> str:
    """Includes the version and what a market can be, so an update never reads anything saved in an older shape or sense."""
    from . import __version__
    return f"{what}:{name}:{__version__}:{'-'.join([*Market.__dataclass_fields__, *Kind])}"
