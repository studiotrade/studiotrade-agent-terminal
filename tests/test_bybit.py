"""Samples are invented, but shaped like the real thing."""

import unittest

from agent_terminal.errors import TerminalError
from agent_terminal.sources import bybit


def listing(**more):
    return {"status": "Trading", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "symbolType": "", **more}


class Bybit(unittest.TestCase):
    def markets(self, linear=(), spot=()):
        def fetch(url):
            return {"retCode": 0, "result": {"list": list(linear if "category=linear" in url else spot)}}
        return {m.id: m for m in bybit.Source({}, fetch).markets()}

    def test_what_each_market_tracks(self):
        found = self.markets(
            [listing(symbol="STXUSDT", baseCoin="STX"),
             listing(symbol="STXXUSDT", baseCoin="STXX", symbolType="stock", underlyingTicker="STX", marketRegion="US"),
             listing(symbol="1000PEPEUSDT", baseCoin="1000PEPE"), listing(symbol="1INCHUSDT", baseCoin="1INCH"),
             listing(symbol="XAUUSDT", baseCoin="XAU", symbolType="commodity"),
             listing(symbol="OLDUSDT", baseCoin="OLD", status="Closed"),
             listing(symbol="BTCEUR", baseCoin="BTC", quoteCoin="EUR")],
            [listing(symbol="TSLAXUSDT", baseCoin="TSLAX", symbolType="xstocks", xstockMultiplier="1.002"),
             listing(symbol="STXUSDT", baseCoin="STX", xstockMultiplier="1")])
        self.assertEqual({id: (m.asset, m.kind, m.units) for id, m in found.items()}, {
            "bybit:STXUSDT": ("crypto:STX", "perp", 1), "bybit:STXXUSDT": ("stock:STX", "perp", 1),
            "bybit:1000PEPEUSDT": ("crypto:PEPE", "perp", 1000), "bybit:1INCHUSDT": ("crypto:1INCH", "perp", 1),
            "bybit:XAUUSDT": ("commodity:GOLD", "perp", 1), "bybit:spot/TSLAXUSDT": ("stock:TSLA", "token", 1.002),
            "bybit:spot/STXUSDT": ("crypto:STX", "spot", 1)})

    def test_an_error_inside_a_good_answer_is_still_an_error(self):
        with self.assertRaises(TerminalError):
            bybit.Source({}, lambda url: {"retCode": 10001, "retMsg": "bad"}).markets()
