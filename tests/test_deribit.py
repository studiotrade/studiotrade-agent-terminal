import unittest

from agent_terminal.greeks import YEAR, price
from agent_terminal.model import Side
from agent_terminal.sources import deribit

START = 1_800_000_000_000
EXPIRY = START + YEAR * 1000


def listing(name, base="BTC", settled="BTC", kind="reversed", **more):
    return {"instrument_name": name, "base_currency": base, "settlement_currency": settled, "instrument_type": kind,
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

    def test_one_set_of_options_for_each_way_they_pay(self):
        found = {m.id: m for m in self.source([
            listing("BTC-1JAN28-100-C"), listing("BTC-1JAN28-100-P"), listing("BTC_USDC-1JAN28-100-C", settled="USDC"),
            listing("NEW_EURR-1JAN28-100-C", base="NEW", settled="EURR")]).markets()}
        self.assertEqual({name: (m.asset, m.unit, m.kind) for name, m in found.items()},
                         {"deribit:options/BTC": ("crypto:BTC", "USD", "options"),
                          "deribit:options/BTC_USDC": ("crypto:BTC", "USDC", "options")})

    def test_prices_in_coins_are_turned_into_dollars(self):
        """The dollars are what it costs today, so they use the index. Volatility uses the forward."""
        fair = price(Side.CALL, 100, 100, YEAR, 0.2) / 100
        source = self.source([listing("BTC-1JAN28-100-C")], [summary("BTC-1JAN28-100-C", fair, None, fair)])
        chain = source.options(source.markets()[0])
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
        chain = source.options(source.markets()[0])
        option, = chain.options
        self.assertEqual((option.market, option.bid, option.coin_bid, option.bid_iv, option.iv),
                         ("deribit:XRP_USDC-1JAN28-100-P", fair, None, 0.2, 0.6891))
        self.assertEqual((chain.terms.quoted_in, chain.terms.contract_size), ("USDC", 1000))
        self.assertTrue(any(url.endswith("index_name=xrp_usdc") for url in self.asked))

    def test_an_option_at_its_last_moment_has_no_greeks(self):
        source = self.source([listing("BTC-1JAN28-100-C", expiration_timestamp=START)],
                             [summary("BTC-1JAN28-100-C", 0.1, 0.2, 0.1)])
        option, = source.options(source.markets()[0]).options
        self.assertEqual((option.delta, option.bid_iv), (None, None))
