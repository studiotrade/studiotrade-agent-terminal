"""Venues give the same thing different names. This maps the ones that aren't obvious."""

import re

COMMODITIES = {
    "XAU": "GOLD", "XAG": "SILVER", "XPT": "PLATINUM", "XPD": "PALLADIUM", "XCU": "COPPER",
    "CL": "WTI", "OIL": "WTI", "WTIOIL": "WTI", "BZ": "BRENT", "BRENTOIL": "BRENT", "GAS": "NATGAS",
}
INDICES = {"USA500": "SP500"}
CURRENCIES = {"EUR": "EURUSD", "GBP": "GBPUSD", "JPY": "USDJPY", "KRW": "USDKRW"}


def asset_name(kind: str, ticker: str) -> str:
    table = {"commodity": COMMODITIES, "index": INDICES, "fx": CURRENCIES}.get(kind, {})
    return f"{kind}:{table.get(ticker.upper(), ticker.upper())}"


def split_bundle(ticker: str) -> tuple[str, float]:
    """Cheap tokens trade in bundles: 1000PEPE and kPEPE are both a thousand PEPE."""
    if re.fullmatch(r"k[A-Z]+", ticker):
        return ticker[1:], 1000.0
    match = re.fullmatch(r"(10{2,})([A-Z]\w*)", ticker)
    return (match[2], float(match[1])) if match else (ticker, 1.0)
