import unittest
from datetime import UTC, datetime
from unittest import mock

from agent_terminal.errors import TerminalError
from agent_terminal.model import Candle, Market, Quote, from_iso
from agent_terminal.sources import bis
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


SHORT_NAMES = {"AU": "RBA", "BR": "BCB", "CA": "BOC", "CH": "SNB", "CN": "PBOC", "GB": "BOE", "IN": "RBI", "JP": "BOJ",
               "KR": "BOK", "MX": "BANXICO", "NZ": "RBNZ", "SE": "RIKSBANK", "TR": "CBRT", "XM": "ECB", "ZA": "SARB",
               "HK": "HONG-KONG-SAR"}
SITE = "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/D"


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

    def test_each_country_has_the_right_bank(self):
        rows = [f"{area},,A bank, Central bank policy rates - Hong Kong SAR - Daily,2026-12-15,4\n" for area in SHORT_NAMES]
        listed = source(lambda url: COLUMNS + "".join(rows)).markets()
        self.assertEqual({market.id: (market.symbol, market.asset) for market in listed},
                         {f"bis:{area}": (name, f"rate:{name}") for area, name in SHORT_NAMES.items()})
        self.assertEqual(source().markets()[0], Market(
            id="bis:JP", source="bis", symbol="BOJ", asset="rate:BOJ", kind="official", unit="percent", link="confirmed",
            name="Bank of Japan rate", words="Japan"))

    def test_what_it_asks_for(self):
        """Banks that haven't reported in 180 days are left out, and a month of days gets past any holiday."""
        class Now(datetime):
            @classmethod
            def now(cls, zone):
                return cls.fromtimestamp(NIGHT, zone)

        asked = []
        made = Source({}, lambda url: asked.append(url) or page(url))
        with mock.patch.object(bis, "datetime", Now):
            japan = made.markets()[0]
        self.assertEqual(made.quote(japan), Quote(
            market="bis:JP", time=from_iso("2026-12-15"), time_from="published", last=1.25,
            note="What it measures, from the BIS: From 24 Sep 2026: the call rate"))
        self.assertEqual(made.history(japan, "1d", 5), [
            Candle(time=from_iso("2026-12-14"), close=1), Candle(time=from_iso("2026-12-15"), close=1.25)])
        self.assertEqual(asked, [SITE + "?startPeriod=2026-06-25&lastNObservations=30&format=csv",
                                 SITE + ".JP?lastNObservations=30&format=csv",
                                 SITE + ".JP?lastNObservations=10&detail=dataonly&format=csv"])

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

    def test_what_it_cant_answer_is_an_error(self):
        japan = source().markets()[0]
        for ask, code, words in ((lambda: source().history(japan, "1h", 5), "not_available", "1h history"),
                                 (source(lambda url: "<html>\nSorry\n</html>").markets, "source_error", "isn't its table"),
                                 (lambda: source(lambda url: COLUMNS).quote(japan), "no_price", "nothing recent")):
            with self.assertRaisesRegex(TerminalError, words) as caught:
                ask()
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(caught.exception.details, {"intervals": ["1d"]} if code == "not_available" else {})
