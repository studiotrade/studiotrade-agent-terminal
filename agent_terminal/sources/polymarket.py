"""Polymarket: what people pay for a yes on where a price will go, or on what the Fed will do.

Only its public list is read. Orders are placed at a different address, which isn't in this code.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import unquote

from ..hours import NEW_YORK
from ..model import Line, Market, PaysOn, Question, as_written, from_iso, number
from ..names import asset_name
from . import base

API = "https://gamma-api.polymarket.com/events/keyset?closed=false&limit=200&tag_slug="
TOUCHES, SETTLES, RATES = "hit-price", "multi-strikes", "fed-rates"
COIN = re.compile(r"/([A-Z0-9]+?)[_/]?USD[TC]$")
UP, DOWN = re.compile(r"↑|\breach\b|\(HIGH\)|How high"), re.compile(r"↓|\bdip\b|\(LOW\)|How low")
FROM_CREATION = re.compile(r"creation of this market|market('s)? creation", re.I)


class Source(base.Source):
    name = "polymarket"
    about = "Odds on prices and Fed decisions. No account needed. It restricts people in some countries, such as the US."

    def questions(self, asset: str, markets: list[Market]) -> list[Question]:
        rates = asset.startswith(("rate:", "yield:"))
        with ThreadPoolExecutor(2) as pool:
            found = pool.map(self._events, (RATES,) if rates else (TOUCHES, SETTLES))
        return [question for events in found for event in events if _asset(event) == asset for question in _questions(event)]

    def _events(self, tag: str) -> list[dict]:
        found, page = [], self.fetch(API + tag)
        while True:
            found += [{**event, "tag": tag, "markets": [
                market for market in event["markets"] if not market["closed"] and market.get("acceptingOrders")]}
                for event in page["events"]]
            if not page.get("next_cursor"):
                return [event for event in found if event["markets"]]
            page = self.fetch(f"{API}{tag}&after_cursor={page['next_cursor']}")


def _decided_by(event: dict) -> str:
    """Where it looks the price up. Some events only say so in the rules."""
    first = event["markets"][0]
    found = event.get("resolutionSource") or first.get("resolutionSource") or first["description"]
    page = re.search(r"//(?:www\.)?(\S+)", found)
    return unquote(page[1]).rstrip("/.") if page else ""


def _asset(event: dict) -> str | None:
    """The page that decides it names the asset more reliably than the title does."""
    title, page = event["title"], _decided_by(event)
    years = re.search(r"(\d+)-year Treasury yield", title)
    ticker = re.search(r"\(([A-Z]+)\)", title)
    if years:
        return f"yield:US{years[1]}Y"
    if title.startswith("Fed Decision in"):
        return "rate:FED"
    if share := re.search(r"Equity\.US\.([A-Z.]+)/USD$", page):
        return f"stock:{share[1]}"
    if metal := re.search(r"Metal\.([A-Z]+)/USD$", page):
        return asset_name("commodity", metal[1])
    if page.endswith("FX.USDXY"):
        return "index:DXY"
    if "Commodities." in page and ticker:
        return asset_name("commodity", ticker[1])
    coin = COIN.search(page.upper())
    return f"crypto:{coin[1]}" if coin else None


def _questions(event: dict) -> list[Question]:
    """When a level is hit, that market pays and a new one opens that only counts from then. Keep those apart."""
    pays_on = PaysOn.DECISION if _asset(event) == "rate:FED" else PaysOn.SETTLE if event["tag"] == SETTLES else PaysOn.TOUCH
    fresh = [market for market in event["markets"] if FROM_CREATION.search(market["description"])]
    groups = (fresh, [market for market in event["markets"] if market not in fresh])
    found = []
    for group in groups:
        lines = [line for market in group if (line := _line(event, market, pays_on, group is fresh))]
        if lines:
            found.append(Question(source="polymarket", title=as_written(event["title"]), pays_on=pays_on,
                                  ends=_end(event["endDate"]), decided_by=as_written(_decided_by(event)), lines=lines,
                                  rules=as_written(group[0]["description"]),
                                  time=max(from_iso(market["updatedAt"]) for market in group)))
    return found


def _line(event: dict, market: dict, pays_on: PaysOn, fresh: bool) -> Line | None:
    name = market.get("groupItemTitle") or ""
    words = f"{event['title']} {market['question']}"
    terms = _decision(name) if pays_on == PaysOn.DECISION else _levels(words, name, pays_on)
    if not terms:
        return None
    since = max(from_iso(market["createdAt"]), _first_day(event["title"])) if fresh and pays_on == PaysOn.TOUCH else None
    return Line(market=f"polymarket:{market['slug']}", bid=number(market.get("bestBid")) or None,
                ask=number(market.get("bestAsk")) or None, volume_24h_usd=number(market.get("volume24hr")),
                counting_since=since, **terms)


def _decision(name: str) -> dict[str, Any]:
    return {"outcome": as_written(name)} if name else {}


def _levels(words: str, name: str, pays_on: PaysOn) -> dict[str, Any]:
    """`↑ 50,000`, `<$315` or `$315-$320`. A touch that doesn't say which way is left out."""
    levels = [float(level.replace(",", "")) for level in re.findall(r"\d[\d,]*\.?\d*", name)]
    if pays_on == PaysOn.TOUCH:
        up, down = UP.search(f"{words} {name}"), DOWN.search(f"{words} {name}")
        return {"above" if up else "below": levels[0]} if len(levels) == 1 and bool(up) != bool(down) else {}
    if len(levels) == 2:
        return {"above": levels[0], "below": levels[1]}
    return {"below" if name.startswith("<") else "above": levels[0]} if len(levels) == 1 else {}


def _end(when: str) -> float:
    """It writes midnight in London when it only means the date, and those run to the end of the day in New York."""
    if not when.endswith("T00:00:00Z"):
        return from_iso(when)
    return (datetime.fromisoformat(when[:10]).replace(tzinfo=NEW_YORK) + timedelta(days=1)).timestamp()


def _first_day(title: str) -> float:
    """A market made in November about December doesn't count November."""
    found = re.search(r"(?:Week of (\w+ \d+)|in (\w+)) (\d{4})", title)
    if not found or (not found[1] and not found[2].isalpha()):
        return 0.0
    day = found[1] or f"{found[2]} 1"
    return datetime.strptime(f"{day} {found[3]}", "%B %d %Y").replace(tzinfo=NEW_YORK).timestamp()
