"""What an account of your own holds on Bybit. It can only read, and only with a key that can only read.

Bybit's messages can hold an account number, so none of its sentences get past this file. Only numbers, the names
of coins and markets, and our own words do.
"""

import hashlib
import hmac
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar
from urllib.parse import quote as escape

from ..errors import TerminalError
from ..model import Coin, Holdings, Order, Position, number
from ..text import say
from .base import Secrets

KEY_INFO = "https://api.bybit.com/v5/user/query-api"
BALANCES = "https://api.bybit.com/v5/account/wallet-balance"
FUNDING = "https://api.bybit.com/v5/asset/transfer/query-account-coins-balance"
POSITIONS = "https://api.bybit.com/v5/position/list"
ORDERS = "https://api.bybit.com/v5/order/realtime"

GOOD_FOR_MILLISECONDS = "5000"
ROWS_ON_A_PAGE = {POSITIONS: 200, ORDERS: 50}
MOST_PAGES = 100
OPTIONS = "options"
CONTRACTS = {"USDT perps and futures": {"category": "linear", "settleCoin": "USDT"},
             "USDC perps and futures": {"category": "linear", "settleCoin": "USDC"},
             "inverse contracts": {"category": "inverse"}, OPTIONS: {"category": "option"}}
SPOT = {"spot": {"category": "spot"}}
SPOT_PAID_IN = ("USDT", "USDC", "EUR", "BTC", "ETH", "SOL")
SIGNS, SIDES = {"Buy": 1, "Sell": -1}, {"Buy": "buy", "Sell": "sell"}
KINDS = {"Limit": "limit", "Market": "market"}
TRIGGERS = {"": None, "UNKNOWN": None, "Stop": "conditional", "StopLoss": "stop_loss", "PartialStopLoss": "stop_loss",
            "TakeProfit": "take_profit", "PartialTakeProfit": "take_profit", "TrailingStop": "trailing_stop",
            "MmRateClose": "margin_rate", "tpslOrder": "take_profit_or_stop_loss",
            "BidirectionalTpslOrder": "take_profit_or_stop_loss", "OcoOrder": "one_cancels_other"}
TRIGGER_PRICES: dict[Any, str] = {"LastPrice": "last", "MarkPrice": "mark", "IndexPrice": "index"}
WHOLE_POSITION: dict[Any, bool] = {"Full": True, "Partial": False}
DIRECTIONS = {1: "price_rises", 2: "price_falls"}
HEDGE_SIDES: dict[Any, str] = {0: "", 1: "long", 2: "short"}
CLOSED_BY = {"long": "Sell", "short": "Buy"}

TOO_MANY = "Bybit got too many requests at once. Ask again in a minute."
BUSY = "Bybit had a problem of its own. Ask again in a minute."
EXPIRED = "The key has expired. Make a new read-only one."
NOT_HERE = "Bybit doesn't allow this from where you are."
TURNED_DOWN = {
    429: BUSY, 10000: BUSY, 10016: BUSY, 10006: TOO_MANY, 33004: EXPIRED, -2015: EXPIRED,
    10009: NOT_HERE, 10024: NOT_HERE,
    10002: "Bybit says the request came at the wrong time. This computer's clock may be wrong.",
    10003: "Bybit doesn't know this key. It may have been deleted, or it's for the test site.",
    10004: "Bybit says the signature is wrong, so the secret probably doesn't belong to the key.",
    10005: "The key isn't allowed to read this. Give it read access to orders, positions and the wallet.",
    10007: "Bybit couldn't tell who the key belongs to.",
    10018: "Bybit has had too many requests from this internet address. Wait ten minutes and ask again.",
    10010: "The key only works from other internet addresses. Add this computer's address to it on Bybit.",
    10028: "This isn't a Unified Trading account, and only those can be read."}
FAILED = {
    "bad_key": "Bybit didn't accept the key. It may be mistyped or expired, or this computer's clock may be wrong.",
    "refused": "Bybit refused. Either it had too many requests, so wait ten minutes, or it doesn't allow this from where "
               "you are.",
    "too_many_requests": TOO_MANY, "unreachable": "Couldn't reach Bybit."}
NONSENSE = "Bybit's answer made no sense."

Held = TypeVar("Held", Position, Order)


class Login:
    """One account's key. It signs requests and never shows what it holds, so it can't end up in an answer or an error."""

    __slots__ = ("_key", "_secret", "_uid")

    def __init__(self, key: str, secret: str, uid: str) -> None:
        self._key, self._secret, self._uid = key, secret, uid

    def __repr__(self) -> str:
        return "Login(hidden)"

    def belongs_to(self, uid: Any) -> bool:
        return str(uid) == self._uid

    def headers(self, query: str, now: float) -> dict[str, str]:
        """`query` has to be exactly what's sent."""
        time = str(round(now * 1000))
        signed = f"{time}{self._key}{GOOD_FOR_MILLISECONDS}{query}".encode()
        return {"X-BAPI-API-KEY": self._key, "X-BAPI-TIMESTAMP": time, "X-BAPI-RECV-WINDOW": GOOD_FOR_MILLISECONDS,
                "X-BAPI-SIGN": hmac.new(self._secret.encode(), signed, hashlib.sha256).hexdigest()}


def logins(settings: Any, secrets: Secrets) -> dict[str, Login | str]:
    """One for each account in the settings, or what's wrong with it. It never fails, because prices don't need it.

    A name is only repeated once its details are complete, and never if it's a key or a secret put in the wrong place.
    """
    accounts = settings.get("accounts") if isinstance(settings, dict) else None
    accounts = accounts if isinstance(accounts, dict) else {}
    own = Secrets(settings)
    found: dict[str, Login | str] = {}
    for place, (name, details) in enumerate(accounts.items(), 1):
        key, secret, uid = map(details.get, ("key", "secret", "uid")) if isinstance(details, dict) else (None, None, None)
        unnamed = f"number {place} in the settings file"
        while unnamed in accounts:
            unnamed += " (not its name)"
        same = next((other for other, login in found.items() if isinstance(login, Login) and login.belongs_to(uid)), None)
        if not (name and key and isinstance(key, str) and secret and isinstance(secret, str) and str(uid).isdigit()):
            found[unnamed] = "It needs a name, a key, a secret and a uid."
        elif name in own or name in secrets:
            found[unnamed] = "Its name is a key or a secret from the settings file. Give it another name."
        elif same is not None:
            found[name] = f"It has the same uid as {same} in the settings file, so it would be counted twice."
        else:
            found[name] = Login(key, secret, str(uid))
    return found


class Reader:
    """Reads one account once."""

    def __init__(self, login: Login, fetch: Callable[..., Any], now: Callable[[], float]) -> None:
        self.login, self.fetch, self.now = login, fetch, now
        self.times: list[float] = []
        self.unread: dict[str, str] = {}

    def read(self) -> Holdings:
        """The key is checked every time, because what it can do may have changed since."""
        self._check_key()
        with ThreadPoolExecutor(8) as pool:
            balances = pool.submit(self._part, "balances", self._balances)
            funding = pool.submit(self._part, "Funding account coins", self._funding)
            positions = [pool.submit(self._list, f"positions in {name}", POSITIONS, where, _position)
                         for name, where in CONTRACTS.items()]
            orders = [pool.submit(self._list, f"orders in {name}", ORDERS, where, _order)
                      for name, where in (CONTRACTS | SPOT).items()]
        worth, free, margin, coins = balances.result() or (None, None, None, None)
        return Holdings(
            time=min(self.times), worth_usd=worth, free_usd=free, maintenance_margin_used_pct=margin, coins=coins,
            funding_coins=funding.result(), positions=[held for part in positions for held in part.result() if held.size],
            orders=[order for part in orders for order in part.result()], unread=dict(sorted(self.unread.items())))

    def _check_key(self) -> None:
        about = self._ask(KEY_INFO)
        if type(about.get("readOnly")) is not int or about["readOnly"] != 1:
            raise TerminalError("unsafe_key", "The key wasn't used, because Bybit doesn't say it's read-only. "
                                              "Replace it with a read-only one.")
        if not self.login.belongs_to(about.get("userID")):
            raise TerminalError("wrong_account", "The key wasn't used, because it's for a different account than the uid "
                                                 "in the settings file.")

    def _ask(self, address: str, **query: Any) -> dict:
        """Raised outside the `except`, so an error of ours doesn't carry the one behind it.

        A cursor comes from Bybit already escaped, so its % signs are left alone.
        """
        text = "&".join(f"{name}={escape(str(value), safe='%')}" for name, value in query.items())
        try:
            answer = self.fetch(f"{address}?{text}" if text else address, headers=self.login.headers(text, self.now()))
            code = answer["retCode"]
            if code == 0:
                self.times.append(answer["time"] / 1000)
                return answer["result"]
            problem = TURNED_DOWN.get(code) or (
                f"Bybit turned it down with code {code}, which we don't know." if isinstance(code, int) else NONSENSE)
        except TerminalError as error:
            problem = FAILED.get(error.code, NONSENSE)
        except Exception as error:
            problem = f"{NONSENSE} ({type(error).__name__})"
        raise TerminalError("source_error", problem)

    def _part(self, name: str, ask: Callable[[], Any]) -> Any:
        try:
            return ask()
        except Exception as error:
            self.unread[name] = say(error)

    def _balances(self) -> tuple:
        """Bybit gives the margin rate as a fraction. `equity` is what `usdValue` counts, after debts and open profit."""
        account = self._ask(BALANCES, accountType="UNIFIED")["list"][0]
        margin = number(account["accountMMRate"])
        coins = [_coin(row["coin"], number(row["equity"]), number(row["usdValue"]), _borrowed(row),
                       False not in (row.get("marginCollateral"), row.get("collateralSwitch")))
                 for row in account["coin"]]
        return (number(account["totalEquity"]), number(account["totalAvailableBalance"]),
                None if margin is None else margin * 100, [coin for coin in coins if coin.amount != 0 or coin.borrowed != 0])

    def _funding(self) -> list[Coin]:
        rows = self._ask(FUNDING, accountType="FUND")["balance"]
        return [coin for row in rows if (coin := _coin(row["coin"], number(row["walletBalance"]))).amount != 0]

    def _list(self, name: str, address: str, where: dict[str, str],
              make: Callable[[str, dict], Held]) -> list[Held]:
        """Every page, even after an empty one. If it can't get to the end, it says so. A row sent twice counts once."""
        found: dict[tuple, Held] = {}
        cursors: list[str] = []
        try:
            while True:
                page = self._ask(address, **where, limit=ROWS_ON_A_PAGE[address],
                                 **({"cursor": cursors[-1]} if cursors else {}))
                found |= {(row["symbol"], row.get("orderId"), row.get("positionIdx")): make(where["category"], row)
                          for row in page["list"]}
                cursor = page["nextPageCursor"]
                if not cursor or (cursor in cursors and not page["list"]):
                    break
                if cursor in cursors:
                    raise TerminalError("source_error", "Bybit sent the same page again.")
                cursors.append(cursor)
                if len(cursors) == MOST_PAGES:
                    raise TerminalError("source_error", "The list is too long.")
        except Exception as error:
            self.unread[name] = say(error) + (" Only part of the list is shown." if found else "")
        return list(found.values())


def _coin(name: str, amount: float | None, worth: float | None = None, borrowed: float | None = None,
          is_collateral: bool = True) -> Coin:
    return Coin(coin=_name(name), amount=amount, worth_usd=worth, borrowed=borrowed, is_collateral=is_collateral,
                listed_as=_spot_markets(name))


def _borrowed(row: dict) -> float | None:
    """`borrowAmount` is every loan and `spotBorrow` only some, so the bigger one is right if they disagree."""
    given = [number(row.get("borrowAmount")), number(row.get("spotBorrow"))]
    return max((amount for amount in given if amount is not None), default=None)


def _position(category: str, row: dict) -> Position:
    """An inverse contract is worth one dollar, and its profit is in the coin. Only options come with a delta.

    `positionValue` isn't used, because it's what the position was worth when it was opened. Unless `isReduceOnly` is
    true, the times when Bybit changes something are for the last change, which has already been made.
    """
    size, mark, profit = float(row["size"]), number(row["markPrice"]), number(row["unrealisedPnl"])
    size *= SIGNS[row["side"]] if size else 0
    inverse = category == "inverse"
    if inverse:
        profit = None if profit is None or mark is None else profit * mark
    worth = size if inverse else None if mark is None else size * mark
    shrinks = row.get("isReduceOnly") is True
    return Position(market=f"bybit:{_name(row['symbol'])}", listed_as=_listed_as(category, row["symbol"]), size=size,
                    size_in="USD" if inverse else "", is_option=category == "option", entry=number(row["avgPrice"]),
                    mark=mark, worth_usd=worth, profit_usd=profit, liquidation=_level(row["liqPrice"]),
                    stop=_level(row["stopLoss"]), take_profit=_level(row["takeProfit"]),
                    trailing_stop_distance=_level(row["trailingStop"]),
                    delta=number(row["delta"]) if category == "option" else None,
                    being_closed=row["positionStatus"] in ("Liq", "Adl"), can_only_shrink=shrinks,
                    maintenance_margin_changes=_moment(row.get("mmrSysUpdatedTime")) if shrinks else None,
                    leverage_changes=_moment(row.get("leverageSysUpdatedTime")) if shrinks else None,
                    hedge_side=HEDGE_SIDES.get(row.get("positionIdx")))


def _order(category: str, row: dict) -> Order:
    prefix = "spot/" if category == "spot" else ""
    hedge_side = HEDGE_SIDES.get(row.get("positionIdx"))
    return Order(market=f"bybit:{prefix}{_name(row['symbol'])}", listed_as=_listed_as(category, row["symbol"]),
                 side=SIDES[row["side"]], kind=KINDS[row["orderType"]],
                 size=_level(row["qty"]), size_in=_sized_in(category, row),
                 whole_position=number(row["qty"]) == 0, filled=number(row["cumExecQty"]),
                 price=_level(row["price"]), trigger=_level(row["triggerPrice"]),
                 trigger_type=TRIGGERS.get(row["stopOrderType"] or "", "other"),
                 triggers_when=DIRECTIONS.get(row.get("triggerDirection", 0)),
                 trigger_goes_by=TRIGGER_PRICES.get(row.get("triggerBy")),
                 untriggered=row["orderStatus"] == "Untriggered",
                 only_closes=_only_closes(row, hedge_side), hedge_side=hedge_side,
                 stop=_level(row["stopLoss"]), take_profit=_level(row["takeProfit"]),
                 stop_limit=_level(row.get("slLimitPrice")), take_profit_limit=_level(row.get("tpLimitPrice")),
                 stop_goes_by=TRIGGER_PRICES.get(row.get("slTriggerBy")),
                 stop_whole_position=WHOLE_POSITION.get(row.get("tpslMode")),
                 may_borrow=category == "spot" and str(row.get("isLeverage")) == "1",
                 priced_by_iv=number(row.get("orderIv")) if row.get("placeType") == "iv" else None,
                 placed=_moment(row["createdTime"]))


def _only_closes(row: dict, hedge_side: str | None) -> bool | None:
    """On one side of a hedge, buying or selling settles it. Otherwise Bybit has to say it closes."""
    if hedge_side:
        return row["side"] == CLOSED_BY[hedge_side]
    says = row.get("reduceOnly"), row.get("closeOnTrigger")
    return True if True in says else None if None in (*says, hedge_side) else False


def _sized_in(category: str, row: dict) -> str:
    """A spot order to buy at the market is sized in what it spends, unless it says otherwise.

    Empty means units of the asset. Our list of markets only has spot ones paid in dollar coins, so others are named here.
    """
    if category != "spot":
        return "USD" if category == "inverse" else ""
    paid_in = next((coin for coin in SPOT_PAID_IN if row["symbol"].endswith(coin)), "")
    unit = row.get("marketUnit")
    if row["orderType"] == "Market" and (unit == "quoteCoin" or (row["side"] == "Buy" and unit != "baseCoin")):
        return paid_in or "quote currency"
    return row["symbol"].removesuffix(paid_in) if paid_in not in ("", "USDT", "USDC") else ""


def _listed_as(category: str, symbol: str) -> tuple[str, ...]:
    """The markets in our own list that are on the same thing. Inverse contracts aren't in it, but their coins are."""
    if category == "option":
        return (f"bybit:options/{symbol.split('-')[0]}",)
    if category == "inverse":
        return _spot_markets(re.sub(r"USD([A-Z]\d\d)?$", "", symbol))
    return (f"bybit:{'spot/' if category == 'spot' else ''}{symbol}",)


def _spot_markets(coin: str) -> tuple[str, ...]:
    return tuple(f"bybit:spot/{coin}{unit}" for unit in ("USDT", "USDC"))


def _name(text: str) -> str:
    if not re.fullmatch(r"[\w.-]+", text):
        raise TerminalError("source_error", "Bybit sent a name that isn't one.")
    return text


def _moment(text: str | None) -> float | None:
    """In seconds. Bybit gives milliseconds."""
    milliseconds = _level(text)
    return milliseconds and milliseconds / 1000


def _level(text: str | None) -> float | None:
    """A price or an order's size. Bybit writes 0 when there isn't one."""
    return number(text) or None
