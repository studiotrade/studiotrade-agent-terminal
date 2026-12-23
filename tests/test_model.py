import unittest

from agent_terminal.model import Happening, Kind, Line, PaysOn, Question, Quote, TimeFrom, from_iso, iso

from .fakes import NIGHT, market


class Model(unittest.TestCase):
    def test_values_need_names_so_their_order_cant_matter(self):
        with self.assertRaises(TypeError):
            Quote("bybit:BTCUSDT", 0.0)

    def test_refuses_what_it_doesnt_know(self):
        self.assertIs(market("bybit:BTCUSDT", "crypto:BTC", kind="perp").kind, Kind.PERP)
        for wrong in ({"kind": "option"}, {"unit": "EUR"}, {"link": "probably"}):
            with self.assertRaises(ValueError, msg=wrong):
                market("bybit:BTCUSDT", "crypto:BTC", **wrong)

    def test_the_price_is_the_middle_and_failing_that_the_last_trade_then_the_mark(self):
        for price, given in ((100.0, {"bid": 98.0, "ask": 102.0, "last": 7.0, "mark": 8.0}),
                             (7.0, {"bid": 98.0, "last": 7.0, "mark": 8.0}), (7.0, {"ask": 102.0, "last": 7.0, "mark": 8.0}),
                             (8.0, {"mark": 8.0}), (8.0, {"last": 0.0, "mark": 8.0}), (0.0, {"last": 0.0}), (None, {})):
            self.assertEqual(Quote(market="bybit:BTCUSDT", time=NIGHT, **given).price, price, given)

    def test_what_a_venue_leaves_out_stays_empty(self):
        bare = market("bybit:BTCUSDT", "crypto:BTC")
        question = Question(source="bybit", title="Invented", pays_on=PaysOn.TOUCH, ends=NIGHT, decided_by="Bybit", lines=[])
        quote = Quote(market="bybit:BTCUSDT", time=NIGHT)
        self.assertEqual((bare.name, bare.region, bare.words), ("",) * 3)
        self.assertEqual((quote.note, Line(market="yes").outcome, question.rules), ("",) * 3)
        self.assertEqual((quote.time_from, question.time), ("exchange", None))

    def test_times_are_in_utc_to_the_second(self):
        self.assertEqual((iso(NIGHT + 0.75), iso(None)), ("2026-12-22T08:22:00Z", None))
        for text in ("2026-12-22T08:22:00", "2026-12-22T08:22:00Z", "2026-12-22T03:22:00-05:00"):
            self.assertEqual(from_iso(text), NIGHT, text)

    def test_the_words_agents_look_for_stay_the_same(self):
        self.assertEqual([*Happening], ["split", "reverse_split", "dividend"])
        self.assertEqual([*TimeFrom], ["exchange", "last_trade", "published"])
        self.assertEqual([*Kind], ["perp", "future", "spot", "token", "stock", "options", "official", "index", "loan"])
