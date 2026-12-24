"""What the person's own accounts hold right now, and what that adds up to."""

from collections.abc import Collection
from functools import partial
from typing import TYPE_CHECKING

from . import feed
from .errors import TerminalError, what_broke
from .model import Coin, Holdings, Order, Position, iso
from .text import say, tidy

if TYPE_CHECKING:
    from .terminal import Terminal

DOLLAR_COINS = {"USD", "USDT", "USDC", "DAI", "FDUSD", "PYUSD", "RLUSD", "TUSD", "USD1", "USDE", "USDS", "USDG",
                "USDTB"}
OPTIONS = "positions in options"
FIGURES = ("worth_usd", "free_usd", "maintenance_margin_used_pct")
OFF_THE_MARK = {"last", "index"}
CHANGES = ("maintenance_margin_changes", "leverage_changes")
ALL_OF_IT = 1 - 1e-9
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
        broke = what_broke(error)
    raise TerminalError("bug", f"Something broke while reading the accounts: {broke}")


def _portfolio(terminal: "Terminal", only: str | None) -> dict:
    known = feed.accounts(terminal)
    if not known:
        raise TerminalError("needs_key", "No accounts are set up. The person has to put the key in the file themselves. "
                                         "Pass these steps on, never ask for a key in chat, and don't open the file.",
                            **HOW_TO_ADD_ONE)
    if only is not None and only not in [name for _, name in known]:
        raise TerminalError("not_found", f"There's no account called {only!r}", choices=[name for _, name in known])
    read: dict[str, Holdings] = {}
    accounts, missing, failed = [], [], False
    for venue, name in known:
        what = f"account {name} on {venue}"
        if only is not None and name != only:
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
    return terminal.answer({
        "accounts": accounts,
        "positions": [_position(name, position) for name, position in held if not position.is_option],
        "options": [_position(name, position) for name, position in held if position.is_option],
        "orders": [_order(name, order) for name, found in read.items() for order in found.orders],
        "exposure": _exposure(list(read.values()), failed),
        "worth_usd": None if failed else _sum([found.worth_usd for found in read.values()]),
    }, _warnings(read, failed), missing)


def _account(venue: str, name: str, found: Holdings) -> dict:
    return {"account": name, "venue": venue, "read": iso(found.time), **{key: _tidy(getattr(found, key)) for key in FIGURES},
            "coins": found.coins and [{"coin": coin.coin, "amount": _tidy(coin.amount), "worth_usd": _tidy(coin.worth_usd),
                                       **({"borrowed": _tidy(coin.borrowed)} if coin.borrowed != 0 else {}),
                                       **({} if coin.is_collateral else {"collateral": False})}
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
            **({"trailing_stop_distance": _tidy(trailing)} if trailing else {}),
            **({"can_only_shrink": True} if held.can_only_shrink else {}),
            **{name: iso(time) for name in CHANGES if (time := getattr(held, name))}, **_hedge_side(held), **_units(held)}


def _order(account: str, order: Order) -> dict:
    return {"account": account, "market": order.market, "asset": _asset(order), "side": order.side,
            "size": _tidy(order.size), "size_in": _size_in(order),
            **({"whole_position": True} if order.whole_position else {}), "filled": _tidy(order.filled),
            "price": _tidy(order.price), "kind": order.kind,
            "trigger": _tidy(order.trigger), "trigger_type": order.trigger_type, "triggers_when": order.triggers_when,
            **({"trigger_goes_by": order.trigger_goes_by, "triggered": not order.untriggered}
               if order.trigger or order.trigger_type else {}),
            "only_closes": order.only_closes, **({"may_borrow": True} if order.may_borrow else {}),
            **({"priced_by_iv": order.priced_by_iv} if order.priced_by_iv else {}),
            "stop": _tidy(order.stop), **_about_its_stop(order), "take_profit": _tidy(order.take_profit),
            **({"take_profit_limit": _tidy(order.take_profit_limit)} if order.take_profit_limit else {}),
            "placed": iso(order.placed), **_hedge_side(order), **_units(order)}


def _about_its_stop(order: Order) -> dict:
    if not order.stop:
        return {}
    return {"stop_goes_by": order.stop_goes_by, **({"stop_limit": _tidy(order.stop_limit)} if order.stop_limit else {}),
            **({} if order.stop_whole_position is None else {"stop_whole_position": order.stop_whole_position})}


def _asset(held: Coin | Position | Order) -> str:
    """One we can't match keeps its own name."""
    return held.asset or (held.coin if isinstance(held, Coin) else held.market)


def _size_in(held: Position | Order) -> str:
    unknown = "base currency" if ":spot/" in held.market else "contracts"
    return held.size_in or held.asset.partition(":")[2] or unknown


def _hedge_side(held: Position | Order) -> dict:
    return {} if held.hedge_side == "" else {"hedge_side": held.hedge_side}


def _units(held: Position | Order) -> dict:
    return {"units": held.units} if held.units != 1 else {}


def _tidy(value: float | None) -> float | None:
    return None if value is None else tidy(value)


def _sum(values: list[float | None]) -> float | None:
    """One we don't know makes the whole sum unknown."""
    known = [value for value in values if value is not None]
    return round(sum(known), 2) if len(known) == len(values) else None


def _in_exposure(read: Collection[Holdings]) -> list[Coin]:
    """A dollar coin only counts if there's a position on it, because without the coin that would look one-sided."""
    positions_on = {_asset(held) for found in read for held in found.positions}
    return [coin for found in read for coin in found.coins or [] if coin.amount != 0
            and (coin.coin not in DOLLAR_COINS or positions_on & {coin.asset, f"crypto:{coin.coin}"})]


def _exposure(read: list[Holdings], failed: bool) -> list[dict]:
    """Coins and positions together, biggest first. Options are named beside it, because we can't tell what they add.

    Net needs the balances and every position that isn't an option, because one that wasn't read could be on the other side.
    """
    unread = {part for found in read for part in found.unread}
    options_are_known = not failed and OPTIONS not in unread
    net_is_known = not failed and not any(part == "balances" or part.startswith("positions") for part in unread - {OPTIONS})
    worth: dict[str, list[float | None]] = {}
    options: dict[str, list[str]] = {}
    for coin in _in_exposure(read):
        worth.setdefault(_asset(coin), []).append(coin.worth_usd)
    for found in read:
        for held in found.positions:
            if held.is_option:
                options.setdefault(_asset(held), []).append(held.market)
            else:
                worth.setdefault(_asset(held), []).append(held.worth_usd)
    rows = []
    for asset in {**worth, **options}:
        values = worth.get(asset, [])
        rows.append({"asset": asset, "long_usd": _sum([value and max(value, 0.0) for value in values]),
                     "short_usd": _sum([value and min(value, 0.0) for value in values]),
                     "net_usd": _sum(values) if net_is_known else None,
                     "options_not_counted": sorted({*options.get(asset, [])}) if options_are_known else None})
    return sorted(rows, key=lambda row: -abs(row["net_usd"] or 0))


def _warnings(read: dict[str, Holdings], failed: bool) -> list[str]:
    warnings = ["worth_usd covers the Unified Trading account. The coins in funding_coins aren't in it or in exposure, "
                "because Bybit gives no dollar value for them. Earn and trading bots aren't covered at all."]
    if failed or any(found.unread for found in read.values()):
        warnings.append("Something couldn't be read, so the lists and exposure may leave things out. See missing. "
                        "If net_usd or options_not_counted is null, that's why.")
    for name, found in read.items():
        unknown = [key for key in FIGURES if getattr(found, key) is None]
        if unknown and found.coins is not None:
            warnings.append(f"Bybit left out {', '.join(unknown)} for {name}. It can do that on isolated margin.")
    if any(coin.borrowed for found in read.values() for coin in found.coins or []):
        warnings.append("Where borrowed is shown, it's already taken off amount.")
    return [*warnings, *_about_positions(read), *_about_stops(read), *_about_orders(read), *_about_names(read)]


def _about_positions(read: dict[str, Holdings]) -> list[str]:
    held = [(name, position) for name, found in read.items() for position in found.positions]
    levels = [(_where(name, position), position.liquidation) for name, position in held if not position.is_option]
    warnings = []
    if held:
        warnings.append("In positions, options and exposure, USDT and USDC are counted as one dollar.")
    if none := [where for where, level in levels if level is None]:
        warnings.append(f"Bybit gives no liquidation price for {', '.join(none)}. That doesn't mean it can't be liquidated. "
                        "Watch maintenance_margin_used_pct.")
    if len(none) < len(levels):
        warnings.append("A liquidation price can be an estimate that moves with the rest of the account. Watch "
                        "maintenance_margin_used_pct too.")
    if closing := [_where(name, position) for name, position in held if position.being_closed]:
        warnings.append(f"Bybit is closing {', '.join(closing)} itself. It's being liquidated, or cut down to cover "
                        "another trader's loss.")
    if shrinking := [_where(name, position) for name, position in held if position.can_only_shrink]:
        warnings.append(f"Bybit only lets {', '.join(shrinking)} get smaller, because it's lowering how big a position "
                        "can be.")
    if any(getattr(position, change) for _, position in held for change in CHANGES):
        warnings.append("At maintenance_margin_changes or leverage_changes, Bybit changes that itself, which can bring "
                        "liquidation closer.")
    if any(position.is_option for _, position in held):
        warnings.append("An option's delta is for the whole position, in units of the asset, and is negative if it gains "
                        "when the asset falls. It isn't in exposure.")
    return warnings


def _about_orders(read: dict[str, Holdings]) -> list[str]:
    orders = [order for found in read.values() for order in found.orders]
    warnings = []
    if any(order.trigger_type == "trailing_stop" for order in orders):
        warnings.append("For a trailing stop, trigger is where it starts to trail, not where it closes.")
    if any(order.only_closes is False for order in orders):
        warnings.append("An order with only_closes false could open a position, add to one or reverse it.")
    if any(order.may_borrow for order in orders):
        warnings.append("Where may_borrow is shown, the order can borrow what the account doesn't have.")
    if any((order.stop and order.stop_limit) or order.take_profit_limit for order in orders):
        warnings.append("Where stop_limit or take_profit_limit is shown, it turns into a limit order at that price when it "
                        "goes off, so it may not fill.")
    if any(order.stop and order.stop_goes_by in OFF_THE_MARK for order in orders):
        warnings.append("Where stop_goes_by is last or index, liquidation goes by the mark price, so the stop may not go "
                        "off first.")
    if any(order.stop and order.stop_whole_position is False for order in orders):
        warnings.append("Where stop_whole_position is false, that stop only covers what its own order fills.")
    if any(order.whole_position for order in orders):
        warnings.append("Where whole_position is shown, Bybit closes at most its largest order size for that market, so "
                        "part of a very big position could stay open.")
    return warnings


def _about_names(read: dict[str, Holdings]) -> list[str]:
    contracts: list[Position | Order] = []
    for found in read.values():
        contracts += [*found.positions, *found.orders]
    coins = _in_exposure(read.values())
    warnings = []
    if any(_units(held) for held in contracts):
        warnings.append("Where units is shown, the venue trades in bundles of that many. Sizes and prices here are for one.")
    if coins:
        warnings.append("A wrapped or staked coin counts as an asset of its own in exposure, apart from the coin behind it.")
    strangers = {_asset(held) for held in contracts if not held.asset} | {_asset(coin) for coin in coins if not coin.asset}
    if strangers:
        warnings.append("We don't know which asset these are on, so they're under their own names and may belong with "
                        f"another row: {', '.join(sorted(strangers))}.")
    return warnings


def _about_stops(read: dict[str, Holdings]) -> list[str]:
    none: list[str] = []
    unsure: list[str] = []
    trailing: list[str] = []
    partly: list[str] = []
    unsized: list[str] = []
    late: list[str] = []
    limits: list[str] = []
    not_by_mark: list[str] = []
    by_margin: list[str] = []
    unseen: list[str] = []
    for name, found in read.items():
        some_orders_unread = any(part.startswith("orders") for part in found.unread)
        for held in found.positions:
            if held.is_option:
                continue
            where = _where(name, held)
            closing = [order for order in found.orders if _closes(order, held)]
            stops = [order for order in closing if _stops(order, held)]
            if any(_too_late(level, held) for level in (held.stop, *(order.trigger for order in stops))):
                late.append(where)
            if any(order.kind == "limit" for order in stops):
                limits.append(where)
            if held.liquidation is not None and any(order.trigger_goes_by in OFF_THE_MARK for order in stops):
                not_by_mark.append(where)
            if held.stop and not stops:
                unseen.append(where)
            sizes = [_left(order, held) for order in stops]
            covered = sum(size or 0 for size in sizes)
            if (held.stop and not stops) or covered >= abs(held.size) * ALL_OF_IT:
                continue
            if any(order.trigger_type == "margin_rate" for order in closing):
                by_margin.append(where)
            rest = ("Some orders couldn't be read, so we don't know about the rest." if some_orders_unread else
                    "No other fixed stop covers the rest.")
            if None in sizes:
                unsized.append(where)
            elif stops:
                partly.append(f"The stops waiting for {where} only cover {covered:.15g} of {abs(held.size):.15g}, as far "
                              f"as we can tell. {rest}")
            elif some_orders_unread:
                unsure.append(where)
            elif not held.trailing_stop_distance:
                none.append(where)
            if held.trailing_stop_distance:
                trailing.append(f"{where} has a trailing stop, but we can't tell whether it has started. Until it does, "
                                "it doesn't stop a loss.")
    warnings = [*partly, *trailing]
    if unsized:
        warnings.append(f"The size of a stop waiting for {', '.join(unsized)} wasn't given, so we can't tell how much of "
                        "the position is covered.")
    if late:
        warnings.append(f"A stop for {', '.join(late)} is at or past the liquidation price, so Bybit could close it first.")
    if not_by_mark:
        warnings.append(f"A stop for {', '.join(not_by_mark)} goes by the last traded price or an index, but liquidation "
                        "goes by the mark price, so the stop may not go off first.")
    if limits:
        warnings.append(f"A stop for {', '.join(limits)} turns into a limit order when it goes off, so it may not fill.")
    if unseen:
        warnings.append(f"The stop attached to {', '.join(unseen)} isn't among the waiting orders, so we can't tell which "
                        "price sets it off, or whether it turns into a limit order that may not fill.")
    if none:
        warnings.append(f"No stop was found for {', '.join(none)}: none is attached, and no waiting order that only closes "
                        "it would act as one. That may be what was wanted.")
    if by_margin:
        warnings.append(f"An order waiting for {', '.join(by_margin)} closes it when the account's maintenance margin "
                        "reaches a chosen rate. It doesn't go by the price, so it isn't counted as a stop.")
    if unsure:
        warnings.append(f"No stop is attached to {', '.join(unsure)}, and not all of its account's orders could be read, so "
                        "we don't know whether one is waiting.")
    return warnings


def _closes(order: Order, held: Position) -> bool:
    """Whether an order is waiting to close a position. One that has gone off is only an ordinary order."""
    return bool(order.market == held.market and order.side == ("sell" if held.is_long else "buy") and order.only_closes
                and order.untriggered)


def _stops(order: Order, held: Position) -> bool:
    """Whether an order that closes a position is sure to do it when it's losing.

    One that's called a stop loss may come without a direction. One of a type we don't know never counts.
    """
    losing = "price_falls" if held.is_long else "price_rises"
    goes_off: dict[str | None, tuple] = {"stop_loss": (losing, None), "conditional": (losing,)}
    return order.triggers_when in goes_off.get(order.trigger_type, ())


def _too_late(level: float | None, held: Position) -> bool:
    """A liquidation price on the side where it gains can't be its own. It could belong to the other side of a hedge."""
    return level is not None and held.liquidation is not None and held.mark is not None and (
        level <= held.liquidation < held.mark if held.is_long else level >= held.liquidation > held.mark)


def _left(order: Order, held: Position) -> float | None:
    if order.whole_position:
        return abs(held.size)
    return None if order.size is None else order.size - (order.filled or 0)


def _where(account: str, held: Position) -> str:
    return f"{held.market} {'long' if held.is_long else 'short'} ({account})"
