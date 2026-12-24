import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from agent_terminal import watch
from agent_terminal.catalog import Catalog
from agent_terminal.errors import TerminalError
from agent_terminal.model import Rate, iso
from agent_terminal.sources import base, load_sources

from .fakes import FOLDER, NIGHT, TESLA, Shares, market, terminal

SHIPPED = {"alpaca", "bis", "bybit", "coinbase", "deribit", "hyperliquid", "kalshi", "nyfed", "polymarket", "treasury"}
MINE = """
from . import base

class Source(base.Source):
    name = "my venue"
"""


class AddOns(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir=FOLDER.name))

    def test_a_broken_add_on_doesnt_stop_the_rest(self):
        (self.folder / "mine.py").write_text("raise RuntimeError('oops')")
        sources, broken = load_sources({}, self.folder)
        self.assertEqual(set(sources), SHIPPED)
        self.assertEqual(broken, [
            {"source": "mine", "file": str(self.folder / "mine.py"), "problem": "RuntimeError on line 1"}])

    def test_an_add_on_that_quotes_its_settings_is_only_quoted_by_type(self):
        """Status shows this, and any program on the computer can ask the local server for it."""
        starts = "def __init__(self, config):\n        "
        for code, says in ((starts + "raise ValueError(f'unknown: {config}')", "ValueError on line 7"),
                           (starts + "int(config['key'])", "ValueError on line 7"),
                           (starts + "import json; json.loads('{')", "JSONDecodeError on line 7"),
                           ("def __init__(self)", "SyntaxError on line 6")):
            (self.folder / "bybit.py").write_text(MINE + "    " + code)
            broken = load_sources({"bybit": {"key": "FAKEKEY"}}, self.folder)[1]
            self.assertEqual([row["problem"] for row in broken], [says])

    def test_an_add_on_with_no_source_in_it(self):
        (self.folder / "mine.py").write_text("level = 2")
        self.assertEqual([row["problem"] for row in load_sources({}, self.folder)[1]], ["AttributeError"])

    def test_every_source_starts_without_settings_or_a_folder_of_add_ons(self):
        for folder in (None, self.folder / "missing"):
            sources, broken = load_sources({}, folder)
            self.assertEqual((set(sources), broken), (SHIPPED, []))
        self.assertEqual({name: source.config for name, source in sources.items()}, {name: {} for name in SHIPPED})

    def test_each_source_only_gets_its_own_settings(self):
        (self.folder / "mine.py").write_text(MINE)
        settings = {"alpaca": {"key": "PKEXAMPLE", "secret": "invented"}, "mine": {"level": 2}}
        with mock.patch.dict(os.environ, {"ALPACA_KEY": "", "ALPACA_SECRET": ""}):
            sources, broken = load_sources(settings, self.folder)
            self.assertIsNone(sources["alpaca"].problem())
        self.assertEqual({name: source.config for name, source in sources.items() if source.config},
                         {"alpaca": settings["alpaca"], "my venue": settings["mine"]})
        self.assertEqual(broken, [])

    def test_an_add_on_cant_take_the_name_of_another_source(self):
        """The first one stays, however the name is written, and the other is reported with how to fix it."""
        for file, name in (("coinbase.py", "coinbase"), ("extra.py", "Alpaca"), ("second.py", "my venue")):
            (self.folder / file).write_text(MINE.replace("my venue", name))
        (self.folder / "first.py").write_text(MINE)
        sources, broken = load_sources({}, self.folder)
        self.assertEqual(set(sources), SHIPPED | {"my venue"})
        for name in ("coinbase", "alpaca"):
            self.assertEqual(type(sources[name]).__module__, f"agent_terminal.sources.{name}")
            self.assertTrue(sources[name].about)
        self.assertEqual(type(sources["my venue"]).__module__, "agent_terminal.sources.first")
        self.assertEqual(broken, [
            {"source": file, "file": str(self.folder / f"{file}.py"),
             "problem": f"{self.folder / f'{file}.py'} wasn't loaded, because there's already a source called {name}. "
                        "Give it another name in that file."}
            for file, name in (("coinbase", "coinbase"), ("extra", "alpaca"), ("second", "my venue"))])


class BorrowedNames(unittest.TestCase):
    """Anything called alpaca: is a US share from Alpaca, so nobody else's market can be called that."""

    def add_on(self, *ids, key=True):
        rows = [replace(market(id, f"crypto:{id.split(':')[1]}", unit="USD"), source="mine") for id in ids]
        t = terminal(shares=(76.1, NIGHT, key), mine=rows)
        t.sources["mine"].prices = dict.fromkeys(ids, 5.0)
        return t

    def why(self, *ids):
        return (f"These can't be used, because their names are kept for another source's shares: {', '.join(ids)}. "
                "Start them with mine: instead.")

    def test_a_coin_with_a_shares_name_is_left_out_and_never_watched(self):
        for key in (True, False):
            for id in ("alpaca:ETH", "Alpaca:ETH"):
                t = self.add_on(id, "mine:SOL", key=key)
                with self.assertRaises(TerminalError) as caught:
                    watch.add(t, "crypto:ETH", above=10, below=None)
                self.assertEqual(caught.exception.code, "not_found")
                self.assertEqual(watch.show(t)["watches"], [])
                answer = t.price("SOL")
                self.assertEqual([row["market"] for row in answer["markets"]], ["mine:SOL"])
                self.assertIn({"what": "markets on mine", "why": self.why(id)}, answer["missing"])

    def test_spaces_and_small_letters_dont_get_one_in(self):
        """This source of shares only knows tickers in capitals. Whoever types a name gets those anyway."""
        for id in (" alpaca:ETH", "alpaca:eth"):
            t = self.add_on(id)
            share = t.sources["alpaca"].market_for
            t.sources["alpaca"].market_for = lambda asset, region, name, share=share: (
                share(asset, region, name) if asset.partition(":")[2].isupper() else None)
            self.assertEqual(t.catalog.markets(), [], id)

    def test_leaving_one_out_isnt_called_silence(self):
        with self.assertRaises(TerminalError) as caught:
            self.add_on("alpaca:ETH", "mine:SOL").price("ZZZZZZ")
        self.assertEqual(str(caught.exception), "No market found for 'ZZZZZZ'. It may still exist, because we don't have "
                                                "the full list from: mine")

    def test_every_one_is_named(self):
        t = self.add_on("alpaca:ETH", "alpaca:SOL", "mine:BTC")
        self.assertEqual([market.id for market in t.catalog.markets()], ["mine:BTC"])
        self.assertEqual(t.catalog.problems, [{"source": "mine", "problem": self.why("alpaca:ETH", "alpaca:SOL")}])

    def test_one_from_a_list_saved_earlier_is_left_out_too(self):
        """The venue is down as well, so both problems are said."""
        t = self.add_on("mine:ETH")
        t.catalog.markets()
        with t.store.db as db:
            db.execute("update notes set body=replace(body, 'mine:ETH', 'alpaca:ETH')")
        t.clock.now += 7 * 3600
        t.sources["mine"].down = True
        t.catalog = Catalog(t)
        self.assertEqual(t.catalog.markets(), [])
        self.assertEqual(t.catalog.problems[0]["problem"],
                         f"Couldn't reach mine. So using its list from {iso(NIGHT)}. {self.why('alpaca:ETH')}")

    def test_saying_its_from_alpaca_doesnt_help(self):
        t = self.add_on("alpaca:ETH")
        t.sources["mine"].rows = [replace(t.sources["mine"].rows[0], source="alpaca")]
        self.assertEqual(t.catalog.markets(), [])

    def test_names_borrowed_from_a_source_with_a_list_still_work(self):
        t = terminal(coins=[market("coins:BTC", "crypto:BTC")],
                     mine=[replace(market("coins:KAS", "crypto:KAS"), source="mine")])
        t.sources["mine"].prices = {"coins:KAS": 5.0}
        self.assertEqual((t.price("coins:KAS")["asset"], t.catalog.problems), ("crypto:KAS", []))

    def test_a_source_of_shares_can_also_have_a_list(self):
        t = terminal(shares=(76.1, NIGHT))
        t.sources["alpaca"].markets = lambda: [market("alpaca:HYG", "stock:HYG", "stock", "USD")]
        self.assertEqual(([row.id for row in t.catalog.markets()], t.catalog.problems), (["alpaca:HYG"], []))

    def test_a_second_source_of_shares_always_uses_its_own_name(self):
        """It was copied from Alpaca's and still calls its shares alpaca:."""
        t = terminal(shares=(400.0, NIGHT, False), bybit=TESLA["bybit"])
        t.sources["bybit"].prices = {"bybit:TSLAUSDT": 396.0}
        mine = t.sources["mine"] = Shares(t.clock, 398.0, NIGHT)
        mine.name = "mine"
        self.assertEqual(t.price("HYG")["real"]["market"], "mine:HYG")
        self.assertEqual(t.price("TSLA")["real"]["market"], "mine:TSLA")
        self.assertEqual(watch.add(t, "mine:HYG", above=400, below=None)["market"], "mine:HYG")


class Unanswered(unittest.TestCase):
    def setUp(self):
        self.source = type("Mine", (base.Source,), {"name": "mine"})({})
        self.market = market("mine:BTC", "crypto:BTC")

    def test_what_it_doesnt_offer_is_an_error_that_says_so(self):
        for ask, what in ((lambda: self.source.quote(self.market), "prices"),
                          (lambda: self.source.history(self.market, "1d", 5), "price history"),
                          (lambda: self.source.funding(self.market, 5), "funding"),
                          (lambda: self.source.book(self.market), "an order book"),
                          (lambda: self.source.options(self.market), "options")):
            with self.assertRaises(TerminalError) as caught:
                ask()
            self.assertEqual((caught.exception.code, str(caught.exception)),
                             ("not_available", f"mine doesn't offer {what} for this market"))

    def test_nothing_to_list_is_an_empty_list_and_odds_are_never_asked_for(self):
        self.assertEqual((self.source.markets(), self.source.events(self.market), self.source.questions("crypto:BTC", [])),
                         ([], [], None))
        self.assertEqual((self.source.about, self.source.about_history), ("", ""))

    def test_funding_read_page_by_page_has_no_gaps_and_no_repeats(self):
        """This venue gives three at a time, and one of them is newer than it was asked for."""
        def page(end):
            return [Rate(time=time, rate=time / 1000) for time in range(1, 21) if end - 2 < time <= end + 1]
        with mock.patch.object(base.time, "time", return_value=10):
            for limit, times in ((5, [6, 7, 8, 9, 10]), (4, [7, 8, 9, 10]), (50, list(range(1, 11)))):
                self.assertEqual([rate.time for rate in self.source.back_through(page, limit)], times)
