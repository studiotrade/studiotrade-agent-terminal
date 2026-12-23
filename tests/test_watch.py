import threading
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import Quote, from_iso

from .fakes import CLOSED_AT, TESLA, hear, market, terminal

BTC = "bybit:BTCUSDT"


class Patience:
    """Stands in for the clock and the event that a wait sleeps on, so time passes at once. It gives up on an endless one."""

    def __init__(self, clock, after_each=lambda: None):
        self.clock, self.after_each, self.waited = clock, after_each, []

    def is_set(self):
        return False

    def wait(self, seconds):
        self.waited.append(seconds)
        assert len(self.waited) < 20, "this wait never ends"
        self.clock.now += seconds
        self.after_each()

    def __enter__(self):
        watch.worker.stop = self
        self.patched = mock.patch.object(watch, "time", SimpleNamespace(monotonic=self.clock))
        self.patched.start()
        return self

    def __exit__(self, *_):
        self.patched.stop()
        watch.worker.stop = None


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
            return hear(self.t)["events"]
        except TerminalError:
            return []

    def test_a_rate_worked_out_from_another_number_still_reaches_its_level(self):
        """What it costs to borrow is an hourly rate times the hours in a year, which leaves stray decimals."""
        self.set(0.02)
        watch.add(self.t, "BTC", above=0.02628, below=None)
        self.set(0.026279999999999998)
        self.assertEqual([event["price"] for event in self.events()], [0.02628])

    def test_the_middle_of_a_bid_and_an_ask_has_no_stray_decimals(self):
        """In floating point, halfway from 0.95 to 1.15 is just under 1.05, so a watch for 1.05 would miss it."""
        def between(bid, ask):
            self.venue.quote = lambda asked: Quote(market=asked.id, time=self.t.clock(), bid=bid, ask=ask)
        between(385.1, 385.3)
        self.assertEqual(watch.add(self.t, "BTC", above=400, below=None)["price_now"], 385.2)
        self.assertEqual(watch.show(self.t)["watches"][0]["last_price"], 385.2)
        watch.remove(self.t, 1)
        between(0.9, 1.0)
        watch.add(self.t, "BTC", above=1.05, below=None)
        between(0.95, 1.15)
        self.assertEqual([(event["what"], event["price"]) for event in self.events()], [("crossed", 1.05)])

    def test_fires_once(self):
        watch.add(self.t, "BTC", above=110, below=None)
        self.assertEqual(self.events(), [])
        self.set(111)
        fired = self.events()
        self.assertEqual([(e["what"], round(e["price"])) for e in fired], [("crossed", 111)])
        self.assertEqual(self.events(), [])
        self.assertEqual(watch.show(self.t)["watches"], [])

    def refused(self, *args, **given):
        with self.assertRaises(TerminalError) as caught:
            watch.add(self.t, *args, **{"above": None, "below": None, **given})
        return caught.exception

    def test_adding_says_what_it_watches_and_whether_anything_is_checking(self):
        added = watch.add(self.t, "BTC", above=110, below=None)
        self.assertEqual({**added, "warnings": len(added["warnings"])},
                         {"watch": 1, "market": BTC, "kind": "perp", "rule": "above 110", "price_now": 100.0, "warnings": 1})
        self.assertIn("Nothing is checking this in the background", added["warnings"][0])
        self.t.store.save("beat", {"time": self.t.now()})
        self.assertEqual(watch.add(self.t, "BTC", above=None, below=90)["warnings"], [])
        self.assertEqual(watch.show(self.t), {"watches": [
            {"watch": number, "market": BTC, "rule": rule, "last_price": 100.0, "last_checked": "2026-12-22T08:22:00Z"}
            for number, rule in ((1, "above 110.0"), (2, "below 90.0"))]})

    def test_refuses_what_it_couldnt_watch_properly(self):
        for given in ({}, {"above": 110, "below": 90}):
            self.assertEqual(self.refused("BTC", **given).code, "bad_watch", given)
        t = terminal(official=[market("official:US10Y", "yield:US10Y", kind="official", unit="percent")])
        with self.assertRaises(TerminalError) as caught:
            watch.add(t, "US10Y", above=5, below=None)
        self.assertEqual(caught.exception.code, "bad_watch")
        self.assertEqual(self.t.find("BTC")["found"][0]["asset"], "crypto:BTC")
        self.venue.down = True
        self.assertEqual(self.refused("BTC", above=110).code, "no_price")

    def test_the_level_itself_counts_as_crossed(self):
        self.venue.half_gap = 0
        for rule in ("above", "below"):
            self.assertEqual(self.refused("BTC", **{rule: 100}).as_dict(), {
                "error": "already_there", "message": f"{BTC} is already {rule} 100: it's 100", "price": 100.0})
        watch.add(self.t, "BTC", above=110, below=None)
        watch.add(self.t, "BTC", above=None, below=90)
        self.set(110)
        self.assertEqual([event["rule"] for event in self.events()], ["above 110.0"])
        self.set(90)
        self.assertEqual([event["rule"] for event in self.events()], ["below 90.0"])

    def test_an_alert_has_everything_you_need_to_act_on_it(self):
        watch.add(self.t, "BTC", above=110, below=None)
        watch.add(self.t, "BTC", above=200, below=None)
        self.pass_time(60)
        self.set(105)
        self.assertEqual(self.events(), [])
        self.pass_time(60)
        self.set(112)
        self.venue.ages = {BTC: 2}
        self.assertEqual(hear(self.t), {"still_watching": 1, "events": [{
            "event": 1, "time": "2026-12-22T08:24:00Z", "watch": 1, "market": BTC, "rule": "above 110.0", "what": "crossed",
            "price": 112.0, "price_time": "2026-12-22T08:23:58Z", "price_before": 105.0}]})

    def test_removing_one_ends_it_and_only_once(self):
        watch.add(self.t, "BTC", above=110, below=None)
        self.assertEqual(watch.remove(self.t, 1), {"removed": 1})
        with self.assertRaises(TerminalError) as caught:
            watch.remove(self.t, 1)
        self.assertEqual(caught.exception.as_dict(), {"error": "not_found", "message": "No active watch 1"})
        with self.assertRaises(TerminalError) as caught:
            watch.wait(self.t, 1, 600)
        self.assertEqual(caught.exception.code, "nothing_to_watch")

    def test_a_wait_looks_every_five_seconds_and_ends_on_time(self):
        watch.add(self.t, "BTC", above=110, below=None)
        with Patience(self.t.clock) as patience:
            answer = watch.wait(self.t, None, 10.5)
        self.assertEqual(patience.waited, [5, 5, 0.5])
        self.assertEqual((answer["events"], answer["still_watching"]), ([], 1))
        self.assertIn("Call wait again", answer["message"])
        with Patience(self.t.clock, after_each=lambda: self.set(111)) as patience:
            self.assertEqual(watch.wait(self.t, 1, 600)["events"][0]["what"], "crossed")
        self.assertEqual(patience.waited, [5])

    def test_a_wait_checks_for_itself_once_the_background_has_been_silent_for_half_a_minute(self):
        watch.add(self.t, "BTC", above=110, below=None)
        self.t.store.save("beat", {"time": self.t.now()})
        self.set(111)
        self.pass_time(29)
        self.assertEqual(self.events(), [])
        self.pass_time(2)
        self.assertEqual(len(self.events()), 1)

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

    def test_going_blind_says_since_when_and_coming_back_says_for_how_long(self):
        about = {"watch": 1, "market": BTC, "rule": "above 110.0"}
        watch.add(self.t, "BTC", above=110, below=None)
        self.venue.down = True
        self.pass_time(240)
        self.assertEqual(self.events(), [], "a short gap is normal")
        self.pass_time(120)
        self.assertEqual(self.events(), [{
            **about, "event": 1, "time": "2026-12-22T08:28:00Z", "what": "no_data",
            "message": "No fresh price since 2026-12-22T08:22:00Z. This watch can't see the market."}])
        self.venue.down = False
        self.pass_time(240)
        self.assertEqual(self.events(), [{**about, "event": 2, "time": "2026-12-22T08:32:00Z",
                                          "what": "data_back", "price": 100.0, "price_time": "2026-12-22T08:32:00Z",
                                          "message": "Prices are back after 10 minutes."}])

    def test_a_market_thats_gone_or_wont_say_how_old_its_price_is_counts_as_blind(self):
        def no_time(market):
            return replace(quote(market), time=None)

        for change in (lambda: self.t.sources.pop("bybit"), lambda: setattr(self.venue, "quote", no_time)):
            self.setUp()
            quote = self.venue.quote
            watch.add(self.t, "BTC", above=110, below=None)
            change()
            self.set(120)
            self.pass_time(700)
            self.assertEqual([event["what"] for event in self.events()], ["no_data"])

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
        watch.add(self.t, "BTC", above=110, below=None)
        self.set(111)
        watch.worker.stop = threading.Event()
        watch.worker.stop.set()
        self.assertEqual(self.events(), [])
        watch.worker.stop = None
        self.assertEqual(len(self.events()), 1)


class SeveralWatches(unittest.TestCase):
    """What happens to one leaves the others alone."""

    def setUp(self):
        self.t = terminal(bybit=[market(BTC, "crypto:BTC")], other=[market("other:ETH", "crypto:ETH")])
        self.bybit, self.other = self.t.sources["bybit"], self.t.sources["other"]
        self.set(100, 50)
        watch.add(self.t, "BTC", above=110, below=None)
        watch.add(self.t, "ETH", above=60, below=None)

    def set(self, bitcoin, ether):
        self.bybit.prices, self.other.prices = {BTC: bitcoin}, {"other:ETH": ether}

    def happened(self, number=None):
        return [(event["watch"], event["what"]) for event in hear(self.t, number)["events"]]

    def test_waiting_for_one_leaves_the_others_alert_for_whoever_waits_for_it(self):
        self.set(100, 61)
        self.assertEqual(hear(self.t, 1)["still_watching"], 1)
        self.assertEqual(self.happened(1), [])
        self.assertEqual(self.happened(2), [(2, "crossed")])

    def test_waiting_for_one_thats_over_is_refused_while_another_is_active(self):
        watch.remove(self.t, 2)
        with self.assertRaises(TerminalError) as caught:
            hear(self.t, 2)
        self.assertEqual(caught.exception.code, "nothing_to_watch")
        self.assertEqual(self.t.status()["background"]["active_watches"], 1)

    def test_an_alert_thats_still_waiting_doesnt_repeat_the_ones_already_passed_on(self):
        self.set(100, 61)
        self.assertEqual(self.happened(), [(2, "crossed")])
        self.set(111, 61)
        for _ in range(2):
            self.assertEqual([event["event"] for event in watch.wait(self.t, None, 0)["events"]], [2])
        self.assertEqual(self.happened(), [(1, "crossed")])
        self.assertEqual(watch.worker.taken, [])

    def test_passing_on_one_alert_leaves_another_thats_waiting(self):
        self.set(111, 61)
        watch.check(self.t)
        self.assertEqual(self.happened(1), [(1, "crossed")])
        self.assertEqual(self.happened(), [(2, "crossed")])

    def test_only_the_one_that_cant_see_its_market_says_so(self):
        self.other.down = True
        self.t.clock.now += 400
        self.assertEqual(self.happened(), [(2, "no_data")])
        self.bybit.down = True
        self.t.clock.now += 400
        self.assertEqual(self.happened(), [(1, "no_data")])
        self.other.down = False
        self.assertEqual(self.happened(), [(2, "data_back")])
        self.bybit.down = False
        self.assertEqual(self.happened(), [(1, "data_back")])

    def test_each_shows_its_own_last_price(self):
        self.set(101, 51)
        watch.check(self.t)
        self.assertEqual([row["last_price"] for row in watch.show(self.t)["watches"]], [101, 51])

    def test_a_slow_checker_doesnt_repeat_or_contradict_a_quicker_one(self):
        def slow_checker():
            return self.t.store.db.execute("select * from watches where id=1").fetchone()

        self.t.clock.now += 400
        before = slow_checker()
        watch.check(self.t)
        watch._check_one(self.t, before, None)
        self.assertEqual(self.happened(), [], "the quicker one has just seen a price")
        self.t.clock.now += 400
        before, self.bybit.down = slow_checker(), True
        watch.check(self.t)
        watch._check_one(self.t, before, None)
        self.assertEqual(self.happened(1), [(1, "no_data")])
        before, self.bybit.down = slow_checker(), False
        watch.remove(self.t, 1)
        watch._check_one(self.t, before, self.bybit.quote(self.t.catalog.market(BTC)))
        self.assertEqual(self.happened(), [], "it was removed before its price came back")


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
            return [event["what"] for event in hear(self.t)["events"]]
        except TerminalError:
            return []

    def test_it_fires_and_says_it_can_be_late(self):
        self.assertIn("15 minutes late, and so can this alert. A trade from before now won't set it off.",
                      " ".join(self.added["warnings"]))
        self.assertNotIn("is old", " ".join(self.added["warnings"]), "last night's close is normal")
        self.assertEqual(self.events(price=111.0), [], "that trade was before it was added")
        self.assertEqual(self.events(now="2026-12-22T17:00:00Z", traded="2026-12-22T16:45:00Z"), ["crossed"])

    def test_watching_the_crypto_version_points_to_the_real_share(self):
        t = terminal(shares=(400.0, CLOSED_AT), **TESLA)
        t.sources["bybit"].prices = {"bybit:TSLAUSDT": 396.0}
        said = " ".join(watch.add(t, "TSLA", above=500, below=None)["warnings"])
        self.assertIn("For the share itself, add alpaca:TSLA.", said)
        self.assertNotIn("For the share itself", " ".join(self.added["warnings"]))

    def test_a_shut_market_isnt_a_blind_one(self):
        self.assertEqual(self.events(now="2026-12-22T14:00:00Z"), [])
        self.assertEqual(self.events(now="2026-12-22T14:36:00Z"), [], "it only opened six minutes ago")
        self.assertEqual(self.events(now="2026-12-22T21:10:00Z", traded="2026-12-22T20:35:00Z"), [], "it has just shut")

    def test_an_open_market_with_no_trades_is_blind(self):
        self.assertEqual(self.events(now="2026-12-22T17:00:00Z", traded="2026-12-22T16:40:00Z"), [])
        self.assertEqual(self.events(now="2026-12-22T17:20:00Z"), ["no_data"])

    def test_an_outage_is_blind_even_at_night(self):
        self.share.down = True
        self.t.clock.now += 400
        self.assertEqual(self.events(), ["no_data"])
