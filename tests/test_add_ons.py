import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_terminal.errors import TerminalError
from agent_terminal.model import Rate
from agent_terminal.sources import base, load_sources

from .fakes import market

SHIPPED = {"alpaca", "bis", "bybit", "coinbase", "deribit", "hyperliquid", "kalshi", "nyfed", "polymarket", "treasury"}
MINE = """
from . import base

class Source(base.Source):
    name = "my venue"
"""


class AddOns(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def test_a_broken_add_on_doesnt_stop_the_rest(self):
        (self.folder / "mine.py").write_text("raise RuntimeError('oops')")
        sources, broken = load_sources({}, self.folder)
        self.assertEqual(set(sources), SHIPPED)
        self.assertEqual(broken, [{"source": "mine", "file": str(self.folder / "mine.py"), "problem": "RuntimeError: oops"}])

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


class Unanswered(unittest.TestCase):
    """What an add-on says about anything it doesn't cover."""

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

    def test_nothing_to_list_is_an_empty_list(self):
        self.assertEqual((self.source.markets(), self.source.events(self.market), self.source.questions("crypto:BTC", [])),
                         ([], [], []))
        self.assertEqual((self.source.about, self.source.about_history), ("", ""))

    def test_funding_read_page_by_page_has_no_gaps_and_no_repeats(self):
        """This venue gives three at a time, and one of them is newer than it was asked for."""
        def page(end):
            return [Rate(time=time, rate=time / 1000) for time in range(1, 21) if end - 2 < time <= end + 1]
        with mock.patch.object(base.time, "time", return_value=10):
            for limit, times in ((5, [6, 7, 8, 9, 10]), (4, [7, 8, 9, 10]), (50, list(range(1, 11)))):
                self.assertEqual([rate.time for rate in self.source.back_through(page, limit)], times)
