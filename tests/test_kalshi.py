"""Samples are invented, but shaped like the real thing."""

import unittest
from unittest import mock

from agent_terminal.errors import TerminalError
from agent_terminal.model import iso
from agent_terminal.sources import kalshi

ISSUED = "If the price after issuance is ever above that, then the market resolves to Yes."


def bet(ticker="T", rules=ISSUED, **more):
    return {"ticker": ticker, "status": "active", "rules_primary": rules, "rules_secondary": "A quick spike may not count.",
            "yes_sub_title": "Above $50,000.00", "floor_strike": 50000, "open_time": "2026-12-04T18:40:00Z",
            "close_time": "2027-01-01T04:59:59Z", "yes_bid_dollars": "0.2300", "yes_ask_dollars": "0.2400",
            "yes_bid_size_fp": "20.5", "yes_ask_size_fp": "3213.25", **more}


class Kalshi(unittest.TestCase):
    def ask(self, asset, series, *markets):
        self.asked = []

        def fetch(url):
            self.asked.append(url.removeprefix(kalshi.API))
            event = {"title": "How high will it get?", "settlement_sources": [{"name": "CF Benchmarks"}], "markets": markets}
            return {"events": [event] if self.asked[-1] == series else []}
        return kalshi.Source({}, fetch).questions(asset, [])

    def line(self, series="KXBTCMAXMON", **more):
        return self.ask("crypto:BTC", series, bet(**more))[0].lines[0]

    def test_the_series_says_whether_a_touch_counts(self):
        for series, pays_on in (("KXBTCMAXMON", "touch"), ("KXBTCMINY", "touch"), ("KXBTCD", "settle"),
                                ("KXBTCY", "settle")):
            self.assertEqual(self.ask("crypto:BTC", series, bet())[0].pays_on, pays_on, series)

    def test_reads_the_terms(self):
        asked = self.ask("crypto:BTC", "KXBTCMAXMON", bet())[0]
        self.assertEqual((asked.decided_by, iso(asked.ends), asked.time), ("CF Benchmarks", "2027-01-01T04:59:59Z", None))
        self.assertIn("A quick spike may not count.", asked.rules)
        self.assertEqual((asked.lines[0].bid, asked.lines[0].ask, asked.lines[0].bid_size, asked.lines[0].ask_size),
                         (0.23, 0.24, 20.5, 3213.25))

    def test_levels(self):
        for strikes, expected in (({}, (50000, None)), ({"floor_strike": None, "cap_strike": 40000}, (None, 40000)),
                                  ({"cap_strike": 54999.99}, (50000, 54999.99))):
            line = self.line(**strikes)
            self.assertEqual((line.above, line.below), expected)

    def test_nobody_there_isnt_a_price(self):
        line = self.line(yes_bid_dollars="0.0000", yes_ask_dollars="1.0000", yes_bid_size_fp="0.00", yes_ask_size_fp="0.00")
        self.assertEqual((line.bid, line.ask, line.bid_size, line.ask_size), (None, None, None, None))

    def test_a_touch_counts_from_when_it_opened_only_if_the_rules_say_so(self):
        for rules in (ISSUED, "Yes if it's above that starting Dec 4, 2026.",
                      "Yes if it's above that after 1:40 PM ET on Dec 4."):
            self.assertEqual(iso(self.line(rules=rules).counting_since), "2026-12-04T18:40:00Z", rules)
        self.assertIsNone(self.line(rules="Yes if it's above that on any day between Dec 1 and Dec 31.").counting_since)
        self.assertIsNone(self.line("KXBTCD").counting_since)

    def test_what_has_already_paid_is_left_out(self):
        self.assertEqual(self.ask("crypto:BTC", "KXBTCMAXMON", bet(status="finalized")), [])

    def test_central_banks(self):
        asked = self.ask("rate:BOJ", "KXCBDECISIONJAPAN", bet(yes_sub_title="Hike 1-25bps", floor_strike=None))[0]
        self.assertEqual((asked.pays_on, asked.lines[0].outcome, asked.lines[0].above), ("decision", "Hike 1-25bps", None))

    def test_only_asks_about_what_it_lists(self):
        self.assertEqual((self.ask("stock:F", ""), self.asked), ([], []))

    def test_waits_once_when_its_busy(self):
        for refusals, works in ((1, True), (2, False)):
            answers = [TerminalError("too_many_requests", "Busy")] * refusals + [{"events": []}]
            with mock.patch.object(kalshi.time, "sleep") as slept:
                source = kalshi.Source({}, mock.Mock(side_effect=answers))
                if works:
                    self.assertEqual(source.questions("rate:FED", []), [])
                else:
                    self.assertRaises(TerminalError, source.questions, "rate:FED", [])
                slept.assert_called_once()

    def test_doesnt_ask_again_when_its_down(self):
        down = mock.Mock(side_effect=TerminalError("unreachable", "Couldn't reach it"))
        self.assertRaises(TerminalError, kalshi.Source({}, down).questions, "rate:FED", [])
        down.assert_called_once()
