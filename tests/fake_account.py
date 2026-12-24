"""An invented Bybit account. Its key, secret and uid are invented too, and are planted in everything Bybit says in words."""

import hashlib
import hmac
from urllib.parse import parse_qsl, unquote

from agent_terminal.model import from_iso
from agent_terminal.sources import bybit, bybit_account

KEY, SECRET, UID = "FAKEKEYq7Z1", "FAKESECRETx9W2", "987654321"
PRIVATE = (KEY, SECRET, UID)
PLANTED = f"account {UID}, key {KEY}, secret {SECRET}"
READ_AT = from_iso("2026-12-22T08:21:59Z")
SETTINGS = {"accounts": {"main": {"key": KEY, "secret": SECRET, "uid": UID}}}
TWO_ACCOUNTS = {"accounts": {**SETTINGS["accounts"], "second": {"key": "OTHERKEY", "secret": "OTHERSECRET", "uid": "55"}}}


def listing(symbol, coin, quoted="USDT", **more):
    return {"symbol": symbol, "baseCoin": coin, "quoteCoin": quoted, "status": "Trading", "contractType": "LinearPerpetual",
            "symbolType": "", **more}


PUBLIC = {
    "linear": [listing("BTCUSDT", "BTC"), listing("BTCPERP", "BTC", "USDC"), listing("1000PEPEUSDT", "1000PEPE"),
               listing("SHIB1000USDT", "SHIB1000"), listing("USDEUSDT", "USDE"),
               listing("TSLAUSDT", "TSLA", symbolType="stock", underlyingTicker="TSLA", marketRegion="US")],
    "spot": [listing("BTCUSDT", "BTC"), listing("PEPEUSDT", "PEPE"), listing("SHIBUSDT", "SHIB"),
             listing("ETHUSDC", "ETH", "USDC"),
             listing("USDCUSDT", "USDC"), listing("USDEUSDT", "USDE"),
             listing("TSLAXUSDT", "TSLAX", symbolType="xstocks", xstockMultiplier="1.25")]}


def coin(name, equity, usd, **more):
    return {"coin": name, "equity": equity, "usdValue": usd, "walletBalance": "77777", "borrowAmount": "0.0",
            "spotBorrow": "0", "marginCollateral": True, "collateralSwitch": True, **more}


def position(symbol="BTCUSDT", side="Sell", size="0.04", **more):
    """Only options come with a delta, whatever Bybit's guide says."""
    return {"symbol": symbol, "side": side, "size": size, "positionIdx": 0, "avgPrice": "71000", "markPrice": "70000",
            "liqPrice": "95000", "positionStatus": "Normal",
            "stopLoss": "73000", "takeProfit": "0.00", "trailingStop": "0", "unrealisedPnl": "40",
            "isReduceOnly": False, "mmrSysUpdatedTime": "", "leverageSysUpdatedTime": "",
            **({"delta": ""} if symbol.count("-") > 1 else {}), "positionValue": "99999", **more}


def order(symbol="BTCUSDT", side="Buy", qty="0.04", **more):
    return {"orderId": "1", "orderLinkId": PLANTED, "symbol": symbol, "side": side, "positionIdx": 0, "qty": qty,
            "cumExecQty": "0.00", "price": "66000", "orderType": "Limit", "triggerPrice": "0.00", "stopOrderType": "UNKNOWN",
            "triggerBy": "UNKNOWN", "orderStatus": "Untriggered", "triggerDirection": 0, "marketUnit": "",
            "reduceOnly": False, "closeOnTrigger": False, "stopLoss": "", "takeProfit": "", "slLimitPrice": "0.00",
            "tpLimitPrice": "", "slTriggerBy": "UNKNOWN", "tpTriggerBy": "UNKNOWN", "tpslMode": "", "isLeverage": "",
            "placeType": "", "orderIv": "",
            "createdTime": "1798074000000", **more}


class Exchange:
    """Stands in for `net.fetch_json`. A test changes what it holds, or puts what should go wrong in `trouble`."""

    def __init__(self):
        self.about = {"readOnly": 1, "userID": int(UID)}
        self.wallet = {"totalEquity": "20000", "totalAvailableBalance": "12000", "accountMMRate": "0.09",
                       "coin": [coin("USDT", "18000", "18000")]}
        self.funding = [{"coin": "USDC", "walletBalance": "50"}, {"coin": "ETH", "walletBalance": "0"}]
        self.positions, self.orders, self.trouble, self.asked, self.urls = {}, {}, {}, [], []
        self.page, self.in_a_row = 200, 0
        self.public = PUBLIC

    def __call__(self, url, headers=None):
        address, _, query = url.partition("?")
        if address.startswith(bybit.API) or address == bybit.BORROWING:
            assert headers is None
            return self._public(address, dict(parse_qsl(query)))
        self._check_signature(query, headers)
        given = dict(parse_qsl(query))
        self.asked.append((address, given))
        self.urls.append(url)
        self.in_a_row = 0 if address == bybit_account.KEY_INFO else self.in_a_row + 1
        assert self.in_a_row < 300, "it never stops asking"
        trouble = self.trouble.get(address)
        if callable(trouble):
            trouble = trouble(given)
        if isinstance(trouble, Exception):
            raise trouble
        if trouble is not None:
            return trouble
        return {"retCode": 0, "retMsg": PLANTED, "time": READ_AT * 1000, "retExtInfo": {"uid": UID},
                "result": self._private(address, given)}

    def _public(self, address, given):
        if address == bybit.BORROWING:
            return {"retCode": 0, "time": READ_AT * 1000, "result": None}
        if address.endswith("option-base-coins"):
            return {"retCode": 0, "result": {"list": [{"baseCoin": "BTC", "quoteCoin": "USDT", "hasSymbol": True}]}}
        return {"retCode": 0, "result": {"list": self.public[given["category"]]}}

    def _check_signature(self, query, headers):
        """The way Bybit's guide says to: over the exact text that was sent."""
        keys = {KEY: SECRET, "OTHERKEY": "OTHERSECRET"}
        signed = headers["X-BAPI-TIMESTAMP"] + headers["X-BAPI-API-KEY"] + headers["X-BAPI-RECV-WINDOW"] + query
        secret = keys[headers["X-BAPI-API-KEY"]]
        assert headers["X-BAPI-SIGN"] == hmac.new(secret.encode(), signed.encode(), hashlib.sha256).hexdigest()
        self.signed_by = headers["X-BAPI-API-KEY"]

    def _private(self, address, given):
        if address == bybit_account.KEY_INFO:
            about = {**self.about, "userID": 55} if self.signed_by == "OTHERKEY" else self.about
            return {"apiKey": KEY, "secret": SECRET, "note": PLANTED, "parentUid": UID, **about}
        if address == bybit_account.BALANCES:
            assert given == {"accountType": "UNIFIED"}
            return {"list": [self.wallet]}
        if address == bybit_account.FUNDING:
            assert given == {"accountType": "FUND"}
            return {"memberId": UID, "accountType": "FUND", "balance": self.funding}
        rows = {bybit_account.POSITIONS: self.positions, bybit_account.ORDERS: self.orders}[address].get(kind_of(given), [])
        start = int(unquote(given.get("cursor", "from=0")).partition("=")[2])
        end = start + min(int(given["limit"]), self.page)
        return {"list": rows[start:end], "nextPageCursor": f"from%3D{end}" if end < len(rows) else ""}


def kind_of(given):
    """What a list was asked for. Bybit refuses linear without a settle coin."""
    assert given["category"] != "linear" or given.get("settleCoin")
    return given.get("settleCoin") or given["category"]


def bybit_source(exchange, settings=None):
    source = bybit.Source(settings or SETTINGS, exchange)
    source.now = lambda: READ_AT
    return source
