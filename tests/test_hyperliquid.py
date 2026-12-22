"""Samples are invented, but shaped like the real thing."""

import unittest

from agent_terminal.sources import hyperliquid


class Hyperliquid(unittest.TestCase):
    def source(self, note):
        def fetch(url, body):
            return {"perpConciseAnnotations": [["xyz:TSLA", {"category": "stocks", "keywords": ["tesla"]}],
                                               ["xyz:CL", {"category": "commodities"}]],
                    "allPerpMetas": [{"universe": [{"name": "BTC"}, {"name": "kPEPE"},
                                                   {"name": "GONE", "isDelisted": True}]},
                                     {"universe": [{"name": "xyz:TSLA"}, {"name": "xyz:CL"}, {"name": "io:MYSTERY"}]}],
                    "perpAnnotation": {"description": note}}[body["type"]]
        return hyperliquid.Source({}, fetch)

    def test_what_each_market_tracks(self):
        found = {m.symbol: (m.asset, m.units) for m in self.source("").markets()}
        self.assertEqual(found, {"BTC": ("crypto:BTC", 1), "kPEPE": ("crypto:PEPE", 1000), "xyz:TSLA": ("stock:TSLA", 1),
                                 "xyz:CL": ("commodity:WTI", 1), "io:MYSTERY": ("other:MYSTERY", 1)})

    def test_confirmed_only_when_the_venue_names_the_share(self):
        for note, expected in (("Tracks 1 share of Tesla (Nasdaq: TSLA)", "confirmed"), ("Tracks Tesla", "ticker_only"),
                               ("Tracks Ford (NYSE: F)", "ticker_only")):
            source = self.source(note)
            tesla = next(m for m in source.markets() if m.symbol == "xyz:TSLA")
            self.assertEqual(source.confirm(tesla).link, expected, note)
