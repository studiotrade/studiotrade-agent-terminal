"""Every line has to come with its own rules, end and age. These go all the way from a venue's answer to ours."""

import unittest

from agent_terminal.sources import hyperliquid, kalshi, polymarket

from .fakes import NIGHT, market, terminal

PERP = "hyperliquid:BTC"
YEAR_END = "2027-01-01T04:59:59Z"
TRIMMED = "The top and bottom 20% are removed.\n\nIf there's no data, it resolves to No."


def ends_below(level):
    return f"If the price of BTC is ever below ${level}.00, then the market resolves to Yes."


def on_kalshi(level, **more):
    return {"ticker": f"BTC-{level}", "status": "active", "rules_primary": ends_below(level), "rules_secondary": TRIMMED,
            "yes_sub_title": "", "floor_strike": None, "cap_strike": level, "open_time": "2026-12-04T18:40:00Z",
            "close_time": YEAR_END, "yes_bid_dollars": "0.2300", "yes_ask_dollars": "0.2400", **more}


def on_polymarket(name, rules, **more):
    return {"slug": name, "groupItemTitle": name, "question": "Will it hit that?", "description": rules,
            "createdAt": "2026-12-01T05:07:00Z", "updatedAt": "2026-12-22T08:21:58Z", "closed": False,
            "acceptingOrders": True, "bestBid": 0.24, "bestAsk": 0.26, **more}


def full_rules(question, line):
    """What a reader ends up with for one line: its own part, then the part it shares."""
    parts = line.get("rules"), question.get("rules"), question.get("rest_of_rules")
    return "\n\n".join(part for part in parts if part)


class OwnRules(unittest.TestCase):
    def setUp(self):
        self.t = terminal(hyperliquid=[market(PERP, "crypto:BTC", unit="USD")])
        self.t.sources["hyperliquid"].questions = lambda asset, markets: None

    def ask(self, by="2026-12-31", **more):
        return self.t.odds("BTC", by=by, **more)["questions"]

    def kalshi(self, *markets):
        def fetch(url):
            return {"events": [{"title": "How low?", "markets": markets}] if url.endswith("KXBTCMINMON") else []}
        self.t.sources["kalshi"] = kalshi.Source({}, fetch)

    def polymarket(self, *markets, ends="2027-01-01T05:00:00Z"):
        event = {"title": "What price will Bitcoin hit in December?", "endDate": ends,
                 "resolutionSource": "https://www.binance.com/en/trade/BTC_USDT", "markets": list(markets)}
        self.t.sources["polymarket"] = polymarket.Source(
            {}, lambda url: {"events": [event] if url.endswith("hit-price") else []})

    def hyperliquid(self, *levels, times=(4000, 4000)):
        outcomes = [{"outcome": place, "name": "template:priceTouch",
                     "description": f"perp:BTC|target:{level}|time:20270101-0000"} for place, level in enumerate(levels)]
        books = {f"#{place * 10}": time for place, time in enumerate(times)}

        def fetch(url, body):
            return {"outcomeMeta": lambda: {"outcomes": outcomes},
                    "metaAndAssetCtxs": lambda: [{"universe": [{"name": "BTC"}]}, [{"markPx": "47000"}]],
                    "l2Book": lambda: {"time": books[body["coin"]], "levels": [[{"px": "0.2", "sz": "1"}],
                                                                               [{"px": "0.22", "sz": "1"}]]}}[body["type"]]()
        source = hyperliquid.Source({}, fetch)
        source.now = self.t.clock
        rows, self.t.sources["hyperliquid"] = self.t.sources["hyperliquid"].rows, source
        source.markets = lambda: rows

    def test_the_one_line_you_ask_for_has_its_own_rules(self):
        """The first one listed used to lend its rules to the rest, even when it wasn't shown."""
        high, low = "Yes if a candle's High reaches it.", "Yes if a candle's Low reaches it."
        for list_them, expected in ((lambda: self.kalshi(on_kalshi(17500), on_kalshi(40000)),
                                     f"{ends_below(40000)}\n\n{TRIMMED}"),
                                    (lambda: self.polymarket(on_polymarket("↑ 60,000", high),
                                                             on_polymarket("↓ 40,000", low)), low),
                                    (lambda: self.hyperliquid(55000, 40000), "perp:BTC|target:40000|time:20270101-0000")):
            self.setUp()
            list_them()
            with self.subTest(expected):
                shown = [(question, line) for question in self.ask(lines=1, around=40000.0) for line in question["lines"]
                         if line.get("below") == 40000]
                self.assertEqual([full_rules(*pair) for pair in shown], [expected])

    def test_side_by_side_each_keeps_its_own_and_what_they_share_is_said_once(self):
        self.kalshi(on_kalshi(17500), on_kalshi(40000))
        question, = self.ask()
        self.assertEqual([line["rules"] for line in question["lines"]], [ends_below(17500), ends_below(40000)])
        self.assertEqual((question["rest_of_rules"], "rules" in question), (TRIMMED, False))

    def test_a_different_ending_isnt_shared_even_when_the_start_is(self):
        self.kalshi(on_kalshi(17500, rules_primary="Yes if it's below."),
                    on_kalshi(40000, rules_primary="Yes if it's below.", rules_secondary="A quick spike counts."))
        question, = self.ask()
        self.assertEqual([line["rules"] for line in question["lines"]],
                         [f"Yes if it's below.\n\n{TRIMMED}", "Yes if it's below.\n\nA quick spike counts."])
        self.assertNotIn("rest_of_rules", question)

    def test_rules_that_only_add_to_anothers_arent_mistaken_for_the_same(self):
        self.kalshi(on_kalshi(17500, rules_primary="Yes if it's below."),
                    on_kalshi(40000, rules_primary="Not on a holiday.\n\nYes if it's below."))
        question, = self.ask()
        self.assertEqual([full_rules(question, line) for line in question["lines"]],
                         [f"Yes if it's below.\n\n{TRIMMED}", f"Not on a holiday.\n\nYes if it's below.\n\n{TRIMMED}"])

    def test_each_line_has_its_own_end(self):
        """Kalshi's lines were all given the latest end."""
        self.kalshi(on_kalshi(17500, close_time="2026-12-26T04:59:59Z"), on_kalshi(40000))
        self.assertEqual([(question["ends"], [line["below"] for line in question["lines"]])
                          for by in ("2026-12-25", "2026-12-31") for question in self.ask(by=by)],
                         [("2026-12-26T04:59:59Z", [17500]), (YEAR_END, [40000])])

    def test_a_line_polymarket_gives_two_ends_stays_until_the_later_one_and_says_so(self):
        """One market said 30 December while its rules and its event said the 31st. It mustn't vanish while it's open."""
        self.polymarket(on_polymarket("↑ 60,000", "Yes until 31 December, 23:59 ET.", endDate="2026-12-31T05:00:00Z"),
                        on_polymarket("↓ 40,000", "Yes.", endDate="2027-01-01T04:59:00Z"),
                        on_polymarket("↓ 30,000", "Yes.", endDate="2027-01-02T04:59:00Z"),
                        on_polymarket("↓ 20,000", "Yes.", endDate="2026-12-31T00:00:00Z"))
        shown = {line["market"].split()[-1]: (line.get("ends", question.get("ends")), line.get("may_end_earlier"))
                 for day in ("2026-12-31", "2027-01-01") for question in self.ask(by=day) for line in question["lines"]}
        self.assertEqual(shown, {"60,000": ("2027-01-01T05:00:00Z", "2026-12-31T05:00:00Z"),
                                 "40,000": ("2027-01-01T05:00:00Z", None),
                                 "30,000": ("2027-01-02T04:59:00Z", "2027-01-01T05:00:00Z"),
                                 "20,000": ("2027-01-01T05:00:00Z", None)})

    def test_each_line_has_its_own_age(self):
        """An hour-old price used to look two seconds old beside a newer one."""
        self.polymarket(on_polymarket("↑ 60,000", "Yes."),
                        on_polymarket("↓ 40,000", "Yes.", updatedAt="2026-12-22T07:22:00Z"))
        ages = {line["market"]: line.get("age_seconds", question.get("age_seconds"))
                for question in self.ask() for line in question["lines"]}
        self.assertEqual(ages, {"polymarket:↑ 60,000": 2, "polymarket:↓ 40,000": 3600})
        self.setUp()
        self.hyperliquid(55000, 40000, times=((NIGHT - 1) * 1000, (NIGHT - 90) * 1000))
        question, = self.ask()
        self.assertEqual([line["age_seconds"] for line in question["lines"]], [90, 1])

    def test_who_decides_belongs_to_the_line_too(self):
        page = "https://www.bybit.com/en/trade/spot/BTC/USDT"
        self.polymarket(on_polymarket("↑ 60,000", "Yes."), on_polymarket("↓ 40,000", "Yes.", resolutionSource=page))
        decided = {line["market"]: line.get("decided_by", question.get("decided_by"))
                   for question in self.ask() for line in question["lines"]}
        self.assertEqual(decided, {"polymarket:↑ 60,000": "binance.com/en/trade/BTC_USDT",
                                   "polymarket:↓ 40,000": "bybit.com/en/trade/spot/BTC/USDT"})

    def test_no_buyer_means_no_chance(self):
        """With nobody buying, half of what a seller asks isn't what anybody thinks the odds are."""
        self.kalshi(on_kalshi(40000, yes_bid_dollars="0.0000", yes_ask_dollars="0.0100"))
        line = self.ask()[0]["lines"][0]
        self.assertEqual((line["bid"], line["ask"], line["chance"]), (None, 0.01, None))
