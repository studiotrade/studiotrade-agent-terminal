"""One ticker can be a coin and a US share. A name nobody checked isn't confirmed. One market needs one source."""

import contextlib
import io
import sqlite3
import threading
import unittest
from dataclasses import replace
from unittest import mock

from agent_terminal import watch
from agent_terminal.errors import TerminalError
from agent_terminal.model import Link

from .fakes import NIGHT, market, terminal

BIG = ("AAVE ADA ALGO APT ARB ATOM AVAX BCH BNB BTC DOGE DOT ENA ETC ETH FIL HBAR HYPE ICP LINK LTC NEAR ONDO OP PEPE SHIB "
       "SOL SUI TAO TON TRX UNI USDC USDT XLM XMR XRP ZEC").split()
WELL_KNOWN = {
    "A": "Agilent", "AMP": "Ameriprise", "AR": "Antero Resources", "B": "Barrick Mining", "C": "Citigroup",
    "CAKE": "Cheesecake Factory", "CAT": "Caterpillar", "COMP": "Compass", "CVX": "Chevron", "DASH": "DoorDash",
    "EDU": "New Oriental Education", "F": "Ford", "FLR": "Fluor", "FOX": "Fox", "G": "Genpact", "H": "Hyatt",
    "M": "Macy's", "MET": "MetLife", "META": "Meta Platforms", "NMR": "Nomura", "O": "Realty Income", "OPEN": "Opendoor",
    "ABT": "Abbott", "AXS": "Axis Capital", "BILL": "BILL", "CC": "Chemours", "CFG": "Citizens Financial",
    "CP": "Canadian Pacific", "RARE": "Ultragenyx", "SKY": "Champion Homes", "ZETA": "Zeta Global",
    "S": "SentinelOne", "SNX": "TD Synnex", "STX": "Seagate Technology", "SUN": "Sunoco", "T": "AT&T",
    "TEL": "TE Connectivity", "TREE": "LendingTree", "W": "Wayfair", "WAL": "Western Alliance", "WELL": "Welltower",
    "BZ": "Kanzhun", "CL": "Colgate-Palmolive", "NG": "NovaGold"}
COINS = {"F": "SynFutures", "T": "Threshold", "BTC": "Bitcoin", "ETH": "Ethereum", "ZORA": "Zora", "NOTAUS": ""}



def coins(**more):
    t = terminal(bybit=[market(f"bybit:{coin}USDT", f"crypto:{coin}", name=name) for coin, name in COINS.items()], **more)
    t.sources["bybit"].prices = {f"bybit:{coin}USDT": 0.01 for coin in COINS}
    return t


class CommodityOrShare(unittest.TestCase):
    """People who type CL almost always mean oil, so they get oil. The share is mentioned."""

    def setUp(self):
        self.t = terminal(bybit=[market(f"bybit:{symbol}", f"commodity:{name}") for symbol, name in
                                 (("CLUSDT", "WTI"), ("BZUSDT", "BRENT"), ("NGUSDT", "NATGAS"), ("XAUUSDT", "GOLD"))])
        self.t.sources["bybit"].prices = {row.id: 70.0 for row in self.t.sources["bybit"].rows}

    @staticmethod
    def shares_mentioned(answer):
        return [entry for entry in answer["missing"] if "share" in entry["what"]]

    def test_a_futures_code_that_is_also_a_share_says_so(self):
        for code, asset, share in (("CL", "commodity:WTI", "Colgate-Palmolive"), ("bz", "commodity:BRENT", "Kanzhun"),
                                   ("NG", "commodity:NATGAS", "NovaGold")):
            for ask in (self.t.price, self.t.find):
                with self.subTest(code, ask=ask.__name__):
                    answer = ask(code)
                    self.assertEqual(answer.get("asset") or answer["found"][0]["asset"], asset)
                    self.assertEqual(self.shares_mentioned(answer), [
                        {"what": f"whether you meant {share}, the US share called {code.upper()}",
                         "why": f"This is {asset}. If you meant the share, ask for stock:{code.upper()}."}])

    def test_a_watch_says_it_in_a_sentence(self):
        said = watch.add(self.t, "CL", above=99, below=None)["warnings"]
        self.assertIn("Couldn't find out whether you meant Colgate-Palmolive, the US share called CL. "
                      "This is commodity:WTI. If you meant the share, ask for stock:CL.", said)

    def test_a_plain_name_means_the_commodity(self):
        for asked in ("WTI", "BRENT", "GOLD", "XAU", "commodity:WTI", "bybit:CLUSDT", "CLUSDT"):
            with self.subTest(asked):
                self.assertEqual(self.shares_mentioned(self.t.price(asked)), [])


class CoinOrShare(unittest.TestCase):
    def refused(self, t, asked):
        with self.assertRaises(TerminalError) as caught:
            t.price(asked)
        return caught.exception

    def test_a_well_known_shares_ticker_isnt_taken_for_a_small_coin(self):
        for asked, name in (("F", "Ford"), ("t", "AT&T")):
            refused = self.refused(coins(), asked)
            self.assertEqual((refused.code, refused.details["choices"]), ("which_one", [
                {"asset": f"crypto:{asked.upper()}", "name": COINS[asked.upper()], "markets": 1,
                 "example": f"bybit:{asked.upper()}USDT"},
                {"asset": f"stock:{asked.upper()}", "name": name, "markets": 0}]))

    def test_the_biggest_coins_never_turn_into_a_question(self):
        for shares in (None, (76.1, NIGHT)):
            for asked in ("BTC", "eth"):
                answer = coins(shares=shares).price(asked)
                self.assertEqual((answer["asset"], answer["missing"]), (f"crypto:{asked.upper()}", []))

    def test_every_name_on_the_two_lists(self):
        t = terminal(bybit=[market(f"bybit:{coin}USDT", f"crypto:{coin}") for coin in (*BIG, *WELL_KNOWN)])
        for coin in BIG:
            asset, _, unsure = t.catalog.resolve(coin)
            self.assertEqual((asset, unsure), (f"crypto:{coin}", []))
        for ticker, name in WELL_KNOWN.items():
            with self.subTest(ticker), self.assertRaises(TerminalError) as caught:
                t.catalog.resolve(ticker)
            self.assertEqual([(row["asset"], row.get("name")) for row in caught.exception.details["choices"]],
                             [(f"crypto:{ticker}", None), (f"stock:{ticker}", name)])

    def test_with_a_key_it_finds_out_whether_a_share_has_the_ticker(self):
        t = coins(shares=(76.1, NIGHT))
        t.sources["alpaca"].unknown = ("NOTAUS",)
        self.assertEqual(self.refused(t, "ZORA").details["choices"][1],
                         {"asset": "stock:ZORA", "markets": 1, "example": "alpaca:ZORA"})
        self.assertEqual(t.price("NOTAUS")["missing"], [])

    def test_it_only_finds_out_once_a_day(self):
        t = coins(shares=(76.1, NIGHT))
        shares, asked = t.sources["alpaca"], []
        shares.unknown, quote = ("ZORA",), shares.quote
        shares.quote = lambda market: asked.append(market.id) or quote(market)
        for hours, times in ((0, 1), (1, 1), (24, 1), (24.1, 2)):
            t.clock.now = NIGHT + hours * 3600
            t.price("ZORA")
            self.assertEqual(len(asked), times, hours)

    def test_when_it_cant_find_out_it_says_so(self):
        t = coins()
        expected = {"what": "whether ZORA is also a US share",
                    "why": "This is crypto:ZORA. If you meant a share, ask for stock:ZORA."}
        t.sources["bybit"].books = {"bybit:ZORAUSDT": {"bids": [(1.0, 1.0)], "asks": [(1.1, 1.0)]}}
        for answer in (t.price("ZORA"), t.price("zora"), t.history("ZORA"), t.history("ZORA", funding=True), t.book("ZORA"),
                       t.odds("ZORA"), t.ratio("ZORA", "BTC"), t.ratio("BTC", "ZORA"), t.find("ZORA")):
            self.assertIn(expected, answer["missing"])
        for asked in ("crypto:ZORA", "bybit:ZORAUSDT", "ZORAUSDT", "BTC"):
            self.assertEqual(t.price(asked)["missing"], [], asked)

    def test_a_watch_says_so_too(self):
        self.assertIn("This is crypto:ZORA. If you meant a share, ask for stock:ZORA.",
                      " ".join(watch.add(coins(), "ZORA", above=1, below=None)["warnings"]))

    def test_an_outage_leaves_the_coin_and_says_what_wasnt_checked(self):
        t = coins(shares=(76.1, NIGHT))
        t.sources["alpaca"].down = True
        self.assertEqual([entry["what"] for entry in t.price("ZORA")["missing"]], ["whether ZORA is also a US share"])
        t.sources["alpaca"].quote = mock.Mock(side_effect=TerminalError("unreachable", "Gone"))
        t.clock.now += 59
        t.price("ZORA")
        t.sources["alpaca"].quote.assert_not_called()
        t.clock.now += 2
        t.price("ZORA")
        t.sources["alpaca"].quote.assert_called_once()

    def test_asking_for_a_share_without_a_key_says_it_needs_one(self):
        t = coins(shares=(76.1, NIGHT))
        t.sources["alpaca"].key = False
        refused = self.refused(t, "stock:F")
        self.assertEqual((refused.code, str(refused)),
                         ("not_found", "No market found for 'stock:F'. alpaca might have it. Needs a key"))
        answer = t.find("stock:F")
        self.assertEqual((answer["found"], answer["missing"]), ([], [{"what": "stock:F on alpaca", "why": "Needs a key"}]))
        self.assertEqual(str(self.refused(t, "NOPE THING")), "No market found for 'NOPE THING'")
        self.assertEqual([entry["what"] for entry in t.find("ZORA")["missing"]], ["whether ZORA is also a US share"])
        t.sources["bybit"].problem = lambda: "Needs a login"
        self.assertNotIn("login", str(self.refused(t, "stock:F")), "it doesn't know any shares")

    def test_a_name_too_long_for_a_share_needs_no_note(self):
        self.assertEqual(coins().price("NOTAUS")["missing"], [])

    def test_a_key_that_isnt_set_up_is_the_same_as_none(self):
        t = coins(shares=(76.1, NIGHT))
        t.sources["alpaca"].key = False
        self.assertEqual(self.refused(t, "F").details["choices"][1], {"asset": "stock:F", "name": "Ford", "markets": 0})
        self.assertEqual([entry["what"] for entry in t.price("ZORA")["missing"]], ["whether ZORA is also a US share"])

    def test_an_unexpected_answer_about_the_share_leaves_the_coin(self):
        t = coins(shares=(76.1, NIGHT))
        t.sources["alpaca"].quote = lambda market: {}["price"]
        self.assertEqual([entry["what"] for entry in t.price("ZORA")["missing"]], ["whether ZORA is also a US share"])

    def test_a_ticker_that_only_starts_a_coins_name_could_be_a_share_too(self):
        rows = [market("bybit:NIULAIUSDT", "crypto:NIULAI", name="Niu Lai"),
                market("bybit:TRXUSDT", "crypto:TRX", name="Tron")]
        t = terminal(bybit=rows, shares=(76.1, NIGHT))
        t.sources["bybit"].prices = {"bybit:NIULAIUSDT": 0.01, "bybit:TRXUSDT": 0.3}
        self.assertEqual([row["asset"] for row in self.refused(t, "NIU").details["choices"]], ["crypto:NIULAI", "stock:NIU"])
        self.assertEqual(t.price("tron")["asset"], "crypto:TRX", "one of the biggest coins is never a question")
        t.sources["alpaca"].key = False
        self.assertEqual(t.price("NIU")["missing"], [{
            "what": "whether NIU is also a US share",
            "why": "This is crypto:NIULAI. If you meant a share, ask for stock:NIU."}])

    def test_a_question_between_other_things_offers_the_share_too(self):
        rows = [("F1", "crypto:F", "SynFutures"), ("F2", "commodity:F", "F"), ("NIU1", "crypto:NIULAI", "Niu Lai"),
                ("NIU2", "crypto:NIUX", "Niu X")]
        rows = [market(f"bybit:{symbol}", asset, name=name) for symbol, asset, name in rows]
        t = terminal(bybit=rows, shares=(76.1, NIGHT))
        for ticker, others in (("F", ["commodity:F", "crypto:F"]), ("NIU", ["crypto:NIULAI", "crypto:NIUX"])):
            choices = [row["asset"] for row in self.refused(t, ticker).details["choices"]]
            self.assertEqual((sorted(choices[:-1]), choices[-1]), (others, f"stock:{ticker}"))
            self.assertNotIn("missing", self.refused(t, ticker).details)

        t.sources["alpaca"].key = False
        self.assertEqual(self.refused(t, "NIU").details["missing"], [{
            "what": "whether NIU is also a US share",
            "why": "This is crypto:NIULAI or crypto:NIUX. If you meant a share, ask for stock:NIU."}])

    def test_the_name_of_a_market_isnt_taken_for_a_share(self):
        self.assertEqual(coins(shares=(76.1, NIGHT)).price("FUSDT")["asset"], "crypto:F")
        same = terminal(hyperliquid=[market("hyperliquid:F", "crypto:F")])
        self.assertEqual(self.refused(same, "F").code, "which_one", "unless the market is only called by the ticker")

    def test_find_shows_the_share_as_well(self):
        self.assertEqual([(row["asset"], row.get("name")) for row in coins().find("F")["found"]],
                         [("crypto:F", "SynFutures"), ("stock:F", "Ford")])
        self.assertEqual([row["asset"] for row in coins(shares=(76.1, NIGHT)).find("ZORA")["found"]],
                         ["crypto:ZORA", "stock:ZORA"])
        self.assertEqual([row["asset"] for row in coins().find("BTC")["found"]], ["crypto:BTC"])


class OnlyWhatWasChecked(unittest.TestCase):
    def link(self, t, asked):
        return [m["link"] for row in t.find(asked)["found"] for m in row["markets"] if m["market"].startswith("alpaca:")]

    def test_a_share_nobody_checked_isnt_confirmed(self):
        t = terminal(shares=(76.1, NIGHT))
        t.sources["alpaca"].key = False
        self.assertEqual(self.link(t, "alpaca:MADE_UP"), ["unchecked"])
        self.assertEqual(t.find("alpaca:hyg")["found"], [{"asset": "stock:HYG", "example": "alpaca:HYG", "markets": [
            {"market": "alpaca:HYG", "kind": "stock", "unit": "USD", "link": "unchecked"}]}])

    def test_a_share_with_a_price_is_and_a_made_up_one_isnt_there(self):
        t = terminal(shares=(76.1, NIGHT))
        t.sources["alpaca"].unknown = ("MADE_UP",)
        self.assertEqual((self.link(t, "alpaca:HYG"), self.link(t, "HYG")), (["confirmed"], ["confirmed"]))
        self.assertEqual(t.find("alpaca:MADE_UP")["found"], [])
        self.assertEqual(t.price("alpaca:HYG")["real"]["link"], "confirmed")

    def test_shares_with_unusual_tickers_are_found(self):
        t = terminal(shares=(76.1, NIGHT))
        self.assertEqual((self.link(t, "alpaca:BAC.PRL"), self.link(t, "alpaca:BRK-B")), (["confirmed"], ["confirmed"]))

    def test_a_listed_market_isnt_confirmed_by_having_a_price(self):
        self.assertEqual(coins().find("bybit:ZORAUSDT")["found"][0]["markets"][0]["link"], "ticker_only")

    def test_an_outage_leaves_an_exact_share_unchecked(self):
        t = terminal(shares=(76.1, NIGHT))
        t.sources["alpaca"].down = True
        self.assertEqual(self.link(t, "alpaca:HYG"), ["unchecked"])

    def test_find_says_why_it_couldnt_check_a_share(self):
        t = terminal(shares=(76.1, NIGHT))
        for problem, why in ((TerminalError("bad_key", "It answered 401."), "It answered 401."),
                             (KeyError("price"), "It sent something unexpected (KeyError).")):
            t.sources["alpaca"].quote = mock.Mock(side_effect=problem)
            self.assertEqual(t.find("alpaca:HYG")["missing"], [{"what": "whether alpaca:HYG exists", "why": why}])

    def test_only_the_source_that_had_the_share_is_confirmed(self):
        t = coins(shares=(76.1, NIGHT), mine=[])
        mine, share = t.sources["mine"], t.sources["alpaca"].market_for
        mine.market_for = lambda *asked: replace(share(*asked), id="mine:ZORA", source="mine")
        mine.down = True
        self.assertEqual({m["market"]: m["link"] for m in t.find("ZORA")["found"][1]["markets"]},
                         {"alpaca:ZORA": "confirmed", "mine:ZORA": "unchecked"})

    def test_a_share_that_was_just_checked_says_so(self):
        found = coins(shares=(76.1, NIGHT)).find("ZORA")["found"]
        self.assertEqual([m["link"] for m in found[1]["markets"]], ["confirmed"])


class OneMarketOneSource(unittest.TestCase):
    def setUp(self):
        self.t = terminal(one=[market("one:BTC", "crypto:BTC")], two=[market("two:BTC", "crypto:BTC")],
                          three=[market("three:BTC", "crypto:BTC")])
        self.asked = []
        for name, source in self.t.sources.items():
            source.prices = {f"{name}:BTC": 100.0}
            source.markets = lambda name=name, ask=source.markets: self.asked.append(name) or ask()

    def test_an_exact_market_only_asks_its_own_source(self):
        for asked in ("one:BTC", "ONE:btc", " one:BTC "):
            self.assertEqual(self.t.price(asked)["markets"][0]["market"], "one:BTC")
        self.assertEqual(self.asked, ["one"])
        self.assertEqual(len(self.t.price("BTC")["markets"]), 3)
        self.assertEqual(sorted(self.asked), ["one", "three", "two"])

    def test_every_command_that_can_do_with_one_source_does(self):
        self.t.sources["one"].books = {"one:BTC": {"bids": [(99.0, 1.0)], "asks": [(101.0, 1.0)]}}
        two = self.t.sources["two"]
        two.trades_usdt_for_dollars = True
        two.rows = [market("two:USDT", "crypto:USDT", "spot", "USD")]
        two.prices = {"two:USDT": 0.99}
        self.t.find("one:BTC")
        self.t.history("one:BTC")
        self.assertEqual(self.asked, ["one"])
        self.t.book("one:BTC", usd=10)
        self.assertEqual(sorted(self.asked), ["one", "two"], "it needs to know what USDT is worth")

    def test_a_command_can_be_stopped_while_a_list_is_loading(self):
        self.t.sources["one"].markets = lambda: self.asked.append(threading.current_thread().daemon) or []
        self.t.catalog.markets()
        self.assertEqual([entry for entry in self.asked if entry in (True, False)], [True], "Python waits for others")

    def test_a_list_that_cant_be_saved_is_tried_once_and_says_so_once(self):
        shown, locked = io.StringIO(), mock.Mock(side_effect=sqlite3.OperationalError("database is locked"))
        with mock.patch.object(self.t.catalog, "_list_markets", locked), contextlib.redirect_stderr(shown), \
                self.assertRaises(sqlite3.OperationalError):
            self.t.price("BTC")
        self.assertEqual((locked.call_count, shown.getvalue()), (3, ""))

    def test_an_outage_isnt_mentioned_once_its_over(self):
        self.t.sources["two"].down = True
        self.assertEqual([entry["what"] for entry in self.t.price("BTC")["missing"]], ["markets on two"])
        for later in (59, 1, 5 * 3600):
            self.t.clock.now += later
            self.assertEqual(len(self.t.price("one:BTC")["missing"]), 1 if later == 59 else 0, later)

    def test_a_market_whose_id_doesnt_start_with_its_sources_name_is_found(self):
        for others in ("theirs", "bybit"):
            with self.subTest(others):
                t = terminal(mine=[market("mine:ETH", "crypto:ETH")], bybit=[market("bybit:SOL", "crypto:SOL")])
                t.sources["mine"].rows = [replace(t.sources["mine"].rows[0], id=f"{others}:ETH")]
                t.sources["mine"].prices = {f"{others}:ETH": 5.0}
                watch.add(t, "ETH", above=10, below=None)
                t.clock.now += 5
                t.sources["mine"].prices = {f"{others}:ETH": 50.0}
                self.assertEqual([event["what"] for event in watch.wait(t, None, 0)["events"]], ["crossed"])

    def test_a_source_thats_down_isnt_waited_for_or_mentioned(self):
        self.t.sources["two"].down = True
        self.assertEqual(self.t.price("one:BTC")["missing"], [])
        self.assertEqual([entry["what"] for entry in self.t.price("BTC")["missing"]], ["markets on two"])


    def test_a_source_that_needs_a_key_isnt_asked_for_its_market(self):
        self.t.sources["one"].problem = lambda: "Needs a key"
        with self.assertRaises(TerminalError):
            self.t.price("one:BTC")
        self.assertNotIn("one", self.asked)

    def test_the_ones_that_didnt_answer_are_in_order(self):
        for source in self.t.sources.values():
            source.down = True
        with self.assertRaises(TerminalError) as caught:
            self.t.price("BTC")
        self.assertIn("full list from: one, three, two", str(caught.exception))


class SameMultiplierEitherWay(unittest.TestCase):
    def test_a_token_asked_for_by_share_and_by_market_agree_when_the_multiplier_moves(self):
        token = market("bybit:spot/TSLAXUSDT", "stock:TSLA", "token", region="US", units=1.0)
        t = terminal(bybit=[token])
        venue = t.sources["bybit"]
        venue.prices = {token.id: 100.0}
        venue.confirm = lambda market: replace(market, link=Link.CONFIRMED)
        t.price("TSLA")
        venue.rows = [replace(token, units=1.25)]
        t.clock.now += 6 * 3600 + 601
        rows = [t.price(asked)["markets"][0] for asked in ("TSLA", token.id)]
        self.assertEqual([(row["price"], row["units"]) for row in rows], [(80.0, 1.25)] * 2)
        self.assertEqual(rows[0]["link"], "confirmed")
