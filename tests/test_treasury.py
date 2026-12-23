import unittest
from datetime import datetime
from unittest import mock

from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import Kind, Market, from_iso, iso
from agent_terminal.sources import treasury
from agent_terminal.sources.hyperliquid import Source as Hyperliquid
from agent_terminal.sources.treasury import API, Source
from tests.fakes import market, terminal

HEADER = 'Date,"1 Mo","1.5 Month","3 Mo","2 Yr","10 Yr","10 Yr Real"\n'
FILES = {2026: HEADER + "12/21/2026,4.31,4.38,4.45,4.86,5.02,9\n12/18/2026,4.30,,4.44,4.85,,9\n",
         2025: HEADER + "12/31/2025,3.74,,3.67,3.47,4.18,9\n12/30/2025,3.73,,3.66,3.46,4.17,9\n"}


class Site:
    """The Treasury's website, with the years it has pages for."""

    def __init__(self, files):
        self.files, self.asked = files, []

    def __call__(self, url):
        assert url.startswith(API)
        year = int(url[len(API):].split("/")[0])
        self.asked.append(year)
        assert len(self.asked) < 50, "it never stops asking"
        if year not in self.files:
            raise TerminalError("not_found", "home.treasury.gov answered 404.")
        return self.files[year]


def source(files=FILES, year=2026):
    made = Source({}, Site(files))
    made._this_year = lambda: year
    return made


def listed(made, name):
    return next(m for m in made.markets() if m.id == name)


class Treasury(unittest.TestCase):
    def setUp(self):
        blocked = mock.patch("agent_terminal.net._opener.open", side_effect=AssertionError("a test used the internet"))
        blocked.start()
        self.addCleanup(blocked.stop)

    def test_lists_each_length_and_skips_columns_it_doesnt_know(self):
        self.assertEqual([m.asset for m in source().markets()],
                         ["yield:US1M", "yield:US6W", "yield:US3M", "yield:US2Y", "yield:US10Y"])
        same = {"source": "treasury", "kind": "official", "unit": "percent", "link": "confirmed"}
        self.assertEqual((listed(source(), "treasury:6W"), listed(source(), "treasury:10Y")), (
            Market(id="treasury:6W", symbol="1.5 Month", asset="yield:US6W", name="US 1.5-month Treasury yield", **same),
            Market(id="treasury:10Y", symbol="10 Yr", asset="yield:US10Y", name="US 10-year Treasury yield", **same)))

    def test_what_it_asks_for_by_the_year_in_new_york(self):
        """On New Year's Eve there, it's already next year in London."""
        class Now(datetime):
            @classmethod
            def now(cls, zone):
                return cls.fromtimestamp(from_iso("2027-01-01T03:00:00Z"), zone)

        fetch = mock.Mock(return_value=FILES[2026])
        with mock.patch.object(treasury, "datetime", Now):
            Source({}, fetch).markets()
        fetch.assert_called_once_with(
            "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all"
            "?type=daily_treasury_yield_curve&field_tdr_date_value=2026&_format=csv")

    def test_the_newest_yield_has_the_time_it_was_worked_out(self):
        made = source()
        quote = made.quote(listed(made, "treasury:2Y"))
        self.assertEqual((quote.price, iso(quote.time), quote.time_from), (4.86, "2026-12-21T20:30:00Z", "published"))

    def test_a_blank_day_is_left_out_and_older_years_fill_in(self):
        made = source()
        days = made.history(listed(made, "treasury:10Y"), "1d", 3)
        self.assertEqual([(iso(day.time)[:10], day.close) for day in days],
                         [("2025-12-30", 4.17), ("2025-12-31", 4.18), ("2026-12-21", 5.02)])
        self.assertEqual([day.close for day in made.history(listed(made, "treasury:10Y"), "1d", 2)], [4.18, 5.02])

    def test_it_goes_no_further_back_than_it_has_to_or_than_there_are_figures(self):
        made = source({year: HEADER + f"12/21/{year},1,2,3,4,5,9\n" for year in range(1990, 2027)})
        ten_years = listed(made, "treasury:10Y")
        for ask, years in ((lambda: made.quote(ten_years), [2026]),
                           (lambda: made.history(ten_years, "1d", 1000), list(range(2026, 1989, -1)))):
            made.fetch.asked.clear()
            ask()
            self.assertEqual(made.fetch.asked, years)

    def test_new_year_before_the_first_figure(self):
        made = source(year=2027)
        self.assertEqual(made.quote(listed(made, "treasury:10Y")).price, 5.02)

    def test_a_page_that_moved_is_an_error_and_not_a_search_back_to_1990(self):
        made = source({})
        with self.assertRaises(TerminalError):
            made.markets()
        self.assertEqual(made.fetch.asked, [2026, 2025])

    def test_a_site_that_cant_be_reached_doesnt_pass_last_years_yield_off_as_new(self):
        def fetch(url):
            if "/2027/" in url:
                raise TerminalError("unreachable", "Couldn't reach home.treasury.gov")
            return FILES[2026]
        made = Source({}, fetch)
        made._this_year = lambda: 2027
        with self.assertRaises(TerminalError) as caught:
            made.quote(listed(source(), "treasury:10Y"))
        self.assertEqual(caught.exception.code, "unreachable")

    def test_what_it_cant_answer_is_an_error(self):
        made = source()
        ten_years = listed(made, "treasury:10Y")
        for ask, code, words in ((source({2026: "<html>\nSorry\n</html>"}).markets, "source_error", "isn't its table"),
                                 (source({2026: ""}).markets, "source_error", "isn't its table"),
                                 (lambda: made.history(ten_years, "1h", 3), "not_available", "1h history")):
            with self.assertRaisesRegex(TerminalError, words) as caught:
                ask()
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(caught.exception.details, {"intervals": ["1d"]})


class Yields(unittest.TestCase):
    def setUp(self):
        perp = market("hyperliquid:para:10Y", "yield:US10Y")
        self.t = terminal(hyperliquid=[perp])
        self.t.sources["hyperliquid"].prices[perp.id] = 5.12
        self.t.sources["treasury"] = source()
        self.t.catalog = type(self.t.catalog)(self.t)

    def test_hyperliquid_files_its_yields_with_the_official_ones(self):
        made = Hyperliquid({}, None)._market("para:10Y", {"category": "rates", "keywords": ["treasury", "yields"]})
        self.assertEqual(made.asset, "yield:US10Y")

    def test_a_perp_is_compared_with_the_official_yield_in_points(self):
        for asked in ("10Y", "US10Y", "10-year"):
            answer = self.t.price(asked)
            self.assertEqual((answer["real"]["market"], answer["real"]["kind"]), ("treasury:10Y", Kind.OFFICIAL))
            row = answer["markets"][0]
            self.assertEqual(row["vs_official_points"], 0.1)
            self.assertNotIn("vs_real_pct", row)
            self.assertIn("gains when the yield rises", " ".join(answer["warnings"]))
            self.assertIn("once a business day", " ".join(answer["warnings"]))

    def test_a_published_day_is_complete_and_only_has_a_close(self):
        self.t.clock.now = from_iso("2026-12-21T22:00:00Z")
        row = self.t.history("10Y", limit=1)["rows"][0]
        self.assertEqual(row, {"time": "2026-12-21T00:00:00Z", "close": 5.02, "complete": True})

    def test_hourly_history_comes_from_the_perp_and_says_so(self):
        answer = self.t.history("10Y", "1h", 2)
        self.assertEqual(answer["market"], "hyperliquid:para:10Y")
        self.assertIn("It isn't the official figure.", answer["warnings"][0])

    def test_you_cant_trade_or_watch_an_official_figure(self):
        for ask in (lambda: self.t.book("US2Y"), lambda: watch.add(self.t, "US2Y", 9, None)):
            with self.assertRaises(TerminalError):
                ask()
