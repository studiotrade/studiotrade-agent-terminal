import unittest
from datetime import UTC, datetime
from unittest import mock

from agent_terminal.errors import TerminalError
from agent_terminal.model import Quote
from agent_terminal.sources.bis import API, Source
from tests.fakes import NIGHT, market, terminal

COLUMNS = "REF_AREA,COMPILATION,SOURCE_REF,TITLE,TIME_PERIOD,OBS_VALUE\n"
ABOUT = {
    "JP": ('"From 24 Sep 2026: the call rate; From 17 Jun 2026 to 23 Sep 2026: something older"', "Bank of Japan", "Japan"),
    "CN": ('"From 20 Aug 2019 onwards: Loan Prime Rate  (1 year): from 1 Jan 1996: lending rate"', "Bank of China", "China"),
    "CH": ("Policy rate", "Swiss National Bank", "Switzerland"),
    "CL": ("Policy rate", "Central Bank of Chile", "Chile"),
    "PH": ("Policy rate", "Bangko Sentral ng Pilipinas ", "Philippines"),
    "US": ("Middle of the range", "US Federal Reserve System", "United States"),
}
DAYS = {
    "JP": [("2026-12-15", "1.25"), ("2026-12-14", "1")], "CN": [("2026-12-18", "3")], "CH": [("2026-12-15", "0")],
    "CL": [("2026-10-19", "4.5")], "PH": [("2026-12-11", "5.5"), ("2026-12-12", "NaN"), ("2026-12-13", "NaN")],
    "US": [("2026-12-15", "4.125")],
}


def page(url):
    assert url.startswith(API) and url.endswith("&format=csv")
    area = url[len(API):].split("?")[0].lstrip(".")
    return COLUMNS + "".join(f"{key},{ABOUT[key][0]},{ABOUT[key][1]}, Central bank policy rates - {ABOUT[key][2]} - Daily,"
                             f"{day},{value}\n" for key in ([area] if area else DAYS) for day, value in DAYS[key])


def source(fetch=page):
    made = Source({}, fetch)
    made._today = lambda: datetime.fromtimestamp(NIGHT, UTC)
    return made


class CentralBanks(unittest.TestCase):
    def setUp(self):
        blocked = mock.patch("agent_terminal.net._opener.open", side_effect=AssertionError("a test used the internet"))
        blocked.start()
        self.addCleanup(blocked.stop)
        self.t = terminal(bybit=[market("bybit:CLUSDT", "commodity:WTI"), market("bybit:DEADUSDT", "crypto:DEAD")])
        self.t.sources["bybit"].prices = {"bybit:CLUSDT": 60.0}
        self.t.sources["bis"] = source()

    def test_a_bank_goes_by_its_short_name_its_full_name_or_its_country(self):
        for name in ("boj", "bank of japan", "rate:BOJ", "bis:JP"):
            self.assertEqual(self.t.price(name)["real"]["price"], 1.25)
        self.assertEqual(self.t.price("chile")["asset"], "rate:CHILE")
        self.assertEqual(self.t.find("switzerland")["found"][0]["asset"], "rate:SNB")

    def test_a_country_code_isnt_mistaken_for_a_ticker(self):
        self.assertEqual(self.t.price("CL")["asset"], "commodity:WTI")

    def test_the_feds_rate_is_left_to_the_new_york_fed(self):
        self.assertNotIn("bis:US", [listed.id for listed in source().markets()])

    def test_it_only_lists_banks_that_reported_in_the_last_180_days(self):
        asked = []
        source(lambda url: asked.append(url) or page(url)).markets()
        self.assertIn("?startPeriod=2026-06-25&", asked[0])

    def test_a_rate_of_zero_is_a_rate_but_a_coin_at_zero_has_no_price(self):
        self.assertEqual(self.t.price("snb")["real"]["price"], 0)
        self.t.sources["bybit"].quote = lambda listed: Quote(market=listed.id, time=NIGHT, last=0.0)
        self.assertEqual(self.t.price("DEAD")["markets"], [])

    def test_days_a_bank_hasnt_reported_are_left_out(self):
        self.assertEqual(self.t.price("philippines")["real"]["time"], "2026-12-11T00:00:00Z")
        self.assertEqual([row["close"] for row in self.t.history("philippines", limit=3)["rows"]], [5.5])

    def test_it_says_which_rate_it_is_and_leaves_out_what_it_used_to_be(self):
        self.assertTrue(self.t.price("pboc")["real"]["note"].endswith("onwards: Loan Prime Rate  (1 year)"))
        self.assertTrue(self.t.price("boj")["real"]["note"].endswith("the call rate"))

    def test_a_late_figure_says_how_late(self):
        self.assertEqual(self.t.price("chile")["warnings"],
                         ["This figure is 64 days old, and the BIS can take over a week to show a change. If there's been a "
                          "decision since 2026-10-19, check the central bank's own site."])
        self.assertIn("This figure is 4 days old, and the BIS can take over a week", self.t.price("pboc")["warnings"][0])

    def test_history_is_oldest_first_and_only_as_long_as_asked(self):
        self.assertEqual([row["close"] for row in self.t.history("boj", limit=2)["rows"]], [1.0, 1.25])
        self.assertEqual([row["close"] for row in self.t.history("boj", limit=1)["rows"]], [1.25])
        with self.assertRaises(TerminalError):
            self.t.history("boj", "1h")

    def test_a_page_that_isnt_the_table_is_an_error(self):
        with self.assertRaisesRegex(TerminalError, "isn't its table"):
            source(lambda url: "<html>\nSorry\n</html>").markets()

    def test_a_bank_with_nothing_recent_is_an_error(self):
        with self.assertRaisesRegex(TerminalError, "nothing recent"):
            source(lambda url: COLUMNS).quote(source().markets()[0])
