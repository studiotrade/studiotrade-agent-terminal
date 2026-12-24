"""What the person's own accounts hold right now, and what that adds up to."""

from functools import partial
from typing import TYPE_CHECKING

from . import feed
from .errors import TerminalError
from .model import Coin, Holdings, Order, Position, iso
from .text import say, tidy

if TYPE_CHECKING:
    from .terminal import Terminal

DOLLAR_COINS = {"USD", "USDT", "USDC", "DAI", "FDUSD", "PYUSD", "RLUSD", "TUSD", "USD1", "USDE"}
FIGURES = ("worth_usd", "free_usd", "maintenance_margin_used_pct")
STOPS = ("stop_loss", "trailing_stop")
HOW_TO_ADD_ONE = {
    "steps": ["Make an API key on Bybit that's read-only. This refuses any other kind.",
              "Put it in ~/.agent-terminal/config.json, in the shape shown in looks_like. uid is the account's own number, "
              "which Bybit shows on the profile page. Any name can take the place of main.",
              "Run: chmod 600 ~/.agent-terminal/config.json"],
    "looks_like": {"bybit": {"accounts": {"main": {"key": "...", "secret": "...", "uid": "12345678"}}}}}


def portfolio(terminal: "Terminal", account: str | None) -> dict:
    """If something breaks, only the kind of error is passed on, because its words could hold an account's details."""
    try:
        return _portfolio(terminal, account)
    except TerminalError:
        raise
    except Exception as error:
        broke = type(error).__name__
    raise TerminalError("bug", f"Something broke while reading the accounts: {broke}")


def _portfolio(terminal: "Terminal", only: str | None) -> dict:
    known = feed.accounts(terminal)
    if not known:
        raise TerminalError("needs_key", "No accounts are set up. The person has to put the key in the file themselves. "
                                         "Pass these steps on, never ask for a key in chat, and don't open the file.",
                            **HOW_TO_ADD_ONE)
    if only and only not in [name for _, name in known]:
        raise TerminalError("not_found", f"There's no account called {only!r}", choices=[name for _, name in known])
    read: dict[str, Holdings] = {}
    accounts, missing, failed = [], [], False
    for venue, name in known:
        what = f"account {name} on {venue}"
        if only and name != only:
            missing.append({"what": what, "why": f"Left out, because you asked for {only}."})
            continue
        found = feed.attempt(partial(feed.holdings, terminal, venue, name))
        if isinstance(found, Exception):
            missing.append({"what": what, "why": say(found)})
            failed = True
            continue
        read[name] = found
        accounts.append(_account(venue, name, found))
        missing += [{"what": f"{part} on {name}", "why": why} for part, why in found.unread.items()]
    held = [(name, position) for name, found in read.items() for position in found.positions]
    all_options_read = not failed and all(found.all_options_read for found in read.values())
    return terminal.answer({
        "accounts": accounts,
        "positions": [_position(name, position) for name, position in held if not position.is_option],
        "options": [_position(name, position) for name, position in held if position.is_option],
        "orders": [_order(name, order) for name, found in read.items() for order in found.orders],
        "exposure": _exposure(list(read.values()), all_options_read),
        "worth_usd": None if failed else _sum([found.worth_usd for found in read.values()]),
    }, _warnings(read, failed), missing)


def _account(venue: str, name: str, found: Holdings) -> dict:
    return {"account": name, "venue": venue, "read": iso(found.time), **{key: _tidy(getattr(found, key)) for key in FIGURES},
            "coins": found.coins and [{"coin": coin.coin, "amount": _tidy(coin.amount), "worth_usd": _tidy(coin.worth_usd)}
                                      for coin in found.coins],
            "funding_coins": found.funding_coins and [{"coin": coin.coin, "amount": _tidy(coin.amount)}
                                                      for coin in found.funding_coins]}


def _position(account: str, held: Position) -> dict:
    trailing = held.trailing_stop_distance
    return {"account": account, "market": held.market, "asset": _asset(held), "size": _tidy(held.size),
            "size_in": _size_in(held), "entry": _tidy(held.entry), "mark": _tidy(held.mark),
            "worth_usd": _tidy(held.worth_usd), "profit_usd": _tidy(held.profit_usd),
            **({"delta": held.delta} if held.is_option else {"liquidation": _tidy(held.liquidation)}),
            "stop": _tidy(held.stop), "take_profit": _tidy(held.take_profit),
            **({"trailing_stop_distance": _tidy(trailing)} if trailing else {}), **_units(held)}


def _order(account: str, order: Order) -> dict:
    return {"account": account, "market": order.market, "asset": _asset(order), "side": order.side,
            "size": _tidy(order.size), "size_in": _size_in(order), "filled": _tidy(order.filled),
            "price": _tidy(order.price), "kind": order.kind,
            "trigger": _tidy(order.trigger), "trigger_type": order.trigger_type, "triggers_when": order.triggers_when,
            "only_closes": order.only_closes, "stop": _tidy(order.stop), "take_profit": _tidy(order.take_profit),
            "placed": iso(order.placed), **_units(order)}


def _asset(held: Coin | Position | Order) -> str:
    """One we can't match keeps its own name."""
    return held.asset or (held.coin if isinstance(held, Coin) else held.market)


def _size_in(held: Position | Order) -> str:
    return held.size_in or held.asset.partition(":")[2] or "contracts"


def _units(held: Position | Order) -> dict:
    return {"units": held.units} if held.units != 1 else {}


def _tidy(value: float | None) -> float | None:
    return None if value is None else tidy(value)


def _sum(values: list[float | None]) -> float | None:
    """One we don't know makes the whole sum unknown."""
    known = [value for value in values if value is not None]
    return round(sum(known), 2) if len(known) == len(values) else None


def _exposure(read: list[Holdings], all_options_read: bool) -> list[dict]:
    """Coins and positions together, biggest first. Options are named beside it, because we can't tell what they add."""
    worth: dict[str, list[float | None]] = {}
    options: dict[str, list[str]] = {}
    for found in read:
        for coin in found.coins or []:
            if coin.coin not in DOLLAR_COINS:
                worth.setdefault(_asset(coin), []).append(coin.worth_usd)
        for held in found.positions:
            if held.is_option:
                options.setdefault(_asset(held), []).append(held.market)
            else:
                worth.setdefault(_asset(held), []).append(held.worth_usd)
    rows = []
    for asset in {**worth, **options}:
        values = worth.get(asset, [])
        rows.append({"asset": asset, "long_usd": _sum([value if value is None else max(value, 0.0) for value in values]),
                     "short_usd": _sum([value if value is None else min(value, 0.0) for value in values]),
                     "net_usd": _sum(values),
                     "options_not_counted": sorted({*options.get(asset, [])}) if all_options_read else None})
    return sorted(rows, key=lambda row: -abs(row["net_usd"] or 0))


def _warnings(read: dict[str, Holdings], failed: bool) -> list[str]:
    warnings = ["worth_usd covers the Unified Trading account. The coins in funding_coins aren't in it or in exposure, "
                "because Bybit gives no dollar value for them. Earn and trading bots aren't covered at all."]
    if failed or any(found.unread for found in read.values()):
        warnings.append("Something couldn't be read, so the lists and exposure may leave things out. See missing.")
    for name, found in read.items():
        unknown = [key for key in FIGURES if getattr(found, key) is None]
        if unknown and found.coins is not None:
            warnings.append(f"Bybit left out {', '.join(unknown)} for {name}. It can do that on isolated margin.")
    return [*warnings, *_about_positions(read), *_about_stops(read), *_about_orders(read), *_about_names(read)]


def _about_positions(read: dict[str, Holdings]) -> list[str]:
    held = [(name, position) for name, found in read.items() for position in found.positions]
    levels = {_where(name, position): position.liquidation for name, position in held if not position.is_option}
    warnings = []
    if held:
        warnings.append("In positions, options and exposure, USDT and USDC are counted as one dollar.")
    if none := [where for where, level in levels.items() if level is None]:
        warnings.append(f"Bybit gives no liquidation price for {', '.join(none)}. That doesn't mean it can't be liquidated. "
                        "Watch maintenance_margin_used_pct.")
    if len(none) < len(levels):
        warnings.append("A liquidation price can be an estimate that moves with the rest of the account. Watch "
                        "maintenance_margin_used_pct too.")
    if any(position.is_option for _, position in held):
        warnings.append("Bybit doesn't say whether an option's delta is for one unit or the whole position, so it's passed "
                        "on as given and isn't in exposure.")
    return warnings


def _about_orders(read: dict[str, Holdings]) -> list[str]:
    orders = [order for found in read.values() for order in found.orders]
    warnings = []
    if any(order.size is None for order in orders):
        warnings.append("An order with a size of null is for the whole position.")
    if any(order.trigger_type == "trailing_stop" for order in orders):
        warnings.append("For a trailing stop, trigger is where it starts to trail, not where it closes.")
    return warnings


def _about_names(read: dict[str, Holdings]) -> list[str]:
    contracts: list[Position | Order] = []
    for found in read.values():
        contracts += [*found.positions, *found.orders]
    coins = [coin for found in read.values() for coin in found.coins or [] if coin.coin not in DOLLAR_COINS]
    warnings = []
    if any(_units(held) for held in contracts):
        warnings.append("Where units is shown, the venue trades in bundles of that many. Sizes and prices here are for one.")
    strangers = {_asset(held) for held in contracts if not held.asset} | {_asset(coin) for coin in coins if not coin.asset}
    if strangers:
        warnings.append("We don't know which asset these are on, so they're under their own names and may belong with "
                        f"another row: {', '.join(sorted(strangers))}.")
    return warnings


def _about_stops(read: dict[str, Holdings]) -> list[str]:
    none: list[str] = []
    unsure: list[str] = []
    for name, found in read.items():
        some_orders_unread = any(part.startswith("orders") for part in found.unread)
        for held in found.positions:
            if held.is_option or held.stop or held.trailing_stop_distance or any(_stops(o, held) for o in found.orders):
                continue
            (unsure if some_orders_unread else none).append(_where(name, held))
    warnings = []
    if none:
        warnings.append(f"No stop was found for {', '.join(none)}: none is attached, and no waiting order that only closes "
                        "it would act as one. That may be what was wanted.")
    if unsure:
        warnings.append(f"No stop is attached to {', '.join(unsure)}, and not all of its account's orders could be read, so "
                        "we don't know whether one is waiting.")
    return warnings


def _stops(order: Order, held: Position) -> bool:
    """Whether a waiting order would close a position that's losing."""
    closing, losing = ("sell", "price_falls") if held.size > 0 else ("buy", "price_rises")
    return bool(order.market == held.market and order.side == closing and order.only_closes and (
        order.trigger_type in STOPS or (order.trigger_type in ("conditional", "other") and order.triggers_when == losing)))


def _where(account: str, held: Position) -> str:
    return f"{held.market} ({account})"
