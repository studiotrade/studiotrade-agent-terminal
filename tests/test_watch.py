import unittest

from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import from_iso

from .fakes import CLOSED_AT, TESLA, market, terminal


class Watch(unittest.TestCase):
    def setUp(self):
        self.t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        self.venue = self.t.sources["bybit"]
        self.set(100)

    def set(self, price):
        self.venue.prices = {"bybit:BTCUSDT": price}

    def pass_time(self, seconds):
        self.t.clock.now += seconds

    def events(self):
        try:
            return watch.wait(self.t, None, 0)["events"]
        except TerminalError:
            return []

    def test_fires_once(self):
        watch.add(self.t, "BTC", above=110, below=None)
        self.assertEqual(self.events(), [])
        self.set(111)
        fired = self.events()
        self.assertEqual([(e["what"], round(e["price"])) for e in fired], [("crossed", 111)])
        self.assertEqual(self.events(), [])
        self.assertEqual(watch.show(self.t)["watches"], [])

    def test_two_checkers_make_one_event(self):
        watch.add(self.t, "BTC", above=None, below=90)
        self.set(80)
        row = self.t.store.db.execute("select * from watches").fetchone()
        quote = self.t.quote(self.t.catalog.markets()[0])
        watch._check_one(self.t, row, quote)
        watch._check_one(self.t, row, quote)
        self.assertEqual(len(self.events()), 1)

    def test_tells_you_when_it_goes_blind_and_when_it_can_see_again(self):
        watch.add(self.t, "BTC", above=110, below=None)
        self.venue.down = True
        self.pass_time(400)
        self.assertEqual([e["what"] for e in self.events()], ["no_data"])
        self.pass_time(400)
        self.assertEqual(self.events(), [], "once is enough")
        self.venue.down = False
        self.assertEqual([e["what"] for e in self.events()], ["data_back"])

    def test_a_frozen_price_counts_as_blind(self):
        watch.add(self.t, "BTC", above=110, below=None)
        self.pass_time(400)
        self.set(120)
        self.venue.ages = {"bybit:BTCUSDT": 400}
        self.assertEqual([e["what"] for e in self.events()], ["no_data"])

    def test_admits_it_wasnt_looking(self):
        watch.add(self.t, "BTC", above=110, below=None)
        self.pass_time(3600)
        self.set(111)
        self.assertIn("Not checked for 60 minutes", self.events()[0]["message"])

    def test_refuses_a_level_already_crossed(self):
        with self.assertRaises(TerminalError) as caught:
            watch.add(self.t, "BTC", above=50, below=None)
        self.assertEqual(caught.exception.code, "already_there")

    def test_cancelling_keeps_the_event_for_later(self):
        import threading
        watch.add(self.t, "BTC", above=110, below=None)
        self.set(111)
        watch.worker.stop = threading.Event()
        watch.worker.stop.set()
        self.assertEqual(self.events(), [])
        watch.worker.stop = None
        self.assertEqual(len(self.events()), 1)


class SharesWatched(unittest.TestCase):
    """A real share, which no list has, last traded at 100 when New York shut."""

    def setUp(self):
        self.t = terminal(shares=(100.0, CLOSED_AT), bybit=[])
        self.share = self.t.sources["alpaca"]
        self.added = watch.add(self.t, "HYG", above=110, below=None)

    def events(self, now=None, traded=None, price=None):
        self.t.clock.now = from_iso(now) if now else self.t.clock.now
        self.share.traded = from_iso(traded) if traded else self.share.traded
        self.share.price = price or self.share.price
        watch.check(self.t)
        try:
            return [event["what"] for event in watch.wait(self.t, None, 0)["events"]]
        except TerminalError:
            return []

    def test_it_fires_and_says_it_can_be_late(self):
        self.assertIn("15 minutes late", " ".join(self.added["warnings"]))
        self.assertEqual(self.events(price=111.0), ["crossed"])

    def test_watching_the_crypto_version_points_to_the_real_share(self):
        t = terminal(shares=(400.0, CLOSED_AT), **TESLA)
        t.sources["bybit"].prices = {"bybit:TSLAUSDT": 396.0}
        said = " ".join(watch.add(t, "TSLA", above=500, below=None)["warnings"])
        self.assertIn("For the share itself, add alpaca:TSLA.", said)
        self.assertNotIn("For the share itself", " ".join(self.added["warnings"]))

    def test_a_shut_market_isnt_a_blind_one(self):
        self.assertEqual(self.events(now="2026-12-22T14:00:00Z"), [])
        self.assertEqual(self.events(now="2026-12-22T14:36:00Z"), [], "it only opened six minutes ago")

    def test_an_open_market_with_no_trades_is_blind(self):
        self.assertEqual(self.events(now="2026-12-22T17:00:00Z", traded="2026-12-22T16:40:00Z"), [])
        self.assertEqual(self.events(now="2026-12-22T17:20:00Z"), ["no_data"])

    def test_an_outage_is_blind_even_at_night(self):
        self.share.down = True
        self.t.clock.now += 400
        self.assertEqual(self.events(), ["no_data"])
