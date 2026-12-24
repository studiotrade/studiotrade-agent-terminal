"""Starting on a database that the real v0.1.1 made. Its watches were on invented prices.

SHIB1000 was one coin to v0.1.1. It's a thousand SHIB now, so anything saved about its price is a thousand times too big.
"""

import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import agent_terminal
from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import Quote
from agent_terminal.sources import bybit
from agent_terminal.store import Store
from agent_terminal.terminal import Terminal

from .fake_account import PUBLIC, Exchange
from .fakes import FOLDER, NIGHT, Clock, hear

SAVED = (Path(__file__).parent / "saved_by_0_1_1.sql").read_text()
OTHERS = {"bybit:BTCUSDT": 70000, "bybit:1000PEPEUSDT": 0.02}
WATCHES = "select id, target, market, rule, level, created, last_seen, last_price, silent, done, newest from watches"
ADVICE = ("This version gives the price of one SHIB, not of 1,000, so this watch was stopped. To keep it, restart "
          "`agent-terminal serve` if it's running, then watch {market} {rule} instead.")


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

    def rows(self, where):
        return [tuple(row) for row in self.open().db.execute(f"{WATCHES} where {where} order by id")]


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


class Watches(Upgrade):
    def test_one_whose_level_is_for_a_bundle_is_stopped_and_says_what_to_do(self):
        t = self.start()
        self.assertEqual([row["watch"] for row in watch.show(t)["watches"]], [4, 5, 6])
        events = hear(t)["events"]
        self.assertEqual(events, [
            {"event": 1, "time": "2026-12-22T08:22:00Z", "watch": 1, "market": "bybit:SHIB1000USDT", "rule": "below 0.009",
             "what": "stopped", "message": ADVICE.format(market="bybit:SHIB1000USDT", rule="below 9e-06")},
            {"event": 2, "time": "2026-12-22T08:22:00Z", "watch": 2, "market": "bybit:SHIB1000PERP", "rule": "above 0.012",
             "what": "stopped", "message": ADVICE.format(market="bybit:SHIB1000PERP", rule="above 1.2e-05")}])

    def test_the_rest_are_left_as_they_were(self):
        untouched = "market not like '%SHIB1000%' or done is not null"
        before = self.rows(untouched)
        self.start()
        self.assertEqual((len(before), [row for row in self.rows(untouched) if row[0] in (3, 4, 5, 6)]), (4, before))

    def test_a_new_one_is_never_stopped(self):
        hear(self.start())
        added = watch.add(self.start(), "bybit:SHIB1000USDT", None, 0.000009)
        for _ in range(2):
            t = self.start()
        self.assertEqual(watch.show(t)["watches"][-1]["watch"], added["watch"])
        self.assertEqual(hear(self.start(), added["watch"])["events"], [])
        self.assertEqual(hear(self.start(price=0.008), added["watch"])["events"][0]["price"], 0.000008)

    def test_one_that_an_old_program_adds_later_is_stopped_too(self):
        """It may still be running from before the upgrade."""
        hear(self.start())
        with self.open().db as db:
            db.execute("insert into watches (target, market, rule, level, created, last_seen, last_price, newest) "
                       "select target, market, rule, level, created, last_seen, last_price, newest from watches where id=1")
        self.assertEqual([event["watch"] for event in hear(self.start())["events"]], [7])

    def test_one_that_an_old_program_adds_while_this_one_runs_is_never_compared(self):
        """The price for one is far below its level, so it would go off at once."""
        for look in (lambda t: None, watch.check):
            with self.subTest(look):
                t = self.start()
                hear(t)
                with self.open().db as db:
                    number = db.execute("insert into watches (target, market, rule, level, created, last_seen, last_price, "
                                        "newest) select target, market, rule, level, created, last_seen, last_price, newest "
                                        "from watches where id=1").lastrowid
                look(t)
                events = hear(t)["events"]
                self.assertEqual([(event["watch"], event["what"], event.get("message")) for event in events], [
                    (number, "stopped", ADVICE.format(market="bybit:SHIB1000USDT", rule="below 9e-06"))])
                self.assertEqual([row["watch"] for row in watch.show(t)["watches"]], [4, 5, 6])

    def test_it_waits_for_another_program_thats_already_stopping_one(self):
        t, other = self.start(), self.open().db
        self.addCleanup(other.close)
        with other:
            other.execute("update watches set done=null where id=1")
        other.execute("begin immediate")
        other.execute("update watches set done=1 where id=1")
        late = threading.Thread(target=watch.stop_ones_for_a_bundle, args=(t,))
        late.start()
        late.join(0.3)
        self.assertTrue(late.is_alive())
        other.commit()
        late.join()
        self.assertEqual([event["watch"] for event in hear(t)["events"]], [1, 2])

    def test_two_programs_starting_at_once_say_so_once(self):
        together, problems = threading.Barrier(8), []

        def start():
            together.wait()
            try:
                self.start().store.db.close()
            except Exception as error:
                problems.append(error)
        threads = [threading.Thread(target=start) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((problems, len(hear(self.start())["events"])), ([], 2))
