"""Starting on a database that the real v0.1.1 made. Its watches were on invented prices.

SHIB1000 was one coin to v0.1.1. It's a thousand SHIB now, so anything saved about its price is a thousand times too big.
"""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import agent_terminal
from agent_terminal.errors import TerminalError
from agent_terminal.model import Quote
from agent_terminal.sources import bybit
from agent_terminal.store import Store
from agent_terminal.terminal import Terminal

from .fake_account import PUBLIC, Exchange
from .fakes import FOLDER, NIGHT, Clock

SAVED = (Path(__file__).parent / "saved_by_0_1_1.sql").read_text()
OTHERS = {"bybit:BTCUSDT": 70000, "bybit:1000PEPEUSDT": 0.02}


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.path, self.exchange = Path(tempfile.mkdtemp(dir=FOLDER.name)) / "t.db", Exchange()
        with closing(self.open().db) as db:
            db.executescript("drop table watches; drop table events; drop table notes;" + SAVED)

    def open(self):
        return Store(self.path)

    def start(self, price=0.01):
        source = bybit.Source({}, self.exchange)
        source.quote = lambda market: Quote(market=market.id, time=NIGHT, last=OTHERS.get(market.id, price))
        return Terminal({"bybit": source}, self.open(), Clock(NIGHT))


class Lists(Upgrade):
    def test_a_list_from_the_old_version_isnt_used(self):
        self.assertEqual([(m.asset, m.units) for m in self.start().catalog.markets() if m.id == "bybit:SHIB1000USDT"],
                         [("crypto:SHIB", 1000)])

    def test_not_even_when_the_venue_cant_be_reached(self):
        self.exchange.public = {}
        t = self.start()
        self.assertEqual(t.catalog.markets(), [])
        self.assertIn("none of its markets are included", t.catalog.problems[0]["problem"])

    def test_what_it_learned_about_a_market_isnt_used(self):
        with self.open().db as db:
            changed = db.execute("update notes set body='{\"units\": 7}' where key like 'learned:bybit:TSLAUSDT:%'").rowcount
        self.exchange.public = {**PUBLIC, "linear": [{**row, "underlyingTicker": ""} for row in PUBLIC["linear"]]}
        found = self.start().find("stock:TSLA")["found"][0]["markets"]
        self.assertEqual((changed, [row.get("units") for row in found if row["market"] == "bybit:TSLAUSDT"]), (1, [None]))

    def test_every_new_version_starts_afresh(self):
        self.start().catalog.markets()
        self.exchange.public = {}
        self.assertNotEqual(self.start().catalog.markets(), [])
        with mock.patch.object(agent_terminal, "__version__", "99"):
            self.assertEqual(self.start().catalog.markets(), [])

    def test_the_last_price_it_saw_isnt_shown(self):
        t = self.start()
        t.sources["bybit"].quote = mock.Mock(side_effect=TerminalError("unreachable", "Couldn't reach it"))
        self.assertNotIn("last_seen", t.price("bybit:SHIB1000USDT")["missing"][0])
