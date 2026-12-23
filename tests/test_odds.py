import unittest
from math import erfc, log, sqrt

from agent_terminal.errors import TerminalError
from agent_terminal.model import Line, Option, PaysOn, Question, Side, from_iso

from .fakes import NIGHT, market, terminal

DECEMBER, CHRISTMAS = from_iso("2027-01-01T05:00:00Z"), from_iso("2026-12-25T08:00:00Z")
NEW_YEAR = from_iso("2027-01-01T08:00:00Z")


def line(chance, above=None, below=None, gap=0.02, **more):
    return Line(market="other:1", above=above, below=below, bid=chance - gap / 2, ask=chance + gap / 2, **more)


def question(lines, pays_on=PaysOn.TOUCH, ends=DECEMBER, source="other", **more):
    return Question(**{"source": source, "title": "What will it hit?", "pays_on": pays_on, "ends": ends,
                       "decided_by": "An invented price", "lines": lines, "time": NIGHT, **more})


def smile(expiry=NEW_YEAR, iv=0.6):
    return [Option(market=f"bybit:{strike}", side=Side.PUT if strike < 100 else Side.CALL, strike=float(strike),
                   expiry=expiry, forward=100.0, iv=iv) for strike in range(80, 125, 5)]


class Odds(unittest.TestCase):
    def setUp(self):
        self.t = terminal(other=[], bybit=[market("bybit:BTCUSDT", "crypto:BTC"),
                                           market("bybit:options/BTC", "crypto:BTC", "options")])
        self.t.sources["bybit"].contracts = {"bybit:options/BTC": smile()}

    def ask(self, *questions, by="2026-12-31", **more):
        self.t.sources["other"].asked = {"crypto:BTC": list(questions)}
        return self.t.odds("BTC", by=by, **more)

    def lines(self, *lines, pays_on=PaysOn.TOUCH, **more):
        return self.ask(question(list(lines), pays_on), **more)["questions"][0]["lines"]

    def test_without_a_date_it_counts_what_ends_on_each_one(self):
        answer = self.ask(question([line(0.5, above=110.0)]), question([line(0.5, above=100.0)] * 3, PaysOn.SETTLE),
                          question([line(0.5, above=100.0)], PaysOn.SETTLE, CHRISTMAS, "bybit"), by=None)
        self.assertEqual(answer["dates"], [{"by": "2026-12-25", "settle": 1, "sources": ["bybit"]},
                                           {"by": "2026-12-31", "touch": 1, "settle": 3, "sources": ["other"]}])

    def test_venues_that_end_seconds_apart_share_a_date(self):
        ends = [from_iso(when) for when in ("2027-01-01T00:00:00Z", "2027-01-01T04:59:59Z", "2027-01-01T05:00:00Z")]
        answer = self.ask(*[question([line(0.5, above=110.0)], ends=end) for end in ends])
        self.assertEqual([row["ends"][-9:] for row in answer["questions"]], ["00:00:00Z", "04:59:59Z", "05:00:00Z"])

    def test_a_date_with_nothing_on_it_gets_the_real_ones(self):
        with self.assertRaises(TerminalError) as caught:
            self.ask(question([line(0.5, above=110.0)]), by="2026-12-30")
        self.assertEqual((caught.exception.code, caught.exception.details["choices"]), ("which_date", ["2026-12-31"]))

    def test_what_has_already_ended_is_left_out(self):
        answer = self.ask(question([line(0.5, above=110.0)], ends=NIGHT - 1), by=None)
        self.assertIn("any open right now", answer["missing"][0]["why"])

    def test_only_touches_or_only_settles(self):
        both = question([line(0.5, above=110.0)]), question([line(0.5, above=100.0)], PaysOn.SETTLE)
        self.assertEqual([row["pays_on"] for row in self.ask(*both, pays_on="settle")["questions"]], ["settle"])

    def test_prices_too_far_apart_have_no_chance(self):
        """An empty market sits at 0.003 and 0.997, and the middle of that isn't a 50% chance."""
        answer = self.ask(question([line(0.5, above=110.0, gap=0.994), Line(market="other:2", above=120.0)]))
        self.assertEqual([row["chance"] for row in answer["questions"][0]["lines"]], [None, None])
        self.assertIn("2 of the 2 lines", answer["warnings"][0])

    def test_no_buyers_at_all_means_a_low_chance(self):
        self.assertEqual(self.lines(Line(market="other:1", above=120.0, ask=0.02))[0]["chance"], 0.01)

    def test_keeps_the_least_certain_lines_or_the_ones_you_name(self):
        lines = [line(chance, above=level) for level, chance in ((105.0, 0.75), (110.0, 0.45), (115.0, 0.2), (120.0, 0.05))]
        self.assertEqual([row["above"] for row in self.lines(*lines, lines=2)], [105.0, 110.0])
        self.assertEqual([row["above"] for row in self.lines(*lines, lines=2, around=119.0)], [115.0, 120.0])
        self.assertEqual(self.ask(question(lines), lines=3)["questions"][0]["lines_left_out"], 1)

    def test_what_options_say(self):
        """Black's formula gives the chance of ending above a level directly, so work it out that way too."""
        moves = 0.6 * sqrt((DECEMBER - NIGHT) / (365 * 86400))
        above = erfc((log(110 / 100) + moves**2 / 2) / moves / sqrt(2)) / 2
        settle = self.lines(line(0.2, above=110.0), line(0.2, below=90.0), line(0.5, above=90.0, below=110.0),
                            pays_on=PaysOn.SETTLE)
        said = {(row.get("above"), row.get("below")): row["options_chance"] for row in settle}
        self.assertAlmostEqual(said[110.0, None], above, delta=0.001)
        self.assertAlmostEqual(sum(said.values()), 1, delta=0.002)
        touch = {row.get("above") or row.get("below"): row["options_chance"]
                 for row in self.lines(line(0.3, above=110.0), line(0.3, below=90.0))}
        self.assertEqual(touch, {110.0: round(said[110.0, None] * 2, 3), 90.0: round(said[None, 90.0] * 2, 3)})

    def test_options_say_nothing_past_their_last_strike(self):
        self.assertIsNone(self.lines(line(0.01, above=130.0))[0]["options_chance"])

    def test_options_say_nothing_about_a_level_the_price_is_already_past(self):
        self.assertIsNone(self.lines(line(0.99, above=95.0))[0]["options_chance"])

    def test_options_that_expire_at_another_time_arent_used(self):
        self.t.sources["bybit"].contracts = {"bybit:options/BTC": smile(CHRISTMAS)}
        answer = self.ask(question([line(0.3, above=110.0, counting_since=NIGHT)]))
        self.assertNotIn("options_chance", answer["questions"][0]["lines"][0])
        self.assertIn("close enough", answer["missing"][0]["why"])

    def test_the_answer_says_which_options_it_used(self):
        self.assertEqual(self.ask(question([line(0.3, above=110.0)]))["questions"][0]["options_used"],
                         "bybit:options/BTC expiring 2027-01-01T08:00:00Z")

    def test_says_when_venues_are_decided_by_different_prices(self):
        same, other = question([line(0.3, above=110.0)]), question([line(0.3, above=110.0)], decided_by="Another price")
        self.assertFalse(any("decided by" in warning for warning in self.ask(same, same)["warnings"]))
        self.assertTrue(any("decided by" in warning for warning in self.ask(same, other)["warnings"]))

    def test_says_when_a_touch_doesnt_say_when_it_starts(self):
        self.assertIn("start to count", self.ask(question([line(0.3, above=110.0)]))["missing"][0]["what"])
        started = line(0.3, above=110.0, counting_since=NIGHT)
        answer = self.ask(question([started]))
        self.assertEqual(answer["missing"], [])
        self.assertEqual(answer["questions"][0]["lines"][0]["counting_since"], "2026-12-22T08:22:00Z")

    def test_the_fed_has_odds_without_having_a_price(self):
        decision = Line(market="other:1", outcome="No change", bid=0.14, ask=0.15)
        self.t.sources["other"].asked = {"rate:FED": [question([decision], PaysOn.DECISION)]}
        answer = self.t.odds("fed", by="2026-12-31")
        self.assertEqual(answer["questions"][0]["lines"],
                         [{"market": "other:1", "outcome": "No change", "chance": 0.145, "bid": 0.14, "ask": 0.15}])
        self.assertEqual(answer["missing"], [])

    def test_says_when_a_venue_doesnt_say_how_old_its_prices_are(self):
        answer = self.ask(question([line(0.3, above=110.0, counting_since=NIGHT)], time=None))
        self.assertEqual([item["what"] for item in answer["missing"]], ["how old the prices on other are"])
        self.assertNotIn("age_seconds", answer["questions"][0])

    def test_one_venue_being_down_doesnt_hide_the_others(self):
        self.t.catalog.markets()
        self.t.sources["bybit"].down = True
        answer = self.ask(question([line(0.3, above=110.0, counting_since=NIGHT)]))
        self.assertEqual(len(answer["questions"]), 1)
        self.assertEqual({item["what"] for item in answer["missing"]}, {"odds from bybit", "options on bybit:options/BTC"})

    def test_a_source_that_answers_again_isnt_still_called_broken(self):
        self.t.catalog.markets()
        for source in self.t.sources.values():
            source.down = True
        self.ask(by=None)
        self.assertEqual([row["ready"] for row in self.t.status()["sources"]], [False, False])
        for source in self.t.sources.values():
            source.down = False
        self.ask(question([line(0.3, above=110.0)]))
        self.assertEqual([row["ready"] for row in self.t.status()["sources"]], [True, True])
