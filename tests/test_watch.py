import unittest

from agent_terminal import watch
from agent_terminal.errors import TerminalError

from .fakes import market, terminal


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
        found = self.t.catalog.markets()[0], self.t.quote(self.t.catalog.markets()[0])
        watch._check_one(self.t, row, *found)
        watch._check_one(self.t, row, *found)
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
