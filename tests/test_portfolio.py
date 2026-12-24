"""What an agent sees when it asks what's held. Every number is invented."""

import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import mkdtemp

from agent_terminal.commands import COMMANDS
from agent_terminal.errors import TerminalError
from agent_terminal.sources.bybit_account import BALANCES, FUNDING, KEY_INFO, ORDERS, POSITIONS
from agent_terminal.store import Store
from agent_terminal.terminal import Terminal

from .fake_account import PUBLIC, READ_AT, SETTINGS, TWO_ACCOUNTS, Exchange, bybit_source, coin, order, position
from .fakes import FOLDER, NIGHT, Clock


def account_terminal(exchange, settings=None):
    store = Store(Path(mkdtemp(dir=FOLDER.name)) / "t.db")
    return Terminal({"bybit": bybit_source(exchange, settings)}, store, Clock(NIGHT))


def page_of(*rows):
    return {"retCode": 0, "time": READ_AT * 1000, "result": {"list": [*rows], "nextPageCursor": ""}}


OPTION = "BTC-29JAN27-80000-C-USDT"
STOP = {"orderType": "Market", "price": "0", "triggerPrice": "73000", "triggerDirection": 1, "stopOrderType": "Stop",
        "reduceOnly": True}


class Base(unittest.TestCase):
    def setUp(self):
        self.exchange = Exchange()

    def ask(self, settings=None, **given):
        return COMMANDS["portfolio"](account_terminal(self.exchange, settings), given)

    def warned(self, answer, *says):
        for text in says:
            self.assertIn(text, " ".join(answer["warnings"]))

    def not_warned(self, answer, *says):
        for text in says:
            self.assertNotIn(text, " ".join(answer["warnings"]))


class WhatIsHeld(Base):
    def test_a_whole_answer(self):
        self.exchange.positions = {"USDT": [position()], "option": [
            position(OPTION, "Buy", "0.1", avgPrice="900", markPrice="1000", unrealisedPnl="10", delta="0.02", liqPrice="",
                     stopLoss="")]}
        self.exchange.orders = {"USDT": [order(reduceOnly=True)]}
        answer = self.ask()
        warnings = answer.pop("warnings")
        self.assertEqual(answer, {
            "asked": "2026-12-22T08:22:00Z",
            "accounts": [{"account": "main", "venue": "bybit", "read": "2026-12-22T08:21:59Z", "worth_usd": 20000.0,
                          "free_usd": 12000.0, "maintenance_margin_used_pct": 9.0,
                          "coins": [{"coin": "USDT", "amount": 18000.0, "worth_usd": 18000.0}],
                          "funding_coins": [{"coin": "USDC", "amount": 50.0}]}],
            "positions": [{"account": "main", "market": "bybit:BTCUSDT", "asset": "crypto:BTC", "size": -0.04,
                           "size_in": "BTC", "entry": 71000.0, "mark": 70000.0, "worth_usd": -2800.0, "profit_usd": 40.0,
                           "liquidation": 95000.0, "stop": 73000.0, "take_profit": None}],
            "options": [{"account": "main", "market": f"bybit:{OPTION}", "asset": "crypto:BTC", "size": 0.1,
                         "size_in": "BTC", "entry": 900.0, "mark": 1000.0, "worth_usd": 100.0, "profit_usd": 10.0,
                         "delta": 0.02, "stop": None, "take_profit": None}],
            "orders": [{"account": "main", "market": "bybit:BTCUSDT", "asset": "crypto:BTC", "side": "buy", "size": 0.04,
                        "size_in": "BTC", "filled": 0.0, "price": 66000.0, "kind": "limit", "trigger": None,
                        "trigger_type": None, "triggers_when": None, "only_closes": True, "stop": None, "take_profit": None,
                        "placed": "2026-12-24T01:00:00Z"}],
            "exposure": [{"asset": "crypto:BTC", "long_usd": 0.0, "short_usd": -2800.0, "net_usd": -2800.0,
                          "options_not_counted": [f"bybit:{OPTION}"]}],
            "worth_usd": 20000.0, "missing": []})
        self.assertEqual(warnings, [
            "worth_usd covers the Unified Trading account. The coins in funding_coins aren't in it or in exposure, because "
            "Bybit gives no dollar value for them. Earn and trading bots aren't covered at all.",
            "In positions, options and exposure, USDT and USDC are counted as one dollar.",
            "A liquidation price can be an estimate that moves with the rest of the account. Watch "
            "maintenance_margin_used_pct too.",
            "An option's delta is for the whole position, in units of the asset, and is negative if it gains when the asset "
            "falls. It isn't in exposure.",
            "The stop attached to bybit:BTCUSDT short (main) isn't among the waiting orders, so we can't tell which price "
            "sets it off, or whether it turns into a limit order that may not fill."])

    def test_nothing_held(self):
        self.exchange.wallet["coin"], self.exchange.funding = [], []
        answer = self.ask()
        self.assertEqual([answer[part] for part in ("positions", "options", "orders", "exposure", "missing")], [[]] * 5)
        self.assertEqual(len(answer["warnings"]), 1)

    def test_an_inverse_short_against_the_coin_nets_out(self):
        self.exchange.wallet["coin"] = [coin("BTC", "1", "70000"), coin("USDT", "5", "5"), coin("USDC", "5", "5")]
        self.exchange.positions = {"inverse": [position("BTCUSD", size="70000", unrealisedPnl="0.01")]}
        answer = self.ask()
        held = answer["positions"][0]
        self.assertEqual((held["asset"], held["size"], held["size_in"], held["worth_usd"], held["profit_usd"]),
                         ("crypto:BTC", -70000, "USD", -70000, 700))
        self.assertEqual(answer["exposure"], [{"asset": "crypto:BTC", "long_usd": 70000, "short_usd": -70000, "net_usd": 0,
                                               "options_not_counted": []}])

    def test_a_coin_thats_owed_is_a_short(self):
        self.exchange.wallet["coin"] = [coin("BTC", "-0.1", "-7000")]
        self.assertEqual(self.ask()["exposure"][0]["short_usd"], -7000)

    def test_a_borrowed_coin_is_shown_even_if_it_nets_to_nothing(self):
        self.exchange.wallet["coin"] = [coin("BTC", "0", "0", borrowAmount="1", spotBorrow="1"),
                                        coin("USDT", "20000", "20000")]
        answer = self.ask()
        self.assertEqual(answer["accounts"][0]["coins"], [
            {"coin": "BTC", "amount": 0, "worth_usd": 0, "borrowed": 1},
            {"coin": "USDT", "amount": 20000, "worth_usd": 20000}])
        self.assertEqual(answer["exposure"], [])
        self.warned(answer, "Where borrowed is shown, it's already taken off amount.")
        self.exchange.wallet["coin"] = [coin("USDT", "5", "5")]
        self.not_warned(self.ask(), "borrowed")

    def test_bundles_and_tokens_are_shown_for_one(self):
        self.exchange.wallet["coin"] = [coin("TSLAX", "4", "2000"), coin("PEPE", "1000", "0.01")]
        self.exchange.positions = {"USDT": [position("1000PEPEUSDT", "Buy", "3", avgPrice="0.02", markPrice="0.01",
                                                     liqPrice="0.004", stopLoss="0.008", takeProfit="0.05",
                                                     trailingStop="0.001")]}
        self.exchange.orders = {"USDT": [order("1000PEPEUSDT", qty="3", cumExecQty="1", price="0.01", triggerPrice="0.02",
                                               stopLoss="0.03", takeProfit="0.04", orderId="3", slLimitPrice="0.05",
                                               tpLimitPrice="0.06")]}
        answer = self.ask()
        held, waiting = answer["positions"][0], answer["orders"][0]
        self.assertEqual({key: held[key] for key in ("asset", "size", "size_in", "entry", "mark", "worth_usd", "liquidation",
                                                     "stop", "take_profit", "trailing_stop_distance", "units")},
                         {"asset": "crypto:PEPE", "size": 3000, "size_in": "PEPE", "entry": 0.00002, "mark": 0.00001,
                          "worth_usd": 0.03, "liquidation": 0.000004, "stop": 0.000008, "take_profit": 0.00005,
                          "trailing_stop_distance": 0.000001, "units": 1000})
        self.assertEqual({key: waiting[key] for key in ("size", "filled", "price", "trigger", "stop", "take_profit",
                                                        "stop_limit", "take_profit_limit", "units")},
                         {"size": 3000, "filled": 1000, "price": 0.00001, "trigger": 0.00002, "stop": 0.00003,
                          "take_profit": 0.00004, "stop_limit": 0.00005, "take_profit_limit": 0.00006, "units": 1000})
        self.warned(answer, "Where units is shown, the venue trades in bundles of that many. Sizes and prices here are for "
                            "one.")
        self.assertEqual({row["asset"]: row["net_usd"] for row in answer["exposure"]},
                         {"stock:TSLA": 2000, "crypto:PEPE": 0.04})
        self.assertEqual(answer["accounts"][0]["coins"][0], {"coin": "TSLAX", "amount": 4, "worth_usd": 2000})

    def test_a_bundle_named_with_the_number_last_nets_out_against_the_coin(self):
        self.exchange.wallet["coin"] = [coin("SHIB", "1000000", "10")]
        self.exchange.positions = {"USDT": [position("SHIB1000USDT", size="1000", markPrice="0.01")]}
        answer = self.ask()
        self.assertEqual([(row["asset"], row["net_usd"]) for row in answer["exposure"]], [("crypto:SHIB", 0)])
        self.assertEqual([(row["size"], row["mark"], row["units"]) for row in answer["positions"]],
                         [(-1000000, 0.00001, 1000)])

    def test_a_spot_buy_sized_in_dollars_isnt_turned_into_units(self):
        self.exchange.orders = {"spot": [order("TSLAXUSDT", qty="500", orderType="Market", price="0", triggerPrice="400")]}
        waiting = self.ask()["orders"][0]
        self.assertEqual((waiting["market"], waiting["asset"], waiting["size"], waiting["size_in"], waiting["trigger"]),
                         ("bybit:spot/TSLAXUSDT", "stock:TSLA", 500, "USDT", 320))

    def test_an_order_that_could_open_a_position_is_pointed_out(self):
        says = "An order with only_closes false could open a position, add to one or reverse it."
        for reduces, warned in ((False, True), (True, False), (None, False)):
            self.exchange.orders = {"USDT": [order(reduceOnly=reduces)]}
            (self.warned if warned else self.not_warned)(self.ask(), says)

    def test_a_wrapped_coin_isnt_added_to_the_one_behind_it(self):
        says = "A wrapped or staked coin counts as an asset of its own in exposure, apart from the coin behind it."
        for held, warned in (([coin("BTC", "1", "9")], True), ([coin("USDT", "1", "1")], False), ([], False)):
            self.exchange.wallet["coin"] = held
            (self.warned if warned else self.not_warned)(self.ask(), says)

    def test_a_spot_order_isnt_sized_in_contracts(self):
        for symbol, size_in in (("ETHBTC", "ETH"), ("BTCXUSD", "base currency"), ("NEWUSDT", "base currency"),
                                ("BTCUSDT", "BTC")):
            self.exchange.orders = {"spot": [order(symbol, "Sell", "2")]}
            waiting = self.ask()["orders"][0]
            self.assertEqual((waiting["size"], waiting["size_in"]), (2, size_in))

    def test_an_order_that_may_borrow(self):
        says = "Where may_borrow is shown, the order can borrow what the account doesn't have."
        for kind, sent, borrows in (("spot", "1", True), ("spot", 1, True), ("spot", "0", False), ("spot", "", False),
                                    ("USDT", "1", False)):
            self.exchange.orders = {kind: [order(isLeverage=sent)]}
            answer = self.ask()
            self.assertEqual(answer["orders"][0].get("may_borrow"), borrows or None)
            (self.warned if borrows else self.not_warned)(answer, says)

    def test_an_option_order_priced_by_volatility(self):
        for sent, shown in (("iv", 0.6), ("price", None), ("", None)):
            self.exchange.orders = {"option": [order(OPTION, placeType=sent, orderIv="0.6")]}
            self.assertEqual(self.ask()["orders"][0].get("priced_by_iv"), shown)

    def test_a_coin_that_doesnt_back_the_positions(self):
        """Bybit only counts a coin if it takes that coin and the person has switched it on."""
        for taken, switched_on, shown in ((True, True, None), (True, False, False), (False, True, False)):
            self.exchange.wallet["coin"] = [coin("BTC", "1", "9", marginCollateral=taken, collateralSwitch=switched_on)]
            self.assertIs(self.ask()["accounts"][0]["coins"][0].get("collateral"), shown)

    def test_the_biggest_exposure_comes_first(self):
        self.exchange.wallet["coin"] = [coin("PEPE", "1", "5"), coin("BTC", "-1", "-900"), coin("ETH", "1", "70")]
        self.assertEqual([row["asset"] for row in self.ask()["exposure"]], ["crypto:BTC", "crypto:ETH", "crypto:PEPE"])

    def test_an_exposure_we_dont_know_comes_after_the_ones_we_do(self):
        self.exchange.wallet["coin"] = [coin("BTC", "1", ""), coin("PEPE", "1", "0.5")]
        self.assertEqual([row["asset"] for row in self.ask()["exposure"]], ["crypto:PEPE", "crypto:BTC"])

    def test_dollar_coins_arent_exposure(self):
        for name in ("USD", "USDT", "USDC", "DAI", "FDUSD", "PYUSD", "RLUSD", "TUSD", "USD1", "USDE", "USDS", "USDG",
                     "USDTB"):
            self.exchange.wallet["coin"] = [coin(name, "5", "5")]
            answer = self.ask()
            self.assertEqual((answer["exposure"], len(answer["warnings"])), ([], 1), name)

    def test_a_dollar_coin_with_a_position_on_it_is_exposure(self):
        self.exchange.wallet["coin"] = [coin("USDE", "10000", "10000"), coin("USDT", "5", "5")]
        self.exchange.positions = {"USDT": [position("USDEUSDT", size="10000", markPrice="1")]}
        row = {"asset": "crypto:USDE", "long_usd": 10000, "short_usd": -10000, "net_usd": 0, "options_not_counted": []}
        self.assertEqual(self.ask()["exposure"], [row])
        self.exchange.trouble = {
            POSITIONS: lambda _: None if self.exchange.signed_by == "OTHERKEY" else page_of(),
            BALANCES: lambda _: {**page_of(), "result": {"list": [{**self.exchange.wallet, "coin": []}]}}
            if self.exchange.signed_by == "OTHERKEY" else None}
        self.assertEqual(self.ask(TWO_ACCOUNTS)["exposure"], [row], "the position is in another account")

    def test_a_dollar_coin_isnt_dropped_when_only_its_position_can_be_matched(self):
        self.exchange.public = {**PUBLIC, "spot": []}
        self.exchange.wallet["coin"] = [coin("USDE", "9", "9")]
        self.exchange.positions = {"USDT": [position("USDEUSDT", size="9", markPrice="1")]}
        answer = self.ask()
        self.assertEqual([(row["asset"], row["net_usd"]) for row in answer["exposure"]], [("USDE", 9), ("crypto:USDE", -9)])
        self.warned(answer, "may belong with another row: USDE.")

    def test_every_option_is_named_beside_its_asset(self):
        names = [f"BTC-29JAN27-{strike}-C-USDT" for strike in (90000, 80000, 70000, 60000)]
        self.exchange.positions = {"option": [position(name) for name in names]}
        self.assertEqual(self.ask()["exposure"], [{"asset": "crypto:BTC", "long_usd": 0, "short_usd": 0, "net_usd": 0,
                                                   "options_not_counted": sorted(f"bybit:{name}" for name in names)}])


class WhatIsUnknown(Base):
    def test_what_cant_be_matched_keeps_its_own_name(self):
        self.exchange.wallet["coin"] = [coin("ODD", "3", "30"), coin("BTC", "1", "1")]
        self.exchange.positions = {"USDT": [position("NEWUSDT")], "option": [position("SOL-29JAN27-80-C-USDT")]}
        self.exchange.orders = {"USDT": [order("NEWUSDT")]}
        answer = self.ask()
        self.assertEqual([row["asset"] for row in answer["exposure"]],
                         ["bybit:NEWUSDT", "ODD", "crypto:BTC", "bybit:SOL-29JAN27-80-C-USDT"])
        for row in (answer["positions"][0], answer["orders"][0]):
            self.assertEqual((row["asset"], row["size_in"], row.get("units")), ("bybit:NEWUSDT", "contracts", None))
        self.warned(answer, "We don't know which asset these are on, so they're under their own names and may belong with "
                            "another row: ODD, bybit:NEWUSDT, bybit:SOL-29JAN27-80-C-USDT.")

    def test_a_value_nobody_gave_makes_the_sum_unknown(self):
        self.exchange.wallet["coin"] = [coin("BTC", "1", "")]
        self.exchange.positions = {"USDT": [position()]}
        self.assertEqual(self.ask()["exposure"], [
            {"asset": "crypto:BTC", "long_usd": None, "short_usd": None, "net_usd": None, "options_not_counted": []}])

    def test_an_account_thats_worth_an_unknown_amount(self):
        self.exchange.wallet |= {"totalEquity": "", "totalAvailableBalance": "", "accountMMRate": ""}
        answer = self.ask()
        self.assertEqual((answer["worth_usd"], answer["accounts"][0]["worth_usd"]), (None, None))
        self.warned(answer, "Bybit left out worth_usd, free_usd, maintenance_margin_used_pct for main. It can do that on "
                            "isolated margin.")

    def test_no_liquidation_price_doesnt_look_like_no_risk(self):
        self.exchange.positions = {"USDT": [position(liqPrice=""), position("TSLAUSDT", liqPrice="")]}
        answer = self.ask()
        self.assertIsNone(answer["positions"][0]["liquidation"])
        self.warned(answer, "Bybit gives no liquidation price for bybit:BTCUSDT short (main), bybit:TSLAUSDT short "
                            "(main). That doesn't "
                            "mean it can't be liquidated. Watch maintenance_margin_used_pct.")
        self.not_warned(answer, "can be an estimate")

    def test_two_accounts(self):
        self.exchange.positions = {"USDT": [position(stopLoss="")]}
        answer = self.ask(TWO_ACCOUNTS)
        self.assertEqual(([row["account"] for row in answer["accounts"]], answer["worth_usd"]), (["main", "second"], 40000))
        self.assertEqual([row["account"] for row in answer["positions"]], ["main", "second"])
        self.assertEqual(answer["exposure"][0]["net_usd"], -5600)
        self.warned(answer, "bybit:BTCUSDT short (main), bybit:BTCUSDT short (second)")

    def test_an_account_that_cant_be_read_isnt_zero(self):
        self.exchange.positions = {"option": [position(OPTION)]}
        self.exchange.about = {"readOnly": 0}
        answer = self.ask(TWO_ACCOUNTS)
        self.assertEqual(([row["account"] for row in answer["accounts"]], answer["worth_usd"]), ([], None))
        self.assertEqual([row["what"] for row in answer["missing"]], ["account main on bybit", "account second on bybit"])

    def test_one_account_failing_leaves_the_other(self):
        self.exchange.about = {"readOnly": 1, "userID": 3}
        self.exchange.positions = {"option": [position(OPTION)]}
        answer = self.ask(TWO_ACCOUNTS)
        self.assertEqual(([row["account"] for row in answer["accounts"]], answer["worth_usd"]), (["second"], None))
        self.assertEqual(answer["accounts"][0]["worth_usd"], 20000)
        self.assertEqual(answer["missing"], [{"what": "account main on bybit", "why": (
            "The key wasn't used, because it's for a different account than the uid in the settings file.")}])
        self.assertIsNone(answer["exposure"][0]["options_not_counted"])
        self.warned(answer, "Something couldn't be read, so the lists and exposure may leave things out. See missing.")

    def test_a_part_that_couldnt_be_read_is_missing(self):
        self.exchange.trouble = {BALANCES: TerminalError("unreachable", "x"), ORDERS: ValueError("x"),
                                 FUNDING: ValueError("x")}
        self.exchange.positions = {"USDT": [position(stopLoss=""), position("TSLAUSDT", stopLoss="")]}
        answer = self.ask()
        self.assertEqual((answer["worth_usd"], answer["accounts"][0]["coins"], answer["accounts"][0]["funding_coins"],
                          len(answer["positions"])), (None, None, None, 2))
        self.assertIn({"what": "balances on main", "why": "Couldn't reach Bybit."}, answer["missing"])
        self.assertEqual(sum(row["what"].startswith("orders in ") for row in answer["missing"]), 5)
        self.not_warned(answer, "Bybit left out", "No stop was found")
        self.warned(answer, "No stop is attached to bybit:BTCUSDT short (main), bybit:TSLAUSDT short (main), and "
                            "not all of its "
                            "account's orders could be read, so we don't know whether one is waiting.")

    def test_options_that_couldnt_be_read_arent_no_options(self):
        self.exchange.positions = {"USDT": [position()]}
        self.exchange.trouble = {POSITIONS: lambda given: ValueError() if given["category"] == "option" else None}
        answer = self.ask()
        self.assertIsNone(answer["exposure"][0]["options_not_counted"])
        self.assertEqual([row["what"] for row in answer["missing"]], ["positions in options on main"])

    def test_one_part_of_one_account_is_enough_to_say_so(self):
        self.exchange.positions = {"USDT": [position()]}
        self.exchange.trouble = {POSITIONS: lambda given: ValueError() if given["category"] == "option"
                                 and self.exchange.signed_by == "OTHERKEY" else None}
        answer = self.ask(TWO_ACCOUNTS)
        self.assertEqual((answer["worth_usd"], answer["exposure"][0]["options_not_counted"]), (40000, None))
        self.warned(answer, "Something couldn't be read")

    def test_when_bybits_list_of_markets_is_missing(self):
        self.exchange.positions = {"USDT": [position()]}
        self.exchange.public = {}
        answer = self.ask()
        self.assertEqual(answer["positions"][0]["asset"], "bybit:BTCUSDT")
        self.assertEqual([row["what"] for row in answer["missing"]], ["markets on bybit"])


class Stops(Base):
    NONE = ("No stop was found for bybit:BTCUSDT short (main): none is attached, and no waiting order that only "
            "closes it would "
            "act as one. That may be what was wanted.")

    def test_a_position_without_one_is_pointed_out(self):
        self.exchange.positions = {"USDT": [position(stopLoss="")]}
        answer = self.ask()
        self.assertIsNone(answer["positions"][0]["stop"])
        self.warned(answer, self.NONE)

    def test_what_counts_as_a_stop(self):
        for side, stopping, moves, with_it in (("Sell", "Buy", 1, 2), ("Buy", "Sell", 2, 1)):
            for counts, more in ((True, {}), (True, {"stopOrderType": "StopLoss"}),
                                 (True, {"qty": "0"}), (True, {"qty": "0.05", "cumExecQty": "0.01"}),
                                 (True, {"cumExecQty": ""}),
                                 (True, {"stopOrderType": "StopLoss", "triggerDirection": 0}),
                                 (False, {"stopOrderType": "StopLoss", "triggerDirection": with_it}),
                                 (False, {"stopOrderType": "PartialStopLoss", "triggerDirection": with_it}),
                                 (False, {"stopOrderType": "SomethingNew"}), (False, {"orderStatus": "New"}),
                                 (False, {"orderStatus": "PartiallyFilled", "triggerPrice": ""}),
                                 (True, {"reduceOnly": False, "closeOnTrigger": True}),
                                 (False, {"reduceOnly": False}), (False, {"triggerDirection": with_it}),
                                 (False, {"triggerDirection": 0}), (False, {"side": side}),
                                 (False, {"stopOrderType": "TakeProfit"}), (False, {"symbol": "BTCPERP"}),
                                 (False, {"stopOrderType": ""})):
                with self.subTest(side=side, more=more):
                    self.exchange.positions = {"USDT": [position(side=side, stopLoss="")]}
                    self.exchange.orders = {"USDT": [order(**{**STOP, "side": stopping, "triggerDirection": moves, **more})]}
                    answer = self.ask()
                    (self.not_warned if counts else self.warned)(answer, "No stop was found for")
                    self.not_warned(answer, "only cover", "has a trailing stop")

    def test_stops_for_part_of_a_position_say_how_much(self):
        self.exchange.positions = {"USDT": [position(stopLoss="", size="1")]}
        for size, filled, type_ in (("0.3", "0", "Stop"), ("0.5", "0.2", "PartialStopLoss")):
            stop = order(**{**STOP, "qty": size, "cumExecQty": filled, "stopOrderType": type_})
            self.exchange.orders = {"USDT": [stop]}
            self.warned(self.ask(), "The stops waiting for bybit:BTCUSDT short (main) only cover 0.3 of 1, as far as we can "
                                    "tell. No other fixed stop covers the rest.")
            self.exchange.orders = {"USDT": [{**stop, "orderId": str(n)} for n in range(4)]}
            self.not_warned(self.ask(), "only cover", "No stop")

    def test_a_partial_stop_is_still_mentioned_when_some_orders_werent_read(self):
        self.exchange.positions = {"USDT": [position(stopLoss="", size="1")]}
        self.exchange.orders = {"USDT": [order(**{**STOP, "qty": "0.4"})]}
        self.exchange.trouble = {ORDERS: lambda given: {"retCode": 10016} if given["category"] == "spot" else None}
        answer = self.ask()
        self.warned(answer, "short (main) only cover 0.4 of 1, as far as we can tell. Some orders couldn't be read, so we "
                            "don't know about the rest.")
        self.not_warned(answer, "No stop is attached", "No other fixed stop")

    def test_a_stop_of_an_unknown_size_isnt_a_stop_for_nothing(self):
        says = ("The size of a stop waiting for bybit:BTCUSDT short (main) wasn't given, so we can't tell how much of the "
                "position is covered.")
        self.exchange.positions = {"USDT": [position(stopLoss="", size="1")]}
        for size in (None, ""):
            unsized = order(**{**STOP, "qty": size})
            for others in ([], [order(**{**STOP, "qty": "0.4", "orderId": "2"})]):
                self.exchange.orders = {"USDT": [unsized, *others]}
                answer = self.ask()
                self.warned(answer, says)
                self.not_warned(answer, "only cover", "No stop")
            self.exchange.orders = {"USDT": [unsized, order(**{**STOP, "qty": "1", "orderId": "2"})]}
            self.not_warned(self.ask(), "wasn't given")
        names = ("BTCUSDT", "TSLAUSDT")
        self.exchange.positions = {"USDT": [position(name, stopLoss="") for name in names]}
        self.exchange.orders = {"USDT": [order(name, **{**STOP, "qty": ""}) for name in names]}
        self.warned(self.ask(), "waiting for bybit:BTCUSDT short (main), bybit:TSLAUSDT short (main) wasn't given")

    def test_a_stop_for_the_whole_position_has_a_largest_size(self):
        says = ("Where whole_position is shown, Bybit closes at most its largest order size for that market, so part of "
                "a very big position could stay open.")
        self.exchange.positions = {"USDT": [position(stopLoss="", size="1")]}
        for size, warned in (("0", True), ("1", False)):
            self.exchange.orders = {"USDT": [order(**{**STOP, "qty": size})]}
            answer = self.ask()
            (self.warned if warned else self.not_warned)(answer, says)
            self.not_warned(answer, "only cover", "No stop", "wasn't given")

    def test_a_stop_that_has_gone_off_no_longer_protects(self):
        """Bybit calls an order New once it has been triggered. A limit order can then sit there unfilled."""
        self.exchange.positions = {"USDT": [position(stopLoss="")]}
        gone_off = order(**{**STOP, "orderType": "Limit", "price": "73100", "orderStatus": "New"})
        self.exchange.orders = {"USDT": [gone_off]}
        answer = self.ask()
        self.assertIs(answer["orders"][0]["triggered"], True)
        self.warned(answer, self.NONE)

    def test_one_without_a_trigger_price_or_a_type_can_still_be_seen_to_have_gone_off(self):
        for left_out in ("triggerPrice", "stopOrderType"):
            for status, gone_off in (("PartiallyFilled", True), ("Untriggered", False)):
                self.exchange.orders = {"USDT": [order(**{**STOP, left_out: "", "orderStatus": status})]}
                self.assertIs(self.ask()["orders"][0]["triggered"], gone_off)

    def test_one_that_trails_may_not_have_started(self):
        trailing = order(**{**STOP, "stopOrderType": "TrailingStop", "triggerPrice": "50000"})
        says = ("bybit:BTCUSDT short (main) has a trailing stop, but we can't tell whether it has started. Until it does, "
                "it doesn't stop a loss.")
        for orders in ([trailing], []):
            self.exchange.positions = {"USDT": [position(stopLoss="", trailingStop="500")]}
            self.exchange.orders = {"USDT": orders}
            answer = self.ask()
            self.assertEqual(answer["positions"][0]["trailing_stop_distance"], 500)
            self.warned(answer, says)
            self.not_warned(answer, "No stop was found for")
        self.exchange.positions = {"USDT": [position(stopLoss="", trailingStop="500", size="1")]}
        self.exchange.orders = {"USDT": [trailing, order(**{**STOP, "orderId": "2", "qty": "0.4"})]}
        self.warned(self.ask(), says, "only cover 0.4 of 1")
        self.exchange.orders = {"USDT": [trailing, order(**{**STOP, "orderId": "2", "qty": "1"})]}
        self.not_warned(self.ask(), "has a trailing stop")
        self.exchange.positions = {"USDT": [position(trailingStop="500")]}
        self.not_warned(self.ask(), "has a trailing stop")

    def test_one_that_goes_by_the_margin_rate_is_mentioned_but_isnt_a_stop(self):
        """Bybit closes the position when the account's maintenance margin reaches a rate the person chose."""
        says = ("An order waiting for bybit:BTCUSDT short (main) closes it when the account's maintenance margin reaches a "
                "chosen rate. It doesn't go by the price, so it isn't counted as a stop.")
        by_rate = {**STOP, "stopOrderType": "MmRateClose", "triggerPrice": "", "triggerDirection": 0}
        self.exchange.orders = {"USDT": [order(**by_rate)]}
        self.exchange.positions = {"USDT": [position(stopLoss="")]}
        answer = self.ask()
        self.assertEqual((answer["orders"][0]["trigger_type"], answer["orders"][0]["trigger"]), ("margin_rate", None))
        self.warned(answer, self.NONE, says)
        self.exchange.orders["USDT"].append(order(**{**STOP, "triggerDirection": 2, "orderId": "2"}))
        self.warned(self.ask(), says)
        for more in ({"side": "Sell"}, {"orderStatus": "New"}, {"reduceOnly": False}, {"symbol": "BTCPERP"}):
            self.exchange.orders = {"USDT": [order(**by_rate | more)]}
            self.not_warned(self.ask(), "chosen rate")
        self.exchange.orders = {"USDT": [order(**by_rate)]}
        self.exchange.positions = {"USDT": [position()]}
        self.not_warned(self.ask(), "chosen rate")
        names = ("BTCUSDT", "TSLAUSDT")
        self.exchange.positions = {"USDT": [position(name, stopLoss="") for name in names]}
        self.exchange.orders = {"USDT": [order(name, **by_rate) for name in names]}
        self.warned(self.ask(), "waiting for bybit:BTCUSDT short (main), bybit:TSLAUSDT short (main) closes it when")

    def test_an_attached_stop_covers_no_more_than_the_stops_that_are_waiting(self):
        """The one on the position doesn't say how much it's for."""
        self.exchange.positions = {"USDT": [position(size="1")]}
        for size, warned in (("0.3", True), ("1", False), ("0", False)):
            self.exchange.orders = {"USDT": [order(**{**STOP, "qty": size, "stopOrderType": "PartialStopLoss"})]}
            (self.warned if warned else self.not_warned)(
                self.ask(), "The stops waiting for bybit:BTCUSDT short (main) only cover 0.3 of 1")
        for orders in ([], [order(**{**STOP, "qty": "0.3", "stopOrderType": "TakeProfit"})]):
            self.exchange.orders = {"USDT": orders}
            self.not_warned(self.ask(), "only cover", "No stop")

    def test_a_long_and_a_short_in_one_market_are_told_apart(self):
        long, short = position(side="Buy", positionIdx=1), position(positionIdx=2)
        for bare, covered, named in ((long, short, "long"), (short, long, "short")):
            bare = {**bare, "stopLoss": "", "liqPrice": ""}
            for rows in ([bare, covered], [covered, bare]):
                self.exchange.positions = {"USDT": rows}
                self.warned(self.ask(), f"No stop was found for bybit:BTCUSDT {named} (main):",
                            f"Bybit gives no liquidation price for bybit:BTCUSDT {named} (main).",
                            "A liquidation price can be an estimate")

    def test_a_stop_for_one_side_of_a_hedge_isnt_one_for_the_other(self):
        """A closing order may come without reduceOnly, and the same order on the other side opens more."""
        hedge = [position(side="Buy", positionIdx=1, stopLoss=""), position(positionIdx=2, stopLoss="")]
        self.exchange.positions = {"USDT": hedge}
        for side, moves, number, bare in (("Sell", 2, 1, ["short"]), ("Buy", 1, 2, ["long"]),
                                          ("Sell", 2, 2, ["long", "short"]), ("Buy", 1, 1, ["long", "short"])):
            for reduces in (True, False):
                stop = {**STOP, "side": side, "triggerDirection": moves, "positionIdx": number, "reduceOnly": reduces}
                self.exchange.orders = {"USDT": [order(**stop)]}
                names = ", ".join(f"bybit:BTCUSDT {name} (main)" for name in bare)
                self.warned(self.ask(), f"No stop was found for {names}: none is attached")

    def test_the_side_of_a_hedge_is_shown_when_there_is_one(self):
        for number, shown in ((1, {"hedge_side": "long"}), (2, {"hedge_side": "short"}), (0, {}),
                              (None, {"hedge_side": None})):
            self.exchange.positions = {"USDT": [position(positionIdx=number)]}
            self.exchange.orders = {"USDT": [order(positionIdx=number)]}
            answer = self.ask()
            for row in (answer["positions"][0], answer["orders"][0]):
                self.assertEqual({key: value for key, value in row.items() if key == "hedge_side"}, shown)

    def test_a_stop_past_the_liquidation_price_may_come_too_late(self):
        says = "is at or past the liquidation price, so Bybit could close it first"
        for side, other, moves, level, stop, late in (
                ("Sell", "Buy", 1, "95000", "95000", True), ("Sell", "Buy", 1, "95000", "94000", False),
                ("Buy", "Sell", 2, "45000", "45000", True), ("Buy", "Sell", 2, "45000", "46000", False),
                ("Sell", "Buy", 1, "50000", "73000", False), ("Buy", "Sell", 2, "95000", "60000", False),
                ("Sell", "Buy", 1, "70000", "73000", False), ("Buy", "Sell", 2, "70000", "60000", False)):
            waiting = order(**{**STOP, "side": other, "triggerDirection": moves, "triggerPrice": stop})
            for attached, orders in ((stop, []), ("", [waiting])):
                self.exchange.positions = {"USDT": [position(side=side, stopLoss=attached, liqPrice=level)]}
                self.exchange.orders = {"USDT": orders}
                (self.warned if late else self.not_warned)(self.ask(), says)
        for unknown in ("liqPrice", "markPrice"):
            self.exchange.positions = {"USDT": [position(**{"stopLoss": "99000", unknown: ""})]}
            self.not_warned(self.ask(), says)
        self.exchange.positions = {"USDT": [position(stopLoss="99000"), position("TSLAUSDT", stopLoss="99000")]}
        self.warned(self.ask(), "A stop for bybit:BTCUSDT short (main), bybit:TSLAUSDT short (main) is at or past")

    def test_which_price_sets_a_stop_off(self):
        says = ("A stop for bybit:BTCUSDT short (main) goes by the last traded price or an index, but liquidation goes by "
                "the mark price, so the stop may not go off first.")
        for theirs, ours, warned in (("LastPrice", "last", True), ("IndexPrice", "index", True),
                                     ("MarkPrice", "mark", False), ("UNKNOWN", None, False), ("", None, False),
                                     (None, None, False)):
            for level in ("95000", ""):
                self.exchange.positions = {"USDT": [position(liqPrice=level)]}
                self.exchange.orders = {"USDT": [order(**{**STOP, "triggerBy": theirs})]}
                answer = self.ask()
                self.assertEqual(answer["orders"][0]["trigger_goes_by"], ours)
                (self.warned if warned and level else self.not_warned)(answer, says)
        self.exchange.orders = {"USDT": [order(triggerBy="LastPrice")]}
        self.assertNotIn("trigger_goes_by", self.ask()["orders"][0])
        names = ("BTCUSDT", "TSLAUSDT")
        self.exchange.positions = {"USDT": [position(name) for name in names]}
        self.exchange.orders = {"USDT": [order(name, **{**STOP, "triggerBy": "LastPrice"}) for name in names]}
        self.warned(self.ask(), "A stop for bybit:BTCUSDT short (main), bybit:TSLAUSDT short (main) goes by the last")

    def test_a_stop_with_a_limit_may_not_fill(self):
        says = "turns into a limit order when it goes off, so it may not fill."
        for kind, attached, price, warned in (("Limit", "", "73100", True), ("Limit", "73000", "73100", True),
                                              ("Market", "", "0", False)):
            self.exchange.positions = {"USDT": [position(stopLoss=attached)]}
            self.exchange.orders = {"USDT": [order(**{**STOP, "orderType": kind, "price": price})]}
            (self.warned if warned else self.not_warned)(self.ask(), says)
        self.exchange.positions["USDT"].append(position("TSLAUSDT"))
        self.exchange.orders["USDT"] = [order(name, **{**STOP, "orderType": "Limit"}) for name in ("BTCUSDT", "TSLAUSDT")]
        self.warned(self.ask(), "A stop for bybit:BTCUSDT short (main), bybit:TSLAUSDT short (main) turns into")

    def test_a_stop_attached_to_a_position_is_only_as_clear_as_its_order(self):
        says = "isn't among the waiting orders, so we can't tell which price sets it off"
        for attached, orders, warned in (("73000", [], True), ("73000", [order(**STOP)], False), ("", [], False),
                                         ("73000", [order(**{**STOP, "stopOrderType": "TakeProfit"})], True)):
            self.exchange.positions, self.exchange.orders = {"USDT": [position(stopLoss=attached)]}, {"USDT": orders}
            (self.warned if warned else self.not_warned)(self.ask(), says)
        self.exchange.positions, self.exchange.orders = {"USDT": [position(), position("TSLAUSDT")]}, {}
        self.warned(self.ask(), "The stop attached to bybit:BTCUSDT short (main), bybit:TSLAUSDT short (main) isn't among")

    def test_a_stop_attached_to_an_order_says_what_it_does(self):
        limit = "Where stop_limit or take_profit_limit is shown, it turns into a limit order at that price when it goes off"
        late = "Where stop_goes_by is last or index, liquidation goes by the mark price, so the stop may not go off first."
        partly = "Where stop_whole_position is false, that stop only covers what its own order fills."
        kept = {"stop": 62000, "stop_goes_by": "mark", "stop_whole_position": True}
        for sent, shown, warned in (
                ({"slTriggerBy": "MarkPrice", "tpslMode": "Full"}, kept, []),
                ({"slTriggerBy": "LastPrice", "tpslMode": "Full"}, {**kept, "stop_goes_by": "last"}, [late]),
                ({"slTriggerBy": "IndexPrice", "tpslMode": "Full"}, {**kept, "stop_goes_by": "index"}, [late]),
                ({"slTriggerBy": "MarkPrice", "tpslMode": "Partial", "slLimitPrice": "61900"},
                 {**kept, "stop_whole_position": False, "stop_limit": 61900}, [limit, partly]),
                ({}, {"stop": 62000, "stop_goes_by": None}, [])):
            self.exchange.orders = {"USDT": [order(stopLoss="62000", **sent)]}
            answer = self.ask()
            self.assertEqual({key: value for key, value in answer["orders"][0].items() if key.startswith("stop")}, shown)
            for text in (limit, late, partly):
                (self.warned if text in warned else self.not_warned)(answer, text)
        self.exchange.orders = {"USDT": [order(takeProfit="80000", tpLimitPrice="80100", tpslMode="Partial",
                                               slTriggerBy="LastPrice")]}
        answer = self.ask()
        self.assertEqual((answer["orders"][0]["take_profit"], answer["orders"][0]["take_profit_limit"]), (80000, 80100))
        self.assertEqual([key for key in answer["orders"][0] if key.startswith("stop")], ["stop"])
        self.warned(answer, limit)
        self.not_warned(answer, late, partly)
        self.exchange.orders = {"USDT": [order(slLimitPrice="61900")]}
        self.not_warned(self.ask(), limit)

    def test_a_big_position_is_written_out(self):
        self.exchange.positions = {"USDT": [position(stopLoss="", size="33333333333")]}
        self.exchange.orders = {"USDT": [order(**{**STOP, "qty": "11111111111.5"})]}
        self.warned(self.ask(), "only cover 11111111111.5 of 33333333333,")

    def test_another_accounts_stop_doesnt_count(self):
        self.exchange.positions = {"USDT": [position(stopLoss="")]}
        self.exchange.orders = {"USDT": [order(**STOP)]}
        self.exchange.trouble = {ORDERS: lambda given: None if self.exchange.signed_by == "OTHERKEY" else page_of()}
        self.warned(self.ask(TWO_ACCOUNTS), self.NONE)

    def test_an_option_isnt_expected_to_have_one(self):
        self.exchange.positions = {"option": [position(OPTION, stopLoss="")]}
        self.not_warned(self.ask(), "No stop was found for")

    def test_orders_that_need_explaining(self):
        for size, whole in (("0", True), ("", False), ("1", False)):
            self.exchange.orders = {"USDT": [order(**{**STOP, "qty": size})]}
            self.assertEqual(self.ask()["orders"][0].get("whole_position", False), whole)
        self.exchange.orders = {"USDT": [order(**{**STOP, "stopOrderType": "TrailingStop"})]}
        answer = self.ask()
        self.warned(answer, "For a trailing stop, trigger is where it starts to trail, not where it closes.")

    def test_a_position_bybit_is_closing_itself(self):
        self.exchange.positions = {"USDT": [position(), position("TSLAUSDT", positionStatus="Liq")]}
        self.warned(self.ask(), "Bybit is closing bybit:TSLAUSDT short (main) itself. It's being liquidated, or cut down "
                                "to cover another trader's loss.")
        self.exchange.positions = {"USDT": [position(positionStatus="Adl")]}
        self.warned(self.ask(), "Bybit is closing bybit:BTCUSDT short (main) itself")
        self.exchange.positions = {"USDT": [position(positionStatus="Adl"), position("TSLAUSDT", positionStatus="Liq")]}
        self.warned(self.ask(), "closing bybit:BTCUSDT short (main), bybit:TSLAUSDT short (main) itself")
        self.exchange.positions = {"USDT": [position()]}
        self.not_warned(self.ask(), "Bybit is closing")


class CloseOnly(Base):
    SAYS = "Bybit only lets bybit:BTCUSDT short (main) get smaller, because it's lowering how big a position can be."

    def test_a_position_that_can_only_get_smaller(self):
        soon = {"mmrSysUpdatedTime": "1797928320000", "leverageSysUpdatedTime": "1797931920000"}
        self.exchange.positions = {"USDT": [position(isReduceOnly=True, **soon)]}
        answer = self.ask()
        self.assertEqual({key: answer["positions"][0][key] for key in (
            "can_only_shrink", "maintenance_margin_changes", "leverage_changes")}, {
            "can_only_shrink": True, "maintenance_margin_changes": "2026-12-22T08:32:00Z",
            "leverage_changes": "2026-12-22T09:32:00Z"})
        self.warned(answer, self.SAYS, "At maintenance_margin_changes or leverage_changes, Bybit changes that itself, which "
                                       "can bring liquidation closer.")

    def test_only_the_times_it_gives(self):
        self.exchange.positions = {"USDT": [position(isReduceOnly=True, mmrSysUpdatedTime="1797928320000")]}
        answer = self.ask()
        self.assertNotIn("leverage_changes", answer["positions"][0])
        self.warned(answer, "bring liquidation closer")
        self.exchange.positions = {"USDT": [position(isReduceOnly=True)]}
        answer = self.ask()
        self.assertNotIn("maintenance_margin_changes", answer["positions"][0])
        self.warned(answer, self.SAYS)
        self.not_warned(answer, "bring liquidation closer")

    def test_a_change_that_has_already_been_made_isnt_shown(self):
        """Without isReduceOnly, Bybit's times are for the last change it made."""
        self.exchange.positions = {"USDT": [position(**dict.fromkeys(("mmrSysUpdatedTime", "leverageSysUpdatedTime"),
                                                                     "1797000000000"))]}
        answer = self.ask()
        self.assertEqual({"can_only_shrink", "maintenance_margin_changes", "leverage_changes"} & {*answer["positions"][0]},
                         set())
        self.not_warned(answer, "get smaller", "bring liquidation closer")

    def test_a_time_that_makes_no_sense_only_costs_that_account(self):
        for time in ("mmrSysUpdatedTime", "leverageSysUpdatedTime"):
            strange = page_of(position(isReduceOnly=True, **{time: "1e300"}))
            self.exchange.trouble = {POSITIONS: lambda _, strange=strange:
                                     strange if self.exchange.signed_by == "OTHERKEY" else None}
            answer = self.ask(TWO_ACCOUNTS)
            self.assertEqual([row["account"] for row in answer["accounts"]], ["main"])
            self.assertEqual([row["what"] for row in answer["missing"]], ["account second on bybit"])

    def test_two_of_them(self):
        self.exchange.positions = {"USDT": [position(isReduceOnly=True), position("TSLAUSDT", isReduceOnly=True)]}
        self.warned(self.ask(), "Bybit only lets bybit:BTCUSDT short (main), bybit:TSLAUSDT short (main) get smaller")


class Net(Base):
    """What wasn't read could be on the other side, so there's no net figure without all of it."""

    def test_it_needs_every_list_of_positions_and_the_balances(self):
        self.exchange.wallet["coin"] = [coin("BTC", "1", "70000")]
        self.assertEqual(self.ask()["exposure"][0]["net_usd"], 70000)
        for address, given, net in ((POSITIONS, {"category": "inverse"}, None), (POSITIONS, {"category": "option"}, 70000),
                                    (ORDERS, {"category": "inverse"}, 70000)):
            self.exchange.trouble = {address: lambda asked, given=given: {"retCode": 10016} if given.items() <= asked.items()
                                     else None}
            answer = self.ask()
            self.assertEqual((answer["exposure"][0]["long_usd"], answer["exposure"][0]["net_usd"]), (70000, net))
            self.warned(answer, "If net_usd or options_not_counted is null, that's why.")
        self.exchange.positions = {"inverse": [position("BTCUSD", size="100")]}
        self.exchange.trouble = {BALANCES: {"retCode": 10016}}
        self.assertIsNone(self.ask()["exposure"][0]["net_usd"])

    def test_it_needs_every_account(self):
        self.exchange.wallet["coin"] = [coin("BTC", "1", "70000")]
        self.exchange.trouble = {KEY_INFO: lambda _: {"retCode": 10016} if self.exchange.signed_by == "OTHERKEY" else None}
        self.assertIsNone(self.ask(TWO_ACCOUNTS)["exposure"][0]["net_usd"])


class Accounts(Base):
    def test_an_empty_name_isnt_every_account(self):
        with self.assertRaises(TerminalError) as caught:
            self.ask(account="")
        self.assertEqual(caught.exception.code, "not_found")

    def test_the_same_account_isnt_counted_twice_whatever_its_called(self):
        main = SETTINGS["accounts"]["main"]
        for names in (("", "again"), ("again", ""), ("main", "again")):
            answer = self.ask({"accounts": dict.fromkeys(names, main)})
            self.assertEqual(([row["worth_usd"] for row in answer["accounts"]], len(answer["missing"])), ([20000], 1), names)

    def test_no_accounts_says_how_to_add_one(self):
        with self.assertRaises(TerminalError) as caught:
            self.ask({"accounts": {}})
        problem = caught.exception.as_dict()
        self.assertEqual(problem["error"], "needs_key")
        self.assertIn("The person has to put the key in the file themselves", problem["message"])
        self.assertIn("read-only", " ".join(problem["steps"]))
        self.assertEqual(problem["looks_like"],
                         {"bybit": {"accounts": {"main": {"key": "...", "secret": "...", "uid": "12345678"}}}})
        self.assertEqual(self.exchange.asked, [])

    def test_the_example_it_shows_is_a_shape_it_takes(self):
        with self.assertRaises(TerminalError) as caught:
            self.ask({"accounts": {}})
        self.assertEqual(bybit_source(self.exchange, caught.exception.details["looks_like"]["bybit"]).accounts(), ["main"])

    def test_one_account_by_name(self):
        answer = self.ask(TWO_ACCOUNTS, account="second")
        self.assertEqual(([row["account"] for row in answer["accounts"]], answer["worth_usd"]), (["second"], 20000))
        self.assertEqual(answer["missing"], [
            {"what": "account main on bybit", "why": "Left out, because you asked for second."}])
        self.not_warned(answer, "couldn't be read")

    def test_an_account_that_isnt_there(self):
        with self.assertRaisesRegex(TerminalError, "^There's no account with that name$") as caught:
            self.ask(TWO_ACCOUNTS, account="thrid")
        self.assertEqual((caught.exception.code, caught.exception.details), ("not_found", {"choices": ["main", "second"]}))


    def test_one_without_a_usable_name_never_takes_the_place_of_another(self):
        """If it did, that one would be gone from the total without a word."""
        for place, step in ((2, 1), (1, -1)):
            named = {f"number {place} in the settings file": SETTINGS["accounts"]["main"], "half": {}}
            answer = self.ask({"accounts": dict(list(named.items())[::step])})
            self.assertEqual([row["worth_usd"] for row in answer["accounts"]], [20000])
            self.assertEqual((answer["worth_usd"], len(answer["missing"])), (None, 1))


class NothingIsSaved(Base):
    def test_reading_an_account_changes_nothing_in_the_database(self):
        t = account_terminal(self.exchange)
        t.catalog.markets()
        before = self.dump(t)
        self.exchange.positions, self.exchange.orders = {"USDT": [position()]}, {"USDT": [order()]}
        t.portfolio()
        for trouble in ({KEY_INFO: TerminalError("unreachable", "x")},
                        {BALANCES: ValueError("x"), POSITIONS: ValueError("x")}):
            self.exchange.trouble = trouble
            t.portfolio()
        self.assertEqual(self.dump(t), before)

    def test_the_market_list_is_the_only_thing_it_may_save(self):
        t = account_terminal(self.exchange)
        t.portfolio()
        with closing(t.store.db.execute("select key from notes")) as rows:
            self.assertEqual({row["key"].split(":")[0] for row in rows}, {"markets", "health"})

    @staticmethod
    def dump(t):
        return "\n".join(t.store.db.iterdump())


class Together(unittest.TestCase):
    def test_a_real_answer_can_be_sent(self):
        json.dumps(account_terminal(Exchange()).portfolio(), allow_nan=False)
