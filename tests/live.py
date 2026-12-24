"""Compare the terminal with the real exchanges. It needs the internet and takes less than a minute.

Run `python3 -m tests.live` after changing a source. It catches what the other tests can't: an exchange that changed.
"""

import math
import statistics
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from typing import Any

from agent_terminal import feed
from agent_terminal.greeks import greeks, price
from agent_terminal.hours import us_session
from agent_terminal.model import Chain, Happening, Kind, Market, Option, Side, Unit, from_iso, iso
from agent_terminal.names import ONLY_ODDS
from agent_terminal.sources import bybit, deribit, hyperliquid, load_sources
from agent_terminal.sources.base import Source
from agent_terminal.store import Store
from agent_terminal.terminal import Terminal, load_config

FRESH_SECONDS = 60
ROUNDING_PCT = 0.002
MOVES_BETWEEN_UPDATES_PCT = 0.048
PUBLISHED_WITHIN_PCT = 0.3
LOOKS, SECONDS_BETWEEN_LOOKS = 4, 3
GREEKS_WITHIN = 0.02
TOO_SMALL_TO_COMPARE = {"delta": 0.005, "vega_per_iv_point": 0.00002, "theta_per_day": 0.00002}
DERIBIT_LOOKUPS = 2
DAY, HOUR, HALF_HOUR = 86400, 3600, 1800
SETTLEMENT_WITHIN_PCT = 0.03
SETTLED = {"bybit:options/BTC", "bybit:options/ETH", "bybit:options/TSLA", "bybit:options/NVDA",
           "deribit:options/BTC", "deribit:options/ETH", "deribit:options/SOL_USDC"}
YIELDS = {f"treasury:{length}": f"hyperliquid:para:{length}" for length in ("2Y", "10Y", "30Y")}
OVERNIGHT = {"nyfed:TARGET", "nyfed:EFFR", "nyfed:SOFR", "nyfed:RRP"}
CENTRAL_BANKS = {"bis:JP", "bis:XM", "bis:GB", "bis:CN"}
HALF_THE_FEDS_RANGE = 0.125
SHARES = ("SPY", "QQQ", "NVDA")
SHARE_FRESH_SECONDS, SHARE_WITHIN_PCT, WHOLE_MARKET_VOLUME = 1800, 5, 5_000_000
BORROWING = {"bybit:borrow/USDT", "bybit:borrow/BTC"}
POINTS_APART = 0.5
VOLATILITY = {"deribit:BTC-DVOL": "deribit:options/BTC", "deribit:ETH-DVOL": "deribit:options/ETH"}
VOLATILITY_POINTS_APART = 10
ODDS = ("hyperliquid", "kalshi", "polymarket")
ODDS_APART = 0.15
OTHERS_LIST_HERE = "xyz"
SMALLEST_MARKETS = 6
BITCOIN = {"bybit:BTCUSDT", "bybit:spot/BTCUSDT", "hyperliquid:BTC", "hyperliquid:spot/UBTC", "coinbase:BTC-USD",
           "deribit:BTC-PERPETUAL", "deribit:BTC_USDC"}


def prices(terminal: Terminal, market: Market) -> Iterator[str]:
    quote = feed.quote(terminal, market)
    if not quote.bid or not quote.ask or quote.bid > quote.ask:
        yield f"bid {quote.bid} and ask {quote.ask} don't make sense"
    if quote.time is None or abs(terminal.now() - quote.time) > FRESH_SECONDS:
        yield f"the price is old: it's from {iso(quote.time)}"
    candles = feed.candles(terminal, market, "1h", 5)
    if [candle.time for candle in candles] != sorted({candle.time for candle in candles}) or len(candles) != 5:
        yield "the last five hours of prices aren't all there, oldest first"
    book = feed.book(terminal, market)
    if book.bids != sorted(book.bids, reverse=True) or book.asks != sorted(book.asks):
        yield "the order book isn't sorted from the best price"


def yields(terminal: Terminal, market: Market) -> Iterator[str]:
    """The Treasury skips weekends and holidays, so its newest figure can be five days old."""
    quote, days = feed.quote(terminal, market), feed.candles(terminal, market, "1d", 300)
    if quote.time is None or not 0 <= terminal.now() - quote.time < 5 * DAY:
        yield f"the newest yield is from {iso(quote.time)}"
    if [day.time for day in days] != sorted({day.time for day in days}) or len(days) != 300 or days[-1].close != quote.last:
        yield "the last 300 days aren't all there, oldest first"
    other = next((m for m in terminal.catalog.markets() if m.id == YIELDS[market.id]), None)
    traded = feed.quote(terminal, other).price if other else None
    if other and other.asset != market.asset:
        yield f"{other.id} is filed under {other.asset}, so the two aren't compared"
    if traded and quote.last and abs(traded - quote.last) > POINTS_APART:
        yield f"it says {quote.last} and {YIELDS[market.id]} trades at {traded}"


def overnight(terminal: Terminal, market: Market) -> Iterator[str]:
    """The Fed's figures against each other: loans should cost about what the Fed is aiming for."""
    quote, days = feed.quote(terminal, market), feed.candles(terminal, market, "1d", 300)
    if quote.time is None or not 0 <= terminal.now() - quote.time < 6 * DAY:
        yield f"the newest figure is from {iso(quote.time)}"
    if [day.time for day in days] != sorted({day.time for day in days}) or len(days) != 300 or days[-1].close != quote.last:
        yield "the last 300 days aren't all there, oldest first"
    target = feed.quote(terminal, next(m for m in terminal.catalog.markets() if m.id == "nyfed:TARGET")).last
    if market.unit == Unit.PERCENT and abs((quote.last or 0) - (target or 0)) > POINTS_APART:
        yield f"it says {quote.last}, and the Fed's target is {target}"


def central_banks(terminal: Terminal, market: Market) -> Iterator[str]:
    quote, days = feed.quote(terminal, market), feed.candles(terminal, market, "1d", 300)
    if quote.time is None or terminal.now() - quote.time > 30 * DAY:
        yield f"the newest figure is from {iso(quote.time)}"
    if [day.time for day in days] != sorted({day.time for day in days}) or len(days) != 300 or days[-1].close != quote.last:
        yield "the last 300 days aren't all there, oldest first"


def same_target(terminal: Terminal, market: Market) -> Iterator[str]:
    """The BIS has the middle of the Fed's range, so check it against the New York Fed's top of it, day by day."""
    middle = {day.time: day.close
              for day in feed.candles(terminal, replace(market, id="bis:US", source="bis"), "1d", 100)}
    both = [(day.close, middle[day.time]) for day in feed.candles(terminal, market, "1d", 100) if day.time in middle]
    if len(both) < 50 or any(abs(ours - theirs - HALF_THE_FEDS_RANGE) > 0.001 for ours, theirs in both):
        yield f"the BIS and the New York Fed disagree about the Fed's target on some of {len(both)} days"


def borrowing(terminal: Terminal, market: Market) -> Iterator[str]:
    quote = feed.quote(terminal, market)
    if quote.time is None or abs(terminal.now() - quote.time) > FRESH_SECONDS or not 0 < (quote.price or 0) < 100:
        yield f"it says {quote.price}% a year, from {iso(quote.time)}"


def funding(terminal: Terminal, market: Market) -> Iterator[str]:
    """It takes several questions to get this many, so look for holes and repeats where the answers join."""
    times = [rate.time for rate in feed.rates(terminal, market, 1000)]
    gaps = {round((later - earlier) / HOUR, 2) for earlier, later in pairwise(times)}
    if len(times) != 1000 or len(gaps) != 1 or terminal.now() - times[-1] > 9 * HOUR:
        yield f"{len(times)} rates, {sorted(gaps)} hours apart, the last at {iso(times[-1]) if times else None}"


def shares(terminal: Terminal, market: Market) -> Iterator[str]:
    """A quiet share can stop trading before 8 pm in New York, so after hours it only has to be from today's session."""
    quote, days = feed.quote(terminal, market), feed.candles(terminal, market, "1d", 300)
    session = us_session(terminal.now())
    oldest = (terminal.now() if session["open"] else from_iso(session["closed"])) - SHARE_FRESH_SECONDS
    if quote.time is None or quote.time < oldest:
        yield f"the last trade is from {iso(quote.time)}"
    if [day.time for day in days] != sorted({day.time for day in days}) or len(days) != 300:
        yield "the last 300 days aren't all there, oldest first"
    if min(day.volume or 0 for day in days) < WHOLE_MARKET_VOLUME:
        yield f"{market.symbol} traded too little on some days for this to be the whole market"
    perp = next(m for m in terminal.catalog.markets() if m.id == f"bybit:{market.symbol}USDT")
    if abs((quote.price or 0) / (feed.quote(terminal, perp).price or 1) - 1) * 100 > SHARE_WITHIN_PCT:
        yield f"it says {quote.price}, which is over {SHARE_WITHIN_PCT}% from {perp.id}"


def options(terminal: Terminal, market: Market) -> Iterator[str]:
    chain = feed.chain(terminal, market)
    if not chain.options:
        yield "there are no options"
    if abs(terminal.now() - chain.time) > FRESH_SECONDS:
        yield f"the prices are {terminal.now() - chain.time:.0f} seconds old"
    _, unpaired = _at_one_moment(chain)
    if unpaired:
        yield f"no strike has both a call and a put for {', '.join(unpaired)}, so those can't be checked"
    found = _misfits(terminal, market, chain)
    for _ in range(LOOKS - 1):
        if found:
            time.sleep(SECONDS_BETWEEN_LOOKS)
            found &= _misfits(terminal, market, feed.chain(terminal, market))
    for problem in sorted({problem for problem, _ in found}):
        names = sorted(name for kind, name in found if kind == problem)
        yield f"{len(names)} of {len(chain.options)} {problem}, such as {names[0]}"


def volatility(terminal: Terminal, market: Market) -> Iterator[str]:
    """It's made from options about 30 days out, so it should be close to what those say."""
    quote = feed.quote(terminal, market)
    expiries = terminal.options(VOLATILITY[market.id])["options"][0]["expiries"]
    month_out = min(expiries, key=lambda expiry: abs(expiry["days"] - 30))["atm_iv"] * 100
    if quote.last is None or abs(quote.last - month_out) > VOLATILITY_POINTS_APART:
        yield f"it says {quote.last}, and options a month out say {month_out:.1f}"
    if len(feed.candles(terminal, market, "1d", 300)) != 300:
        yield "the last 300 days aren't all there"


def odds(terminal: Terminal, market: Market) -> Iterator[str]:
    """People and option prices should roughly agree. If they don't, we've probably read a level or a date wrongly."""
    every_date = terminal.odds(market.asset)
    yield from (f"{gap['what']}: {gap['why']}" for gap in every_date["missing"])
    dates = {source: [date["by"] for date in every_date["dates"] if source in date["sources"]][-3:] for source in ODDS}
    each_date = {date: terminal.odds(market.asset, by=date) for date in sorted(set().union(*dates.values()))}
    yield from (f"{gap['what']} by {date}: {gap['why']}" for date, answer in each_date.items() for gap in answer["missing"]
                if gap["what"].startswith("odds from"))
    answers = {date: answer["questions"] for date, answer in each_date.items()}
    for source, days in dates.items():
        lines = [(date, line) for date in days for question in answers[date] if question["source"] == source
                 for line in question["lines"]]
        both = [(date, line) for date, line in lines if None not in (line["chance"], line.get("options_chance"))]
        if not both:
            yield f"none of the {len(lines)} lines from {source} could be compared with options"
        for date, line in both:
            if abs(line["chance"] - line["options_chance"]) > ODDS_APART:
                yield f"{line['market']} says {line['chance']} by {date}, and options say {line['options_chance']}"


def decisions(terminal: Terminal, market: Market) -> Iterator[str]:
    """Two outcomes with one name can't be told apart, so an agent could give the odds of the wrong one."""
    for bank in sorted(set(ONLY_ODDS.values())):
        for date in terminal.odds(bank)["dates"]:
            for question in terminal.odds(bank, by=date["by"], lines=500)["questions"]:
                names = [line["outcome"] for line in question["lines"] if "outcome" in line]
                if len(set(names)) != len(names):
                    yield f"{question['question']} on {question['source']} has two outcomes with the same name: {names}"


def counted_twice(terminal: Terminal, market: Market) -> Iterator[str]:
    """Hyperliquid doesn't say its open interest counts both sides, so add up the accounts in its smallest markets."""
    def ask(kind: str, **query: str) -> Any:
        body = {"type": kind, "dex": OTHERS_LIST_HERE, **query}
        return terminal.sources["hyperliquid"].fetch(hyperliquid.API, body=body)

    meta, numbers = ask("metaAndAssetCtxs")
    published = {asset["name"]: float(row["openInterest"]) * float(row["markPx"] or 0)
                 for asset, row in zip(meta["universe"], numbers, strict=True)}
    smallest = [name for dollars, name in sorted((dollars, name) for name, dollars in published.items())
                if dollars > 1500][:SMALLEST_MARKETS]
    with ThreadPoolExecutor(6) as pool:
        accounts = {user for trades in pool.map(lambda name: ask("recentTrades", coin=name), smallest)
                    for trade in trades for user in trade["users"]}
        held = [row["position"] for state in pool.map(lambda user: ask("clearinghouseState", user=user), accounts)
                for row in state["assetPositions"]]
    shares = [sum(float(row["positionValue"]) for row in held if row["coin"] == name and (float(row["szi"]) > 0) == buyers)
              / published[name] for name in smallest for buyers in (True, False)]
    if max(shares) > 0.51:
        yield (f"one side holds {max(shares):.0%} of the open interest, so it can't count both sides any more. "
               "Stop halving it in sources/hyperliquid.py")
    elif max(shares) < 0.25:
        yield f"only found {max(shares):.0%} of any market's open interest, which is too little to tell"


def settlements(terminal: Terminal, market: Market) -> Iterator[str]:
    """The APIs don't say how options settle, but they do say what they settled at. Check that against the rule."""
    past = _bybit_settlements if market.source == "bybit" else _deribit_settlements
    misses = [abs(settled / statistics.fmean(index) - 1) * 100 for settled, index in past(terminal, market) if index]
    if not misses:
        yield "there are no past settlements to check"
    elif statistics.median(misses) > SETTLEMENT_WITHIN_PCT:
        yield (f"it settled {statistics.median(misses):.3f}% away from the last half hour's average. The rule may have "
               f"changed, so read the exchange's page and fix settles_on in sources/{market.source}.py")


def _bybit_settlements(terminal: Terminal, market: Market) -> Iterator[tuple[float, list[float]]]:
    """The last five. Bybit only gives the day, so coins are taken at 08:00 UTC and shares at that day's US close."""
    def ask(path: str) -> list:
        return terminal.sources["bybit"].fetch(f"{bybit.API}{path}")["result"]["list"]

    for row in ask(f"new-delivery-price?category=option&baseCoin={market.symbol}")[:5]:
        day = int(row["deliveryTime"]) / 1000
        end = day + 8 * 3600 if market.asset.startswith("crypto:") else from_iso(us_session(day + DAY - 1)["closed"])
        minutes = ask(f"index-price-kline?category=linear&symbol={market.symbol}USDT&interval=1"
                      f"&start={(end - HALF_HOUR) * 1000:.0f}&end={end * 1000 - 1:.0f}")
        yield float(row["deliveryPrice"]), [(float(minute[1]) + float(minute[4])) / 2 for minute in minutes]


def _deribit_settlements(terminal: Terminal, market: Market) -> Iterator[tuple[float, list[float]]]:
    """Its minute-by-minute index only goes back two days."""
    def ask(path: str) -> Any:
        return terminal.sources["deribit"].fetch(f"{deribit.API}{path}")["result"]

    index = ask(f"index_chart_data?range=2d&index_name={deribit.index_name(market)}")
    for row in ask(f"delivery_prices?count=2&index_name={deribit.index_name(market)}")["data"]:
        end = from_iso(row["date"] + "T08:00:00Z")
        if index[0][0] / 1000 <= end - HALF_HOUR:
            yield row["delivery_price"], [value for time, value in index if end - HALF_HOUR <= time / 1000 <= end]


def splits(terminal: Terminal, market: Market) -> Iterator[str]:
    """`history` has no warning about splits because Bybit rewrites its old prices. Check that it still does."""
    events = feed.events(terminal, market)
    if not events:
        yield "the exchange lists a split or dividend here and we don't show it"
    for event in events:
        if event.done and event.what != Happening.DIVIDEND and market.kind == Kind.PERP:
            hours = feed.candles(terminal, market, "1h", 400)
            before = [hour.close for hour in hours if hour.time < event.time]
            after = [hour.open for hour in hours if hour.time >= event.time and hour.open]
            if before and after and abs(math.log(after[0] / before[-1])) > math.log(event.amount) / 2:
                yield "its price history jumps at the split, so `history` needs a warning too"


def _split_or_paying(terminal: Terminal) -> set[str]:
    def ask(category: str) -> list:
        return terminal.sources["bybit"].fetch(f"{bybit.API}corporate-action?category={category}")["result"]["list"]

    return ({f"bybit:{row['symbol']}" for row in ask("linear")}
            | {f"bybit:options/{row['baseCoin']}" for row in ask("option")})


def _misfits(terminal: Terminal, market: Market, chain: Chain) -> set[tuple[str, str]]:
    """What's wrong, and with which option.

    Look again before you believe it. A mistake is there every time, and bad timing isn't.
    """
    published = {option.market: option.forward for option in chain.options}
    level, _ = _at_one_moment(chain)
    found = {(f"are priced over {PUBLISHED_WITHIN_PCT}% away from the asset", option.market) for option in level.options
             if abs(published[option.market] / option.forward - 1) * 100 > PUBLISHED_WITHIN_PCT}
    found |= {("don't match their own volatility", option.market) for option in level.options
              if option.iv and not _adds_up(level, option)}
    for option, theirs in _venue_greeks(terminal, market, level):
        ours = greeks(option.side, option.forward, option.strike, option.expiry - level.time, option.iv or 0)
        found |= {(f"have a different {name} from the venue's", option.market)
                  for name, smallest in TOO_SMALL_TO_COMPARE.items() if abs(ours[name] - theirs[name])
                  > max(abs(theirs[name]) * GREEKS_WITHIN, smallest * (1 if name == "delta" else option.forward))}
    return found


def _at_one_moment(chain: Chain) -> tuple[Chain, list[str]]:
    """The asset's price and the options' are published at slightly different times, so comparing them misleads.

    A call and a put at one strike show the price both were worked out from. Use that, and name any expiry without a pair.
    """
    options, unpaired = [], []
    for expiry in sorted({option.expiry for option in chain.options}):
        group = [option for option in chain.options if option.expiry == expiry]
        calls, puts = ({option.strike: option for option in group if option.side == side} for side in Side)
        prices = [_priced_on(calls[strike], puts[strike]) for strike in calls.keys() & puts.keys()
                  if calls[strike].mark and puts[strike].mark]
        if prices:
            options += [replace(option, forward=statistics.median(prices)) for option in group]
        else:
            unpaired.append(iso(expiry) or "")
    return replace(chain, options=options), unpaired


def _priced_on(call: Option, put: Option) -> float:
    if call.coin_mark is not None and put.coin_mark is not None:
        return call.strike / (1 - call.coin_mark + put.coin_mark)
    return call.strike + (call.mark or 0) - (put.mark or 0)


def _adds_up(chain: Chain, option: Option) -> bool:
    """Options are repriced a moment apart. How much that shows depends on delta, so one that barely moves gets no slack."""
    about = (option.side, option.forward, option.strike, option.expiry - chain.time, option.iv or 0)
    fair, slack = price(*about), abs(greeks(*about)["delta"]) * MOVES_BETWEEN_UPDATES_PCT
    mark = (option.mark or 0) if option.coin_mark is None else option.coin_mark * option.forward
    return abs(fair - mark) / max(option.forward, option.strike) * 100 < ROUNDING_PCT + slack


def _venue_greeks(terminal: Terminal, market: Market, chain: Chain) -> Iterator[tuple[Option, dict[str, float]]]:
    """Bybit sends them with every option. Deribit answers for one option at a time, so ask about a few on bitcoin."""
    if market.source == "bybit":
        for option in chain.options:
            yield option, {name: getattr(option, name) for name in TOO_SMALL_TO_COMPARE}
    elif market.symbol == "BTC":
        nearest = {expiry: min((o for o in chain.options if o.expiry == expiry), key=lambda o: abs(o.strike - o.forward))
                   for expiry in sorted({o.expiry for o in chain.options})}
        for option in list(nearest.values())[:DERIBIT_LOOKUPS]:
            name = option.market.split(":")[1]
            answer = terminal.sources["deribit"].fetch(f"{deribit.API}order_book?depth=1&instrument_name={name}")
            theirs = answer["result"]["greeks"]
            yield option, {"delta": theirs["delta"], "vega_per_iv_point": theirs["vega"], "theta_per_day": theirs["theta"]}


def public_sources() -> dict[str, Source]:
    """This prints what it finds, so it's never given the keys to anyone's account."""
    settings = {name: {key: value for key, value in given.items() if key != "accounts"}
                for name, given in load_config().items() if isinstance(given, dict)}
    return load_sources(settings)[0]


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        terminal = Terminal(public_sources(), Store(Path(folder) / "live.db"))
        everything, changing = terminal.catalog.markets(), _split_or_paying(terminal)
        alpaca = terminal.sources["alpaca"]
        named = [] if alpaca.problem() else [alpaca.market_for(f"stock:{ticker}", "US", "") for ticker in SHARES]
        real = [market for market in named if market]
        checks: list[tuple[Callable[[Terminal, Market], Iterator[str]], Market]] = [
            *((prices, market) for market in everything if market.id in BITCOIN),
            *((funding, market) for market in everything if market.id in BITCOIN and market.kind == Kind.PERP),
            *((yields, market) for market in everything if market.id in YIELDS),
            *((overnight, market) for market in everything if market.id in OVERNIGHT),
            *((decisions, market) for market in everything if market.id == "nyfed:TARGET"),
            *((same_target, market) for market in everything if market.id == "nyfed:TARGET"),
            *((central_banks, market) for market in everything if market.id in CENTRAL_BANKS),
            *((borrowing, market) for market in everything if market.id in BORROWING),
            *((shares, market) for market in real),
            *((volatility, market) for market in everything if market.id in VOLATILITY),
            *((options, market) for market in everything if market.kind == Kind.OPTIONS),
            *((look, market) for look in (odds, counted_twice) for market in everything if market.id == "hyperliquid:BTC"),
            *((settlements, market) for market in everything if market.id in SETTLED),
            *((splits, market) for market in everything if market.id in changing)]

        def run(check: tuple[Callable[[Terminal, Market], Iterator[str]], Market]) -> list[str]:
            look, market = check
            try:
                return list(look(terminal, market))
            except Exception as error:
                return [f"{type(error).__name__}: {error}"]

        with ThreadPoolExecutor(4) as pool:
            found = list(pool.map(run, checks))
        expected = BITCOIN | SETTLED | OVERNIGHT | CENTRAL_BANKS | BORROWING | set(YIELDS) | set(VOLATILITY)
        missing = expected - {market.id for market in everything}
        for (look, market), problems in zip(checks, found, strict=True):
            name = f"{market.id} {look.__name__}"
            print("\n".join(f"WRONG  {name}: {problem}" for problem in problems) or f"ok     {name}")
        for name in sorted(missing):
            print(f"WRONG  {name}: it isn't listed any more, or its exchange can't be reached from here")
        if not real:
            print("Not checked: alpaca, which needs a key.")
        return int(bool(missing or any(found)))


if __name__ == "__main__":
    sys.exit(main())
