"""USDT trades at 0.99 dollars here, so anything priced in it is 1% cheaper than it looks."""

import unittest
from dataclasses import replace
from unittest import mock

from agent_terminal.model import Quote
from agent_terminal.sources import load_sources

from .fakes import CLOSED_AT, NIGHT, TESLA, market, terminal


class Dollars(unittest.TestCase):
    def setUp(self):
        self.t = terminal(shares=(396.0, CLOSED_AT), **TESLA, coins=[
            market("coins:USDT-USDC", "crypto:USDT", "spot", "USDC"), market("coins:USDT", "crypto:USDT", "spot", "USD"),
            market("coins:USDT-THIN", "crypto:USDT", "spot", "USD"), market("coins:BTC", "crypto:BTC", "spot", "USD"),
            market("coins:BTC-T", "crypto:BTC", "spot", "USDT"), market("coins:BTC-C", "crypto:BTC", "spot", "USDC")])
        self.t.sources["bybit"].prices = {"bybit:TSLAUSDT": 400.0}
        self.t.sources["other"].prices = {"other:TSLA": 396.0}
        self.coins = self.t.sources["coins"]
        self.coins.prices = {"coins:USDT": 0.99, "coins:USDT-THIN": 0.5, "coins:USDT-USDC": 0.7}
        self.coins.books = {"coins:BTC": self.asks(100.5), "coins:BTC-T": self.asks(101.0), "coins:BTC-C": self.asks(102.0)}

    @staticmethod
    def asks(price):
        return {"bids": [[price - 1, 1000]], "asks": [[price, 1000]]}

    def test_the_gap_to_the_real_share_is_in_dollars_and_the_venues_price_is_untouched(self):
        answer = self.t.price("TSLA")
        rows = {row["market"]: row for row in answer["markets"]}
        self.assertEqual((rows["bybit:TSLAUSDT"]["price"], rows["bybit:TSLAUSDT"]["price_usd"]), (400.0, 396.0))
        self.assertEqual([row["vs_real_pct"] for row in rows.values()], [0.0, 0.0])
        self.assertNotIn("price_usd", rows["other:TSLA"])
        self.assertIn("USDT is worth $0.9900 right now, and comparisons use that.", answer["warnings"])

    def test_the_cheapest_place_to_buy_is_the_cheapest_in_dollars(self):
        answer = self.t.book("BTC", size=1)
        self.assertEqual([(row["market"], row["buy"]["average"], row["buy"]["average_usd"]) for row in answer["books"]],
                         [("coins:BTC-T", 101.0, 99.99), ("coins:BTC", 100.5, 100.5), ("coins:BTC-C", 102.0, 102.0)])
        self.assertIn("USDC is counted as one dollar.", answer["warnings"][-1])

    def test_an_amount_in_dollars_buys_more_with_a_cheaper_coin(self):
        self.coins.books = {name: self.asks(100.5) for name in self.coins.books}
        sizes = {row["market"]: row["buy"]["size"] for row in self.t.book("BTC", usd=99)["books"]}
        self.assertEqual((sizes["coins:BTC"], round(sizes["coins:BTC-T"], 6)), (0.99, 1.0))

    def test_without_a_price_it_counts_as_a_dollar_and_says_so(self):
        self.coins.down = True
        answer = self.t.price("TSLA")
        self.assertEqual([row["vs_real_pct"] for row in answer["markets"]], [1.01, 0.0])
        self.assertIn("USDT is counted as one dollar, because no source has a price for it right now.", answer["warnings"])

    def test_any_source_can_say_what_its_worth_when_the_usual_ones_cant(self):
        self.t.sources["bybit"].trades_usdt_for_dollars = True
        self.assertIn("USDT is worth $0.9900 right now, and comparisons use that.", self.t.price("TSLA")["warnings"])

    def test_only_usdt_says_what_usdt_is_worth(self):
        self.coins.rows.reverse()
        self.coins.prices = {"coins:USDT": 0.99, "coins:BTC": 100.5}
        self.assertIn("USDT is worth $0.9900 right now, and comparisons use that.", self.t.price("TSLA")["warnings"])

    def test_coinbase_and_bybit_are_asked_first_and_only_once(self):
        built_in, _ = load_sources({})
        usual = [name for name, source in built_in.items() if source.trades_usdt_for_dollars]
        self.assertEqual(sorted(usual), ["bybit", "coinbase"])
        self.coins.trades_usdt_for_dollars = True
        asked, self.coins.quote = [], mock.Mock(side_effect=lambda market: asked.append(market.id))
        self.t.price("TSLA")
        self.assertEqual(sorted(asked), ["coins:USDT", "coins:USDT-THIN"])

    def test_it_isnt_asked_about_when_nothing_is_priced_in_it(self):
        self.assertNotIn("USDT", " ".join(self.t.book("coins:BTC", size=1)["warnings"]))
        self.assertIsNone(self.t.store.load("usdt"))

    def test_what_is_waiting_in_the_book_is_in_dollars(self):
        rows = {row["market"]: row["buy_within_half_pct_usd"] for row in self.t.book("BTC")["books"]}
        self.assertEqual((rows["coins:BTC-T"], rows["coins:BTC-C"]), (99990, 102000))

    def test_prices_in_different_coins_are_compared_in_dollars_without_a_real_price_too(self):
        self.coins.prices |= {"coins:BTC": 99.0, "coins:BTC-T": 100.0, "coins:BTC-C": 99.0}
        answer = self.t.price("BTC")
        self.assertEqual({row["market"]: row["vs_median_pct"] for row in answer["markets"]},
                         {"coins:BTC": 0, "coins:BTC-T": 0, "coins:BTC-C": 0})
        self.assertEqual(answer["warnings"], [
            "USDT is worth $0.9900 right now, and comparisons use that. USDC is counted as one dollar."])

    def test_one_market_beside_the_real_share_is_compared_in_dollars_too(self):
        self.t.sources["other"].rows = []
        self.assertEqual([row["price_usd"] for row in self.t.price("TSLA")["markets"]], [396.0])

    def test_its_price_is_kept_for_a_minute(self):
        def rate():
            return self.t.book("BTC", size=1)["books"][0]["buy"]["average_usd"]
        self.assertEqual(rate(), 99.99)
        self.coins.prices["coins:USDT"] = 0.98
        self.t.clock.now += 60
        self.assertEqual(rate(), 99.99)
        self.t.clock.now += 1
        self.assertEqual(rate(), 98.98)

    def test_an_old_price_or_one_with_no_time_doesnt_say_what_its_worth(self):
        nobody = "USDT is counted as one dollar, because no source has a price for it right now."
        usual = self.coins.quote
        for age, note in ((60, "USDT is worth $0.9900 right now, and comparisons use that."), (61, nobody), (None, nobody)):
            self.t.store.save("usdt", 0, 0)
            self.coins.quote = lambda asked, age=age: replace(usual(asked), time=None if age is None else NIGHT - age)
            self.assertIn(note, " ".join(self.t.book("BTC", size=1)["warnings"]), age)

    def test_a_quieter_market_with_a_recent_price_beats_a_busier_one_with_an_old_price(self):
        self.coins.ages = {"coins:USDT": 86400}
        self.assertEqual(self.t.book("BTC", size=1)["books"][0]["buy"]["average_usd"], 50.5)

    def test_a_saved_price_goes_when_the_price_itself_is_a_minute_old(self):
        self.coins.ages = {"coins:USDT": 40, "coins:USDT-THIN": 40}
        self.t.book("BTC", size=1)
        self.coins.ages, self.coins.prices["coins:USDT"] = {}, 0.98
        for later, worth in ((20, 99.99), (1, 98.98)):
            self.t.clock.now += later
            self.assertEqual(self.t.book("BTC", size=1)["books"][0]["buy"]["average_usd"], worth)

    def test_only_a_two_sided_spot_market_says_what_its_worth(self):
        usual, odd = self.coins.quote, {"coins:PERP": {"bid": 0.4, "ask": 0.4}, "coins:BUYERS": {"bid": 0.4},
                                        "coins:SELLERS": {"ask": 0.4}}
        self.coins.rows += [market(name, "crypto:USDT", "perp" if name == "coins:PERP" else "spot", "USD")
                            for name in [*odd, "coins:BROKEN"]]
        self.coins.quote = lambda asked: Quote(market=asked.id, time=NIGHT, last=0.4, volume_24h_usd=9e9, **odd[asked.id]) \
            if asked.id in odd else usual(asked)
        self.assertEqual(self.t.book("BTC", size=1)["books"][0]["buy"]["average_usd"], 99.99)

    def test_the_busiest_market_says_what_its_worth(self):
        self.coins.rows = [replace(row, id="coins:QUIET", symbol="QUIET") if row.id == "coins:USDT-THIN" else row
                           for row in reversed(self.coins.rows)]
        traded = {"coins:QUIET": (0.5, 10.0), "coins:USDT": (0.99, 9e9)}
        usual = self.coins.quote

        def quote(asked):
            if asked.id not in traded:
                return usual(asked)
            price, volume = traded[asked.id]
            return Quote(market=asked.id, time=NIGHT, bid=price, ask=price, volume_24h_usd=volume)
        self.coins.quote = quote
        self.assertEqual(self.t.book("BTC", size=1)["books"][0]["buy"]["average_usd"], 99.99)

    def test_a_price_isnt_kept_for_longer_when_this_computers_clock_is_slow(self):
        """The venue's clock is ten minutes ahead. A saved price still has to be asked for again after one."""
        self.coins.ages = {row.id: -600 for row in self.coins.rows}
        self.assertEqual(self.t.book("BTC", size=1)["books"][0]["buy"]["average_usd"], 99.99)
        self.coins.prices["coins:USDT"] = 0.5
        self.t.clock.now += 61
        self.assertEqual(self.t.book("BTC", size=1)["books"][0]["buy"]["average_usd"], 50.5)

    def test_the_middle_price_is_in_dollars(self):
        rows = [market(f"coins:BTC-{n}", "crypto:BTC", "spot", "USDT") for n in range(3)]
        self.coins.rows = [row for row in self.coins.rows if row.asset == "crypto:USDT"] + rows
        self.coins.prices |= {row.id: 100.0 for row in rows}
        self.assertEqual([row["vs_median_pct"] for row in self.t.price("BTC")["markets"]], [0, 0, 0])

    def test_two_markets_are_shown_in_dollars_and_one_alone_isnt(self):
        self.coins.prices |= {"coins:BTC": 99.0, "coins:BTC-T": 100.0}
        self.coins.rows = [row for row in self.coins.rows if row.id != "coins:BTC-C"]
        self.assertEqual([row.get("price_usd") for row in self.t.price("BTC")["markets"]], [None, 99.0])
        self.assertNotIn("price_usd", self.t.price("coins:BTC-T")["markets"][0])

    def test_markets_that_dont_say_how_much_they_trade_still_count(self):
        usual = self.coins.quote
        self.coins.quote = lambda asked: replace(usual(asked), volume_24h_usd=None)
        self.assertIn(self.t.book("BTC", size=1)["books"][0]["buy"]["average_usd"], (99.99, 50.5))

    def test_a_coin_that_has_lost_its_value_doesnt_make_the_same_price_look_different(self):
        """At 80 cents a coin, 500 of them are 400 dollars. Both commands have to say the same about that."""
        self.coins.prices["coins:USDT"], self.coins.prices["coins:BTC"] = 0.8, 100.0
        for in_coins, strange in ((495.0, False), (396.0, True)):
            self.t.store.save("usdt", 0, 0)
            self.t.sources["bybit"].prices = {"bybit:TSLAUSDT": in_coins}
            answer = self.t.price("TSLA")
            self.assertEqual(any("may not track" in warning for warning in answer["warnings"]), strange, in_coins)
            self.assertEqual({row["link"] for row in answer["markets"]}, {"ticker_only" if strange else "ticker_and_price"})
            for name, ask in (("bybit", in_coins), ("other", 396.0)):
                self.t.sources[name].books = {self.t.sources[name].rows[0].id: self.asks(ask)}
            warnings = self.t.book("TSLA")["warnings"]
            self.assertEqual(any("may not track" in warning for warning in warnings), strange, in_coins)
