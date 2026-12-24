import unittest
from dataclasses import replace

from agent_terminal.errors import TerminalError
from agent_terminal.model import Link
from agent_terminal.names import split_bundle

from .fakes import NIGHT, TESLA, market, terminal

OTHER_NAMES = {
    "commodity:GOLD": "XAU GOLD", "commodity:SILVER": "XAG SILVER", "commodity:PLATINUM": "XPT PLATINUM",
    "commodity:PALLADIUM": "XPD PALLADIUM", "commodity:COPPER": "XCU COPPER", "commodity:WTI": "CL OIL WTIOIL WTI",
    "commodity:BRENT": "BZ BRENTOIL BRENT", "commodity:NATGAS": "GAS NG NATGAS", "index:SP500": "USA500 SPX S&P500 SP500",
    "index:JP225": "NIKKEI JP225", "fx:EURUSD": "EUR EURO EURUSD", "fx:GBPUSD": "GBP POUND GBPUSD",
    "fx:USDJPY": "JPY YEN USDJPY", "fx:USDKRW": "KRW USDKRW", "rate:FED": "FED FOMC", "cash:USDC": "USDC",
    **{f"yield:US{years}Y": f"{years}Y {years}-YEAR US{years}Y" for years in (1, 2, 3, 5, 7, 10, 20, 30)},
    **{f"yield:US{months}M": f"{months}-MONTH US{months}M" for months in (1, 2, 3, 4, 6)},
}
MEANS_SOMETHING_ELSE = ("BONDS COCOA COFFEE CORN COTTON DJI DOW DXY MOVE NDX RUT SOYBEANS SUGAR VIX WHEAT").split()


class Finding(unittest.TestCase):
    def setUp(self):
        self.t = terminal(bybit=[market("bybit:STXUSDT", "crypto:STX"),
                                 market("bybit:STXXUSDT", "stock:STX", name="Seagate Technology", region="US")])

    def test_asks_which_one_when_a_ticker_means_two_things(self):
        with self.assertRaises(TerminalError) as caught:
            self.t.catalog.resolve("STX")
        self.assertEqual(caught.exception.code, "which_one")
        self.assertEqual({c["asset"] for c in caught.exception.details["choices"]}, {"crypto:STX", "stock:STX"})

    def test_exact_names_and_company_names(self):
        for asked, asset in (("stock:STX", "stock:STX"), ("crypto:stx", "crypto:STX"), ("seagate", "stock:STX"),
                             ("bybit:STXUSDT", "crypto:STX")):
            self.assertEqual(self.t.catalog.resolve(asked)[0], asset, asked)

    def test_the_exact_name_wins(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC", name="Bitcoin"),
                            market("bybit:BCHUSDT", "crypto:BCH", name="Bitcoin Cash"),
                            market("bybit:WULFUSDT", "stock:WULF", words="bitcoin miner")])
        self.assertEqual([found["asset"] for found in t.find("bitcoin")["found"]], ["crypto:BTC"])
        self.assertEqual([found["asset"] for found in t.find("bitcoin miner")["found"]], ["stock:WULF"])

    def test_a_full_name_on_one_of_its_markets_is_enough(self):
        t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC"),
                            market("bybit:BCHUSDT", "crypto:BCH", name="Bitcoin Cash")],
                     other=[market("other:BTC", "crypto:BTC", name="Bitcoin")])
        self.assertEqual(t.catalog.resolve("bitcoin")[0], "crypto:BTC")

    def test_the_volatility_index_goes_by_its_short_name(self):
        t = terminal(other=[market("other:B", "index:BTCDVOL", "index"), market("other:E", "index:ETHDVOL", "index")])
        self.assertEqual([t.catalog.resolve(asked)[0] for asked in ("DVOL", "ethdvol")], ["index:BTCDVOL", "index:ETHDVOL"])

    def test_a_market_nobody_explains_doesnt_make_a_ticker_unclear(self):
        t = terminal(bybit=[market("bybit:SOXLUSDT", "stock:SOXL", region="US")],
                     other=[market("other:io:SOXL", "other:SOXL"), market("other:io:OAI", "other:OAI")])
        for asked, asset in (("SOXL", "stock:SOXL"), ("other:SOXL", "other:SOXL"), ("OAI", "other:OAI")):
            self.assertEqual(t.catalog.resolve(asked)[0], asset, asked)
        self.assertEqual({found["asset"] for found in t.find("SOXL")["found"]}, {"stock:SOXL", "other:SOXL"})

    def test_brackets_in_a_name_dont_hide_it(self):
        t = terminal(bybit=[market("bybit:GOOGUSDT", "stock:GOOG", name="Alphabet: (Class C) <GOOG>", region="US")])
        self.assertEqual([t.catalog.resolve(asked)[0] for asked in ("alphabet", "Alphabet Class C")], ["stock:GOOG"] * 2)
        self.assertEqual([found["asset"] for found in t.find("class")["found"]], ["stock:GOOG"])
        self.assertEqual(t.find("???")["found"], [])

    def test_nothing_found(self):
        with self.assertRaises(TerminalError) as caught:
            self.t.catalog.resolve("NOPE")
        self.assertEqual(caught.exception.code, "not_found")

    def test_a_name_that_is_only_mentioned_isnt_an_answer(self):
        t = terminal(bybit=[
            market("bybit:UVXYUSDT", "stock:UVXY", name="ProShares Ultra VIX Short-Term Futures ETF", region="US"),
            market("bybit:SPXUSDT", "crypto:SPX", name="SPX6900"), market("bybit:US500USDT", "index:SP500"),
            market("bybit:CORNUSDT", "crypto:CORN"), market("bybit:ETHUSDT", "crypto:ETH", name="Ethereum"),
            market("bybit:ETHFIUSDT", "crypto:ETHFI", name="ether.fi"),
            market("bybit:MUUSDT", "stock:MU", name="Micron Technology"),
            market("bybit:MUUUSDT", "stock:MUU", name="Direxion Daily Micron Bull 2X")])
        for asked, choices, says in (("VIX", ["stock:UVXY"], "isn't the name of anything"),
                                     ("SPX", ["crypto:SPX", "index:SP500"], "more than one thing"),
                                     ("corn", ["crypto:CORN"], "isn't the name of anything"),
                                     ("ether", ["crypto:ETH", "crypto:ETHFI"], "isn't the name of anything")):
            with self.subTest(asked), self.assertRaises(TerminalError) as caught:
                t.catalog.resolve(asked)
            self.assertEqual(sorted(c["asset"] for c in caught.exception.details["choices"]), choices)
            self.assertIn(says, str(caught.exception))
        self.assertIn("only mention it", t.find("VIX")["warnings"][0])
        self.assertEqual(t.find("micron")["warnings"], [])
        for asked, asset in (("micron", "stock:MU"), ("crypto:corn", "crypto:CORN"), ("CORNUSDT", "crypto:CORN"),
                             ("S&P 500", "index:SP500"), ("UVXY", "stock:UVXY")):
            self.assertEqual(t.catalog.resolve(asked)[0], asset, asked)


class SharesNobodyLists(unittest.TestCase):
    """HYG trades in New York and nowhere else here. TYPO doesn't trade at all."""

    def setUp(self):
        self.t = terminal(shares=(76.1, NIGHT), bybit=[
            market("bybit:TSLAUSDT", "stock:TSLA", name="Tesla Inc", region="US"), market("bybit:CATUSDT", "crypto:CAT"),
            market("bybit:UVXYUSDT", "stock:UVXY", name="ProShares Ultra VIX Short-Term Futures ETF", region="US")])

    def refused(self, asked):
        with self.assertRaises(TerminalError) as caught:
            self.t.catalog.resolve(asked)
        return caught.exception.code

    def test_any_us_share_has_a_price(self):
        for asked in ("HYG", "hyg", "stock:HYG", "alpaca:HYG", "BRK.B"):
            answer = self.t.price(asked)
            self.assertEqual((answer["real"]["price"], answer["markets"]), (76.1, []), asked)
        self.assertEqual([m["market"] for m in self.t.find("HYG")["found"][0]["markets"]], ["alpaca:HYG"])

    def test_a_typo_isnt_a_share(self):
        for asked in ("TYPO", "stock:TYPO", "nosuchticker", "crypto:HYG"):
            self.assertEqual(self.refused(asked), "not_found", asked)
        self.assertEqual(self.t.find("TYPO")["found"], [])

    def test_a_coin_and_a_share_with_one_ticker_are_both_offered(self):
        self.assertEqual([self.refused(asked) for asked in ("CAT", "VIX")], ["which_one"] * 2)
        self.assertEqual(self.t.catalog.resolve("crypto:CAT")[0], "crypto:CAT")

    def test_an_outage_isnt_called_a_typo(self):
        self.t.sources["alpaca"].down = True
        self.assertEqual(self.refused("HYG"), "unreachable")

    def test_without_a_key_it_isnt_asked(self):
        self.t.sources["alpaca"].key = False
        self.assertEqual(self.refused("HYG"), "not_found")

    def test_a_source_that_knows_it_but_has_no_price_isnt_an_answer(self):
        self.t.sources["alpaca"].price = None
        self.t.sources["alpaca"].quote = lambda market: (_ for _ in ()).throw(TerminalError("no_price", "Nothing yet"))
        self.assertEqual(self.refused("HYG"), "not_found")

    def test_the_name_of_a_source_isnt_a_share(self):
        self.assertEqual(self.refused("alpaca"), "not_found")


class WhatPeopleType(unittest.TestCase):
    def test_every_other_name_leads_to_the_same_thing(self):
        t = terminal(other=[market(f"other:m{place}", asset, "index") for place, asset in enumerate(OTHER_NAMES)])
        for asset, names in OTHER_NAMES.items():
            for name in names.split():
                self.assertEqual(t.catalog.resolve(name.lower())[0], asset, name)
        for name, asset in (("10 year", "yield:US10Y"), ("3 month", "yield:US3M"), ("S&P 500", "index:SP500")):
            self.assertEqual(t.catalog.resolve(name)[0], asset, name)

    def test_a_token_named_after_something_else_is_never_the_answer(self):
        t = terminal(other=[market(f"other:{word}USDT", f"crypto:{word}") for word in MEANS_SOMETHING_ELSE])
        for word in MEANS_SOMETHING_ELSE:
            with self.subTest(word), self.assertRaises(TerminalError) as caught:
                t.catalog.resolve(word)
            self.assertEqual(caught.exception.code, "which_one")

    def test_the_real_thing_wins_over_a_token_named_after_it(self):
        t = terminal(other=[market("other:VIXUSDT", "crypto:VIX"), market("other:VOL", "index:VIX", "index")])
        self.assertEqual(t.catalog.resolve("VIX")[0], "index:VIX")

    def test_one_of_its_markets_is_enough_to_name_it(self):
        t = terminal(**TESLA)
        for asked in ("TSLAUSDT", "Tesla", "tesla inc"):
            self.assertEqual(t.catalog.resolve(asked)[0], "stock:TSLA", asked)

    def test_bundles_are_only_what_looks_like_one(self):
        for ticker, one, units in (("1000PEPE", "PEPE", 1000), ("1000000MOG", "MOG", 1000000), ("kPEPE", "PEPE", 1000),
                                   ("SHIB1000", "SHIB", 1000), ("SHIB10000", "SHIB", 10000)):
            self.assertEqual(split_bundle(ticker), (one, units), ticker)
        for name in ("BTC", "1INCH", "KAVA", "kPEPE2", "1000PEPE-X", "KODEX200", "TOP100", "BANANAS31", "LUNA2", "X21000",
                     "1000", "SHIB1000X"):
            self.assertEqual(split_bundle(name), (name, 1), name)


class WhatFindingShows(unittest.TestCase):
    def listed(self, count, **more):
        return [market(f"bybit:T{n}USDT", f"stock:T{n}", name=f"Widget {n}", region="US", **more) for n in range(count)]

    def test_the_whole_answer(self):
        t = terminal(bybit=[market("bybit:1000PEPEUSDT", "crypto:PEPE", name="Pepe", units=1000.0)],
                     other=[market("other:PEPE", "crypto:PEPE", "spot", "USD", link=Link.CONFIRMED)])
        self.assertEqual(t.find("pepe"), {
            "asked": "2026-12-22T08:22:00Z", "query": "pepe", "found": [
                {"asset": "crypto:PEPE", "name": "Pepe", "example": "bybit:1000PEPEUSDT", "markets": [
                    {"market": "bybit:1000PEPEUSDT", "kind": "perp", "unit": "USDT", "link": "ticker_only", "units": 1000.0},
                    {"market": "other:PEPE", "kind": "spot", "unit": "USD", "link": "confirmed"}]}],
            "warnings": [], "missing": []})

    def test_a_thing_nobody_names_has_no_name(self):
        found = terminal(bybit=[market("bybit:ABCUSDT", "crypto:ABC")]).find("ABC")["found"]
        self.assertNotIn("name", found[0])

    def test_shows_eight_and_counts_the_rest(self):
        for count, shown, more in ((8, 8, None), (9, 8, 1), (11, 8, 3)):
            answer = terminal(bybit=self.listed(count)).find("widget")
            self.assertEqual((len(answer["found"]), answer.get("more")), (shown, more), count)

    def test_a_few_things_come_with_their_real_shares(self):
        for count, real in ((3, 1), (4, 0)):
            found = terminal(shares=(76.1, NIGHT), bybit=self.listed(count)).find("widget")["found"]
            self.assertEqual([len(row["markets"]) - 1 for row in found], [real] * count)

    def test_one_market_by_its_id(self):
        t = terminal(shares=(76.1, NIGHT), bybit=self.listed(1))
        for asked in ("bybit:T0USDT", "alpaca:HYG"):
            answer = t.find(asked)
            self.assertEqual(([m["market"] for m in answer["found"][0]["markets"]], answer["warnings"]), ([asked], []))

    def test_what_trades_in_most_places_comes_first(self):
        t = terminal(bybit=[market("bybit:AUSDT", "crypto:A", name="Dog one"),
                            market("bybit:BUSDT", "crypto:B", name="Dog two")],
                     other=[market("other:B", "crypto:B")])
        self.assertEqual([row["asset"] for row in t.find("dog")["found"]], ["crypto:B", "crypto:A"])

    def test_a_share_nobody_lists_isnt_lost_among_names_that_mention_it(self):
        t = terminal(shares=(76.1, NIGHT), bybit=[
            market(f"bybit:T{n}USDT", f"stock:T{n}", name=f"Like HYG {n}", region="US") for n in range(9)])
        answer = t.find("HYG")
        self.assertEqual((answer["found"], answer["warnings"], answer.get("more")), ([
            {"asset": "stock:HYG", "example": "alpaca:HYG", "markets": [
                {"market": "alpaca:HYG", "kind": "stock", "unit": "USD", "link": "confirmed"}]}], [], None))

    def test_finding_nothing_says_only_that(self):
        answer = terminal(bybit=self.listed(1)).find("nothing like it")
        self.assertEqual((answer["found"], answer["warnings"]), ([], []))

    def test_a_pair_isnt_mistaken_for_a_class_of_share(self):
        t = terminal(coinbase=[market("coinbase:BTC-USD", "crypto:BTC", "spot", "USD")])
        self.assertEqual(t.catalog.resolve("BTC-USD")[0], "crypto:BTC")

    def test_two_letters_are_too_few_to_search_for(self):
        t = terminal(bybit=[market("bybit:AUSDT", "crypto:A", name="Dog one")])
        self.assertEqual([len(t.find(asked)["found"]) for asked in ("do", "dog")], [0, 1])


class WhenItHasToAsk(unittest.TestCase):
    def refused(self, t, asked, **more):
        with self.assertRaises(TerminalError) as caught:
            t.catalog.resolve(asked, **more)
        return caught.exception

    def test_the_choices_say_enough_to_choose(self):
        t = terminal(bybit=[market("bybit:STXUSDT", "crypto:STX"), market("bybit:STXXUSDT", "stock:STX", name="Seagate")],
                     other=[market("other:STX", "stock:STX")])
        self.assertEqual(self.refused(t, "STX").details["choices"], [
            {"asset": "stock:STX", "name": "Seagate", "markets": 2, "example": "bybit:STXXUSDT"},
            {"asset": "crypto:STX", "markets": 1, "example": "bybit:STXUSDT"}])

    def test_it_doesnt_offer_a_market_nobody_explains(self):
        t = terminal(bybit=[market("bybit:SUSDT", "stock:SOXL"), market("bybit:CUSDT", "crypto:SOXL")],
                     other=[market("other:io:SOXL", "other:SOXL")])
        self.assertEqual({row["asset"] for row in self.refused(t, "SOXL").details["choices"]}, {"stock:SOXL", "crypto:SOXL"})

    def test_it_offers_twelve_at_most(self):
        t = terminal(bybit=[market(f"bybit:T{n}USDT", f"stock:T{n}", name=f"Big widget {n}") for n in range(15)])
        self.assertEqual(len(self.refused(t, "widget").details["choices"]), 12)

    def test_what_has_options_is_in_order(self):
        t = terminal(bybit=[market("bybit:XAUUSDT", "commodity:GOLD")] + [
            market(f"bybit:options/{coin}", f"crypto:{coin}", "options") for coin in ("SOL", "ETH", "BTC", "XRP", "ADA")])
        self.assertEqual(self.refused(t, "gold", options=True).details["choices"],
                         ["crypto:ADA", "crypto:BTC", "crypto:ETH", "crypto:SOL", "crypto:XRP"])

    def test_one_option_leads_to_the_options_command(self):
        for asked, says in (("deribit:BTC-29JAN27-43000-P", "options BTC --expiry 2027-01-29 --around 43000"),
                            ("bybit:TSLA-5MAR27-420.5-C-USDT", "options TSLA --expiry 2027-03-05 --around 420.5"),
                            ("deribit:XRP_USDC-29JAN27-2D5-C", "options XRP --expiry 2027-01-29 --around 2.5")):
            refused = self.refused(terminal(), asked)
            self.assertEqual(refused.code, "use_options")
            self.assertIn(says, str(refused))

    def test_not_found_names_everyone_who_didnt_answer(self):
        t = terminal(bybit=[], other=[], third=[])
        t.sources["bybit"].down = t.sources["third"].down = True
        refused = self.refused(t, "NOPE")
        self.assertRegex(str(refused), "full list from: (bybit, third|third, bybit)$")
        self.assertEqual({row["source"] for row in refused.details["problems"]}, {"bybit", "third"})


class HowFreshTheListsAre(unittest.TestCase):
    def setUp(self):
        self.t = terminal(bybit=[market("bybit:BTCUSDT", "crypto:BTC")])
        self.start, self.venue = self.t.clock.now, self.t.sources["bybit"]

    def later(self, seconds):
        self.t.clock.now = self.start + seconds
        return [m.id for m in self.t.catalog.markets()], self.t.find("BTC")["missing"]

    def test_a_new_market_shows_up_after_six_hours(self):
        self.assertEqual(self.later(0), (["bybit:BTCUSDT"], []))
        self.assertIsNotNone(self.t.status()["sources"][0]["last_answer"])
        self.venue.rows = [*self.venue.rows, market("bybit:NEWUSDT", "crypto:NEW")]
        self.assertEqual(len(self.later(6 * 3600)[0]), 1)
        self.assertEqual(len(self.later(6 * 3600 + 601)[0]), 2)

    def test_an_old_list_is_better_than_none_and_says_how_old(self):
        self.later(0)
        self.venue.down = True
        self.assertEqual(self.later(7 * 3600), (["bybit:BTCUSDT"], [
            {"what": "markets on bybit",
             "why": "Couldn't reach bybit. So using its list from 2026-12-22T08:22:00Z."}]))
        self.assertFalse(self.t.status()["sources"][0]["ready"])

    def test_a_source_that_was_down_is_asked_again_after_a_minute(self):
        self.venue.down = True
        self.assertEqual(self.later(0), ([], [
            {"what": "markets on bybit", "why": "Couldn't reach bybit. So none of its markets are included."}]))
        self.venue.down = False
        self.assertEqual(len(self.later(59)[0]), 0)
        self.assertEqual(self.later(60), (["bybit:BTCUSDT"], []))

    def test_other_terminals_changes_are_seen_after_ten_minutes(self):
        self.later(0)
        with self.t.store.db as notes:
            notes.execute("delete from notes where key like 'markets:%'")
        self.venue.rows = []
        self.assertEqual(len(self.later(599)[0]), 1)
        self.assertEqual(len(self.later(600)[0]), 0)

    def test_a_source_that_needs_a_key_isnt_asked(self):
        self.venue.problem = lambda: "Needs a key"
        self.assertEqual(self.later(0)[0], [])


class CheckingWithTheVenue(unittest.TestCase):
    """Some venues can say what a market really is, one market at a time."""

    def setUp(self):
        self.t = terminal(bybit=[market("bybit:TSLAUSDT", "stock:TSLA", region="US")])
        self.venue, self.start, self.times = self.t.sources["bybit"], self.t.clock.now, 0
        self.venue.confirm = self.confirm

    def confirm(self, market):
        self.times += 1
        return replace(market, link=Link.CONFIRMED, name="Tesla Inc")

    def link(self, days=0):
        self.t.clock.now = self.start + days * 86400
        return self.t.find("TSLA")["found"][0]["markets"][0]["link"], self.times

    def test_it_asks_once_a_week(self):
        self.assertEqual([self.link(days) for days in (0, 1, 7, 7.01)],
                         [("confirmed", 1), ("confirmed", 1), ("confirmed", 1), ("confirmed", 2)])

    def test_a_link_that_couldnt_be_checked_stays_unchecked(self):
        self.venue.confirm = lambda market: (_ for _ in ()).throw(TerminalError("unreachable", "Couldn't reach bybit"))
        self.assertEqual(self.link()[0], "ticker_only")
        self.assertIn("Couldn't reach bybit", self.t.status()["sources"][0]["problem"])

    def test_what_is_already_known_isnt_asked(self):
        self.venue.rows = [replace(self.venue.rows[0], link=Link.CONFIRMED)]
        self.assertEqual(self.link(), ("confirmed", 0))

    def test_any_market_can_say_where_a_share_is_listed(self):
        t = terminal(shares=(76.1, NIGHT), other=TESLA["other"], bybit=TESLA["bybit"])
        self.assertEqual([m["market"] for m in t.find("TSLA")["found"][0]["markets"]],
                         ["other:TSLA", "bybit:TSLAUSDT", "alpaca:TSLA"])
