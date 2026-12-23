"""One ticker can be a coin and a US share. A name nobody checked isn't confirmed. One market needs one source."""

import unittest
from dataclasses import replace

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
    "S": "SentinelOne", "SNX": "TD Synnex", "STX": "Seagate Technology", "SUN": "Sunoco", "T": "AT&T",
    "TEL": "TE Connectivity", "TREE": "LendingTree", "W": "Wayfair", "WAL": "Western Alliance", "WELL": "Welltower"}
COINS = {"F": "SynFutures", "T": "Threshold", "BTC": "Bitcoin", "ETH": "Ethereum", "ZORA": "Zora", "NOTAUS": ""}



def coins(**more):
    t = terminal(bybit=[market(f"bybit:{coin}USDT", f"crypto:{coin}", name=name) for coin, name in COINS.items()], **more)
    t.sources["bybit"].prices = {f"bybit:{coin}USDT": 0.01 for coin in COINS}
    return t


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
        t.sources["alpaca"].down = False
        self.assertEqual(self.refused(t, "ZORA").code, "which_one")

    def test_a_name_too_long_for_a_share_needs_no_note(self):
        self.assertEqual(coins().price("NOTAUS")["missing"], [])

    def test_a_key_that_isnt_set_up_is_the_same_as_none(self):
        t = coins(shares=(76.1, NIGHT))
        t.sources["alpaca"].key = False
        self.assertEqual(self.refused(t, "F").details["choices"][1], {"asset": "stock:F", "name": "Ford", "markets": 0})
        self.assertEqual([entry["what"] for entry in t.price("ZORA")["missing"]], ["whether ZORA is also a US share"])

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
        self.assertIn("these didn't answer: one, three, two", str(caught.exception))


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
