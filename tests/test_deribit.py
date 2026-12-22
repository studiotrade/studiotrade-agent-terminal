import unittest

from agent_terminal.errors import TerminalError
from agent_terminal.greeks import YEAR, price
from agent_terminal.model import Side
from agent_terminal.sources import deribit

from .fakes import market

START = 1_800_000_000_000
EXPIRY = START + YEAR * 1000


def listing(name, base="BTC", settled="BTC", kind="reversed", **more):
    return {"instrument_name": name, "base_currency": base, "settlement_currency": settled, "instrument_type": kind,
            "kind": "option",
            "option_type": "call" if name.endswith("C") else "put", "strike": 100.0, "expiration_timestamp": EXPIRY,
            "contract_size": 1, "min_trade_amount": 0.1, "state": "open", **more}


def summary(name, bid, ask, mark, **more):
    return {"instrument_name": name, "bid_price": bid, "ask_price": ask, "mark_price": mark, "mark_iv": 20.0,
            "underlying_price": 100.0, "open_interest": 5.0, "volume": 1.0, "creation_timestamp": START, **more}


class Deribit(unittest.TestCase):
    def source(self, listed, summaries=()):
        self.asked = []

        def fetch(url):
            self.asked.append(url)
            if "index_price" in url:
                return {"result": {"index_price": 98.0}}
            return {"result": listed if "/get_instruments" in url else summaries}
        return deribit.Source({}, fetch)

    def option_sets(self, source):
        return [found for found in source.markets() if found.kind == "options"]

    def test_one_set_of_options_for_each_way_they_pay(self):
        found = {m.id: m for m in self.option_sets(self.source([
            listing("BTC-1JAN28-100-C"), listing("BTC-1JAN28-100-P"), listing("BTC_USDC-1JAN28-100-C", settled="USDC"),
            listing("NEW_EURR-1JAN28-100-C", base="NEW", settled="EURR")]))}
        self.assertEqual({name: (m.asset, m.unit, m.kind) for name, m in found.items()},
                         {"deribit:options/BTC": ("crypto:BTC", "USD", "options"),
                          "deribit:options/BTC_USDC": ("crypto:BTC", "USDC", "options")})

    def traded(self, name, base="BTC", quoted="USDC", period="perpetual", tracks="crypto", kind="future"):
        return {"instrument_name": name, "base_currency": base, "quote_currency": quoted, "settlement_period": period,
                "underlying_type": tracks, "kind": kind, "state": "open"}

    def test_perpetuals_futures_and_spot(self):
        found = {m.symbol: (m.asset, m.kind, m.unit, m.units) for m in self.source([
            self.traded("BTC-PERPETUAL", quoted="USD"), self.traded("BTC_USDC-26MAR27", period="month"),
            self.traded("1000PEPE_USDC-PERPETUAL", "1000PEPE"), self.traded("NVDA_USDC-PERPETUAL", "NVDA", tracks="equity"),
            self.traded("WTIOIL_USDC-PERPETUAL", "WTIOIL", tracks="commodity"),
            self.traded("NEW-PERPETUAL", "NEW", tracks="?"), {**self.traded("OLD-PERPETUAL", "OLD"), "state": "closed"},
            self.traded("BTC_USDC", period=None, kind="spot"),
            self.traded("ETH_BTC", "ETH", "BTC", None, kind="spot")]).markets() if m.kind != "index"}
        self.assertEqual(found, {
            "BTC-PERPETUAL": ("crypto:BTC", "perp", "USD", 1), "BTC_USDC-26MAR27": ("crypto:BTC", "future", "USDC", 1),
            "1000PEPE_USDC-PERPETUAL": ("crypto:PEPE", "perp", "USDC", 1000),
            "NVDA_USDC-PERPETUAL": ("stock:NVDA", "perp", "USDC", 1),
            "WTIOIL_USDC-PERPETUAL": ("commodity:WTI", "perp", "USDC", 1), "NEW-PERPETUAL": ("other:NEW", "perp", "USDC", 1),
            "BTC_USDC": ("crypto:BTC", "spot", "USDC", 1)})

    def test_contracts_sized_in_dollars_are_turned_into_coins(self):
        """10 dollars at a price of 5 is 2 coins. The newer contracts already count in coins."""
        prices = [{"instrument_name": name, "creation_timestamp": START, "bid_price": 4.0, "ask_price": None, "last": 5.0,
                   "mark_price": 5.0, "open_interest": 10.0, "funding_8h": 0.001}
                  for name in ("BTC-PERPETUAL", "BTC_USDC-PERPETUAL")]

        def fetch(url):
            return {"result": {"timestamp": START, "bids": [[5.0, 10.0]], "asks": []} if "order_book" in url else prices}
        source = deribit.Source({}, fetch)
        for name, unit, size, dollars in (("BTC-PERPETUAL", "USD", 2, 10), ("BTC_USDC-PERPETUAL", "USDC", 10, 50)):
            traded = market(f"deribit:{name}", "crypto:BTC", unit=unit)
            self.assertEqual(source.book(traded).bids, [(5.0, size)], name)
            quote = source.quote(traded)
            self.assertEqual((quote.open_interest_usd, quote.ask, quote.funding_hours), (dollars, None, 8), name)

    def test_the_volatility_index_is_the_newest_figure_and_not_a_price(self):
        rows = [[START, 60, 62, 59, 61], [START + 1000, 61, 66, 61, 65.3]]

        def fetch(url):
            self.asked = url
            return {"result": {"data": rows}}
        source = deribit.Source({}, fetch)
        index = source._volatility_index("ETH")
        quote = source.quote(index)
        self.assertEqual((index.asset, quote.last, quote.time, quote.bid), ("index:ETHDVOL", 65.3, START / 1000 + 1, None))
        self.assertIn("currency=ETH&", self.asked)
        self.assertEqual([row.close for row in source.history(index, "1d", 1)], [65.3])
        self.assertRaises(TerminalError, source.history, index, "5m", 1)
        rows.clear()
        self.assertRaises(TerminalError, source.quote, index)

    def test_a_market_that_disappears_is_an_error(self):
        with self.assertRaisesRegex(TerminalError, "no price for GONE"):
            self.source([]).quote(market("deribit:GONE", "crypto:BTC", unit="USDC"))

    def test_prices_in_coins_are_turned_into_dollars(self):
        """The dollars are what it costs today, so they use the index. Volatility uses the forward."""
        fair = price(Side.CALL, 100, 100, YEAR, 0.2) / 100
        source = self.source([listing("BTC-1JAN28-100-C")], [summary("BTC-1JAN28-100-C", fair, None, fair)])
        chain = source.options(self.option_sets(source)[0])
        option, = chain.options
        self.assertEqual((option.coin_bid, option.coin_mark, option.coin_ask, option.ask, option.ask_iv),
                         (fair, fair, None, None, None))
        self.assertAlmostEqual(option.bid, fair * 98)
        self.assertEqual((option.iv, option.bid_iv, chain.index, chain.terms.quoted_in), (0.2, 0.2, 98.0, "BTC"))
        self.assertAlmostEqual(option.delta, 0.53983, 5)

    def test_dollar_options_keep_their_prices_and_only_their_own_family(self):
        fair = price(Side.PUT, 100, 100, YEAR, 0.2)
        names = ("XRP_USDC-1JAN28-100-P", "XLM_USDC-1JAN28-100-P")
        source = self.source([listing(name, base=name[:3], settled="USDC", kind="linear", contract_size=1000)
                              for name in names],
                             [summary(name, fair, fair, fair, mark_iv=68.91) for name in names])
        chain = source.options(self.option_sets(source)[0])
        option, = chain.options
        self.assertEqual((option.market, option.bid, option.coin_bid, option.bid_iv, option.iv),
                         ("deribit:XRP_USDC-1JAN28-100-P", fair, None, 0.2, 0.6891))
        self.assertEqual((chain.terms.quoted_in, chain.terms.contract_size), ("USDC", 1000))
        self.assertTrue(any(url.endswith("index_name=xrp_usdc") for url in self.asked))

    def test_an_option_at_its_last_moment_has_no_greeks(self):
        source = self.source([listing("BTC-1JAN28-100-C", expiration_timestamp=START)],
                             [summary("BTC-1JAN28-100-C", 0.1, 0.2, 0.1)])
        option, = source.options(self.option_sets(source)[0]).options
        self.assertEqual((option.delta, option.bid_iv), (None, None))
