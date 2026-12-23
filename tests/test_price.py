import unittest

from agent_terminal.model import from_iso

from .fakes import CLOSED_AT, MIDDAY, TESLA, market, terminal


class Price(unittest.TestCase):
    def test_the_tesla_question(self):
        """A live perp against a share that last traded eleven hours ago has to come with a warning."""
        t = terminal(shares=(400.0, CLOSED_AT), **TESLA)
        t.sources["bybit"].prices = {"bybit:TSLAUSDT": 396.0}
        t.sources["other"].prices = {"other:TSLA": 398.0}
        answer = t.price("TSLA")
        self.assertEqual((answer["real"]["price"], answer["real"]["session"]), (400.0, "closed"))
        self.assertEqual([row["vs_real_pct"] for row in answer["markets"]], [-1.0, -0.5])
        self.assertIn("The US market is closed. The real share price is 11 hours old", " ".join(answer["warnings"]))
        self.assertIn("2026-12-22T14:30:00Z", " ".join(answer["warnings"]))

    def test_open_interest_is_shown_where_there_is_any(self):
        t = terminal(**TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        t.sources["bybit"].open_interest = {"bybit:TSLAUSDT": 1234.6}
        self.assertEqual([row.get("open_interest_usd") for row in t.price("TSLA")["markets"]], [1235, None])

    def test_a_wide_market_comes_with_a_warning(self):
        t = terminal(**TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        t.sources["other"].half_gap = 0.02
        wide = [warning for warning in t.price("TSLA")["warnings"] if "between buyers and sellers" in warning]
        self.assertEqual(wide, ["other:TSLA has a 4.1% gap between buyers and sellers, so its price is a guess."])

    def test_no_closed_warning_when_the_market_is_open(self):
        t = terminal(MIDDAY, shares=(400.0, MIDDAY - 3), **TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        self.assertEqual(t.price("TSLA")["warnings"],
                         ["USDT is counted as one dollar, because no source has a price for it right now."])

    def test_says_when_the_real_share_is_missing(self):
        t = terminal(shares=(400.0, CLOSED_AT, False), **TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        answer = t.price("TSLA")
        self.assertNotIn("real", answer)
        self.assertEqual(answer["missing"], [{"what": "the real share price", "why": "Needs a key"}])
        self.assertIn("The US market is closed", answer["warnings"][0])

    def test_after_hours_isnt_called_closed(self):
        evening = from_iso("2026-12-22T23:00:00Z")
        for key, says in ((True, "The real share price is 15 minutes old"), (False, "no real share price here")):
            t = terminal(evening, shares=(400.0, evening - 900, key), **TESLA)
            t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
            answer = t.price("TSLA")
            self.assertIn("after-hours trading is on", answer["warnings"][0])
            self.assertIn(says, answer["warnings"][0])
            self.assertEqual(answer.get("real", {}).get("session"), "after_hours" if key else None)

    def test_says_when_theres_nothing_real_to_compare_with(self):
        listed = {"bybit:XAUUSDT": "commodity:GOLD", "bybit:US500USDT": "index:SP500", "bybit:BTCUSDT": "crypto:BTC"}
        t = terminal(bybit=[*(market(id, asset) for id, asset in listed.items()),
                            market("bybit:DVOL", "index:DVOL", "index")])
        t.sources["bybit"].prices = dict.fromkeys([*listed, "bybit:DVOL"], 100.0)
        for asset, missing in (("commodity:GOLD", 1), ("index:SP500", 1), ("crypto:BTC", 0), ("index:DVOL", 0)):
            self.assertEqual(len(t.price(asset)["missing"]), missing, asset)
        self.assertIn("which futures month", t.price("gold")["missing"][0]["why"])

    def test_doesnt_suggest_a_us_key_for_a_korean_share(self):
        t = terminal(shares=(400.0, CLOSED_AT, False), bybit=[market("bybit:HYNIXUSDT", "stock:000660", region="KR")])
        t.sources["bybit"].prices = {"bybit:HYNIXUSDT": 800.0}
        self.assertEqual(t.price("000660")["missing"][0]["why"], "No connected source covers KR shares.")

    def test_one_venue_down_doesnt_hide_the_others(self):
        t = terminal(**TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        t.price("TSLA")
        t.sources["other"].down = True
        answer = t.price("TSLA")
        self.assertEqual([row["market"] for row in answer["markets"]], ["bybit:TSLAUSDT"])
        gone = answer["missing"][0]
        self.assertEqual((gone["what"], gone["last_seen"]["price"]), ("price on other:TSLA", 398.0))

    def test_a_venue_missing_from_the_start_is_reported_and_tried_again(self):
        t = terminal(**TESLA)
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:TSLAUSDT": 396.0}, {"other:TSLA": 398.0}
        t.sources["other"].down = True
        self.assertIn("markets on other", str(t.price("TSLA")["missing"]))
        t.sources["other"].down = False
        t.clock.now += 61
        self.assertEqual(len(t.price("TSLA")["markets"]), 2)

    def test_old_price_is_flagged(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        t.sources["bybit"].prices, t.sources["bybit"].ages = {"bybit:BTCUSDT": 5e4}, {"bybit:BTCUSDT": 600}
        self.assertEqual(t.price("BTC")["warnings"], ["bybit:BTCUSDT is old: 10 minutes"])

    def test_same_ticker_different_thing(self):
        """Two tokens can share a ticker. Prices that far apart need a warning, even with only two to compare."""
        t = terminal(bybit=[market("bybit:PRLUSDT", "crypto:PRL")], other=[market("other:PRL", "crypto:PRL")])
        t.sources["bybit"].prices, t.sources["other"].prices = {"bybit:PRLUSDT": 0.05}, {"other:PRL": 1.4}
        answer = t.price("PRL")
        self.assertIn("may not track the same thing", answer["warnings"][0])
        self.assertEqual({row["link"] for row in answer["markets"]}, {"ticker_only"})
        t.sources["other"].prices = {"other:PRL": 0.0501}
        self.assertEqual({row["link"] for row in t.price("PRL")["markets"]}, {"ticker_and_price"})
