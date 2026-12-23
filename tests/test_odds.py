import unittest
from dataclasses import replace
from functools import partial
from math import erfc, exp, log, pi, sqrt

from agent_terminal import model
from agent_terminal.errors import TerminalError
from agent_terminal.model import Option, PaysOn, Question, Side, from_iso

from .fakes import NIGHT, market, terminal

DECEMBER, CHRISTMAS = from_iso("2027-01-01T05:00:00Z"), from_iso("2026-12-25T08:00:00Z")
NEW_YEAR = from_iso("2027-01-01T08:00:00Z")
Line = partial(model.Line, ends=DECEMBER, decided_by="An invented price", time=NIGHT)


def line(chance, above=None, below=None, gap=0.02, **more):
    return Line(market="other:1", above=above, below=below, bid=chance - gap / 2, ask=chance + gap / 2, **more)


def question(lines, pays_on=PaysOn.TOUCH, ends=DECEMBER, source="other", **every_line):
    return Question(source=source, title="What will it hit?", pays_on=pays_on,
                    lines=[replace(line, ends=ends, **every_line) for line in lines])


def smile(expiry=NEW_YEAR, iv=0.6, rising=0.0):
    return [Option(market=f"bybit:{strike}", side=Side.PUT if strike < 100 else Side.CALL, strike=float(strike),
                   expiry=expiry, forward=100.0, iv=iv + rising * (strike - 100)) for strike in range(80, 125, 5)]


class Odds(unittest.TestCase):
    maxDiff = None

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

    def test_a_missing_side_means_no_chance_is_given(self):
        for side in ({"ask": 0.02}, {"bid": 0.98}):
            self.assertIsNone(self.lines(Line(market="other:1", above=120.0, **side))[0]["chance"])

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

    def test_one_price_with_no_time_is_enough_to_say_so(self):
        """The line that has a time keeps its age, and it isn't lent to the one that doesn't."""
        lines = [line(0.3, above=110.0, counting_since=NIGHT), line(0.4, above=105.0, counting_since=NIGHT, time=None)]
        answer = self.ask(Question(source="other", title="What will it hit?", pays_on=PaysOn.TOUCH, lines=lines))
        self.assertEqual([item["what"] for item in answer["missing"]], ["how old the prices on other are"])
        self.assertEqual([row.get("age_seconds") for row in answer["questions"][0]["lines"]], [None, 0])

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

    def test_a_source_that_answers_about_options_isnt_still_called_broken(self):
        self.t.catalog.markets()
        self.t.note("bybit", TerminalError("unreachable", "Couldn't reach bybit"))
        self.t.sources["bybit"].questions = lambda asset, markets: None
        self.ask(question([line(0.3, above=110.0)]))
        self.assertEqual([row["ready"] for row in self.t.status()["sources"]], [True, True])

    def test_having_no_odds_is_an_answer_but_not_being_asked_isnt(self):
        self.t.catalog.markets()
        for answer, ready in (([], True), (None, False)):
            with self.subTest(answer):
                self.t.note("bybit", TerminalError("unreachable", "Couldn't reach bybit"))
                self.t.sources["bybit"].questions = lambda asset, markets, answer=answer: answer
                self.t.odds("BTC")
                self.assertEqual({row["source"]: row["ready"] for row in self.t.status()["sources"]}["bybit"], ready)

    def test_the_whole_answer(self):
        full = line(0.3, above=110.0, counting_since=NIGHT, bid_size=5.0, ask_size=7.0, volume_24h_usd=900.0)
        answer = self.ask(question([full, line(0.5, above=125.0, counting_since=NIGHT)], rules="Any trade counts",
                                   time=NIGHT - 30.26))
        chance = answer["questions"][0]["lines"][0].pop("options_chance")
        self.assertTrue(0 < chance < 0.5)
        self.assertEqual(answer, {
            "asked": "2026-12-22T08:22:00Z", "asset": "crypto:BTC", "by": "2026-12-31", "questions": [{
                "source": "other", "question": "What will it hit?", "pays_on": "touch", "ends": "2027-01-01T05:00:00Z",
                "decided_by": "An invented price", "rules": "Any trade counts", "age_seconds": 30.3,
                "options_used": "bybit:options/BTC expiring 2027-01-01T08:00:00Z", "options_age_seconds": 0, "lines": [
                    {"market": "other:1", "above": 110.0, "chance": 0.3, "bid": 0.29, "ask": 0.31, "bid_size": 5.0,
                     "ask_size": 7.0, "volume_24h_usd": 900.0, "counting_since": "2026-12-22T08:22:00Z"},
                    {"market": "other:1", "above": 125.0, "chance": 0.5, "bid": 0.49, "ask": 0.51, "options_chance": None,
                     "counting_since": "2026-12-22T08:22:00Z"}]}],
            "warnings": ["options_chance is our estimate from option prices. For a touch it's twice the chance of ending "
                         "beyond the level, which is a rule of thumb. A small gap from chance isn't free money."],
            "missing": []})

    def test_nothing_is_said_about_an_estimate_that_isnt_there(self):
        answer = self.ask(question([line(0.4, above=125.0, counting_since=NIGHT)]))
        self.assertEqual((answer["warnings"], "rules" in answer["questions"][0]), ([], False))

    def test_nothing_open(self):
        answer = self.ask(question([line(0.5, above=110.0)], ends=NIGHT))
        self.assertEqual((answer["asset"], answer["questions"], answer["missing"]), ("crypto:BTC", [], [
            {"what": "odds on crypto:BTC", "why": "No connected source has any open right now"}]))
        self.assertEqual(self.ask(question([line(0.5, above=110.0)]), by=None)["asset"], "crypto:BTC")

    def test_nothing_open_doesnt_speak_for_a_source_that_failed(self):
        self.t.sources["other"].down = True
        answer = self.ask(question([line(0.5, above=110.0)], ends=NIGHT))
        why = [entry["why"] for entry in answer["missing"]]
        self.assertIn("None of the sources that answered has any open right now", why)

    def test_how_many_lines_you_can_ask_for(self):
        for count in (1, 500):
            self.assertEqual(len(self.lines(line(0.3, above=110.0), lines=count)), 1)
        for count in (0, 501):
            with self.assertRaises(TerminalError) as caught:
                self.lines(line(0.3, above=110.0), lines=count)
            self.assertEqual((caught.exception.code, str(caught.exception)),
                             ("bad_lines", "Ask for between 1 and 500 lines"))

    def test_the_least_certain_lines_are_kept_whatever_order_they_come_in(self):
        lines = [Line(market="other:2", above=140.0), line(0.95, above=90.0), line(0.05, above=130.0),
                 line(0.5, above=100.0)]
        self.assertEqual([row["above"] for row in self.lines(*lines, lines=1)], [100.0])
        self.assertEqual([row["above"] for row in self.lines(*lines, lines=3)], [90.0, 100.0, 130.0])

    def test_a_range_is_as_near_as_its_middle(self):
        lines = [line(0.5, above=103.0), line(0.5, above=90.0, below=112.0)]
        self.assertEqual([row["above"] for row in self.lines(*lines, lines=1, around=101.0)], [90.0])

    def test_a_gap_of_fifteen_points_is_too_wide(self):
        lines = self.lines(line(0.5, above=105.0, gap=0.15), line(0.5, above=110.0, gap=0.09))
        self.assertEqual([row["chance"] for row in lines], [None, 0.5])

    def test_a_venue_whose_clock_runs_fast_isnt_from_the_future(self):
        self.assertEqual(self.ask(question([line(0.3, above=110.0)], time=NIGHT + 5))["questions"][0]["age_seconds"], 0)

    def test_what_options_say_between_strikes_that_disagree(self):
        """Volatility rising with the strike makes ending above it less likely, by vega times how fast it rises."""
        self.t.sources["bybit"].contracts = {"bybit:options/BTC": smile(rising=0.01)}
        years, iv = (DECEMBER - NIGHT) / (365 * 86400), 0.725
        moves = iv * sqrt(years)
        up = log(100 / 112.5) / moves + moves / 2
        vega = 100 * exp(-up * up / 2) / sqrt(2 * pi) * sqrt(years)
        expected = erfc((moves - up) / sqrt(2)) / 2 - vega * 0.01
        said = self.lines(line(0.2, above=112.5), pays_on=PaysOn.SETTLE)[0]["options_chance"]
        self.assertAlmostEqual(said, expected, delta=0.001)

    def test_only_options_worth_reading_are_used(self):
        """In-the-money ones hardly trade, some have no volatility, and some are about to expire or long gone."""
        lines = line(0.2, above=112.0), line(0.4, above=102.0)
        clean = [row["options_chance"] for row in self.lines(*lines)]
        noise = [replace(option, side=Side.CALL if option.side == Side.PUT else Side.PUT, iv=3.0) for option in smile()]
        noise += [replace(option, strike=option.strike + 1, iv=None) for option in smile()]
        noise += smile(NIGHT - 86400, iv=5.0) + smile(CHRISTMAS, iv=4.0) + smile(from_iso("2027-03-26T08:00:00Z"), iv=2.0)
        self.t.sources["bybit"].contracts = {"bybit:options/BTC": noise[::-1] + smile()[::-1]}
        row = self.ask(question(list(lines)))["questions"][0]
        self.assertEqual((row["options_used"], [line["options_chance"] for line in row["lines"]]),
                         ("bybit:options/BTC expiring 2027-01-01T08:00:00Z", clean))

    def test_options_on_something_worth_cents_count_like_any_other(self):
        dear, = self.lines(line(0.5, above=110.0))
        self.t.sources["bybit"].contracts = {"bybit:options/BTC": [
            replace(option, forward=0.5, strike=option.strike / 200) for option in smile()]}
        cheap, = self.lines(line(0.5, above=0.55))
        self.assertEqual(cheap["options_chance"], dear["options_chance"])

    def test_options_with_no_forward_price_say_nothing(self):
        self.t.sources["bybit"].contracts = {"bybit:options/BTC": [replace(option, forward=0.0) for option in smile()]}
        said, = self.lines(line(0.5, above=110.0))
        self.assertEqual((said["chance"], said.get("options_chance")), (0.5, None))

    def test_options_say_nothing_at_either_end_of_their_strikes(self):
        lines = [line(0.1, below=80.0), line(0.1, below=75.0), line(0.1, above=120.0), line(0.5, above=75.0, below=110.0)]
        for pays_on in (PaysOn.SETTLE, PaysOn.TOUCH):
            self.assertEqual({row["options_chance"] for row in self.lines(*lines, pays_on=pays_on)}, {None})

    def test_says_which_questions_no_options_fit(self):
        soon = question([line(0.3, above=110.0, counting_since=NIGHT)], ends=from_iso("2026-12-31T06:00:00Z"))
        self.t.sources["bybit"].contracts = {"bybit:options/BTC": smile(from_iso("2027-01-03T12:00:00Z"))}
        late = question([line(0.3, above=110.0, counting_since=NIGHT)])
        answer = self.ask(soon, late)
        self.assertEqual(["options_used" in row for row in answer["questions"]], [False, True])
        self.assertEqual(answer["missing"], [{"what": "options_chance on some of these",
                                              "why": "No options expire close enough to when they end"}])

    def test_what_a_central_bank_will_do(self):
        decision = question([Line(market="other:1", outcome="No change", bid=0.14, ask=0.15)], PaysOn.DECISION)
        for asked, asset in (("fed", "rate:FED"), ("FOMC", "rate:FED"), ("rate:FED", "rate:FED"), ("BOJ", "rate:BOJ"),
                             ("ECB", "rate:ECB"), ("BOE", "rate:BOE"), ("DXY", "index:DXY")):
            self.t.sources["other"].asked = {asset: [decision]}
            answer = self.t.odds(asked, by="2026-12-31", around=3.0)
            self.assertEqual((answer["asset"], len(answer["questions"])), (asset, 1), asked)

    def test_every_venue_that_leaves_something_out_is_named_in_order(self):
        names = ["f", "c", "e", "a", "d", "b"]
        counted = line(0.3, above=120.0, counting_since=NIGHT)
        answer = self.ask(*[question([line(0.3, above=110.0), counted], source=name, time=None) for name in names])
        self.assertEqual(answer["missing"], [
            *[{"what": f"when some touches on {name} start to count", "why": "Its list gives no date, so read its rules"}
              for name in sorted(names)],
            *[{"what": f"how old the prices on {name} are", "why": "It doesn't say"} for name in sorted(names)]])
        answer = self.ask(*[question([counted], source=name) for name in names], by=None)
        self.assertEqual(answer["dates"][0]["sources"], sorted(names))

    def test_a_venue_that_is_down_or_not_set_up(self):
        self.t.catalog.markets()
        self.t.sources["other"].down = True
        answer = self.ask()
        self.assertEqual(answer["missing"][0], {"what": "odds from other", "why": "Couldn't reach other"})
        self.assertIn("Couldn't reach other", self.t.status()["sources"][0]["problem"])
        self.t.sources["bybit"].asked = {"crypto:BTC": [question([line(0.3, above=110.0)], source="bybit")]}
        self.assertEqual(self.t.odds("BTC")["missing"], answer["missing"][:1])
        self.t.sources["bybit"].asked = {}
        self.t.sources["other"].problem = lambda: "Needs a key"
        self.assertEqual([item["what"] for item in self.ask()["missing"]], ["odds on crypto:BTC"])

    def test_options_that_cant_be_reached(self):
        self.t.catalog.markets()
        self.t.sources["bybit"].options = lambda market: (_ for _ in ()).throw(TerminalError("unreachable", "No luck"))
        answer = self.ask(question([line(0.3, above=110.0, counting_since=NIGHT)]))
        self.assertEqual(answer["missing"], [{"what": "options on bybit:options/BTC", "why": "No luck"}])
        self.assertIn("No luck", self.t.status()["sources"][1]["problem"])

    def test_only_the_two_nearest_strikes_count(self):
        def said():
            return self.lines(line(0.2, above=112.0), pays_on=PaysOn.SETTLE)[0]["options_chance"]
        clean, wild = said(), smile()
        for option in wild:
            option.iv = option.iv if option.strike in (110.0, 115.0) else 2.0
        self.t.sources["bybit"].contracts = {"bybit:options/BTC": wild}
        self.assertEqual(said(), clean)

    def test_a_decision_shows_its_outcomes_in_the_venues_order(self):
        outcomes = ["No change", "25 bps cut", "50 bps cut"]
        lines = [Line(market="other:1", outcome=name, bid=0.3, ask=0.32) for name in outcomes]
        self.assertEqual([row["outcome"] for row in self.lines(*lines, pays_on=PaysOn.DECISION)], outcomes)
