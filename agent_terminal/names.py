"""Venues give the same thing different names. This maps the ones that aren't obvious."""

import re
from datetime import datetime

COMMODITIES = {
    "XAU": "GOLD", "XAG": "SILVER", "XPT": "PLATINUM", "XPD": "PALLADIUM", "XCU": "COPPER",
    "CL": "WTI", "OIL": "WTI", "WTIOIL": "WTI", "BZ": "BRENT", "BRENTOIL": "BRENT", "GAS": "NATGAS", "NG": "NATGAS",
}
INDICES = {"USA500": "SP500", "SPX": "SP500", "S&P 500": "SP500", "S&P500": "SP500", "NIKKEI": "JP225", "DVOL": "BTCDVOL"}
CURRENCIES = {"EUR": "EURUSD", "GBP": "GBPUSD", "JPY": "USDJPY", "KRW": "USDKRW", "EURO": "EURUSD",
              "POUND": "GBPUSD", "YEN": "USDJPY"}
YIELDS = {form.format(years): f"US{years}Y" for years in (1, 2, 3, 5, 7, 10, 20, 30)
          for form in ("{}Y", "{}-YEAR", "{} YEAR")}
YIELDS |= {form.format(months): f"US{months}M" for months in (1, 2, 3, 4, 6) for form in ("{}-MONTH", "{} MONTH")}
RATES = {"FOMC": "FED"}
ONLY_ODDS = {"FED": "rate:FED", "FOMC": "rate:FED", "BOJ": "rate:BOJ", "ECB": "rate:ECB", "BOE": "rate:BOE",
             "DXY": "index:DXY"}
MARKET_WORDS = {"BONDS", "COCOA", "COFFEE", "CORN", "COTTON", "DJI", "DOW", "DXY", "MOVE", "NDX", "RUT", "SOYBEANS", "SUGAR",
                "VIX", "WHEAT"}
COINS_FIRST = {"AAVE", "ADA", "ALGO", "APT", "ARB", "ATOM", "AVAX", "BCH", "BNB", "BTC", "DOGE", "DOT", "ENA", "ETC", "ETH",
               "FIL", "HBAR", "HYPE", "ICP", "LINK", "LTC", "NEAR", "ONDO", "OP", "PEPE", "SHIB", "SOL", "SUI", "TAO", "TON",
               "TRX", "UNI", "USDC", "USDT", "XLM", "XMR", "XRP", "ZEC"}
KNOWN_SHARES = {"A": "Agilent", "ABT": "Abbott", "AMP": "Ameriprise", "AR": "Antero Resources", "AXS": "Axis Capital",
                "B": "Barrick Mining", "BILL": "BILL", "BZ": "Kanzhun", "C": "Citigroup", "CAKE": "Cheesecake Factory",
                "CAT": "Caterpillar", "CC": "Chemours", "CFG": "Citizens Financial", "CL": "Colgate-Palmolive",
                "COMP": "Compass", "CP": "Canadian Pacific", "CVX": "Chevron", "DASH": "DoorDash",
                "EDU": "New Oriental Education", "F": "Ford", "FLR": "Fluor", "FOX": "Fox", "G": "Genpact", "H": "Hyatt",
                "M": "Macy's", "MET": "MetLife", "META": "Meta Platforms", "NG": "NovaGold", "NMR": "Nomura",
                "O": "Realty Income", "OPEN": "Opendoor", "RARE": "Ultragenyx", "S": "SentinelOne",
                "SKY": "Champion Homes", "SNX": "TD Synnex", "STX": "Seagate Technology", "SUN": "Sunoco", "T": "AT&T",
                "TEL": "TE Connectivity", "TREE": "LendingTree", "W": "Wayfair", "WAL": "Western Alliance",
                "WELL": "Welltower", "ZETA": "Zeta Global"}


def asset_name(kind: str, ticker: str) -> str:
    table = {"commodity": COMMODITIES, "index": INDICES, "fx": CURRENCIES, "yield": YIELDS, "rate": RATES}.get(kind, {})
    return f"{kind}:{table.get(ticker.upper(), ticker.upper())}"


def is_called(name: str, text: str) -> bool:
    """Seagate Technology is called Seagate. ProShares Ultra VIX Short-Term Futures ETF isn't called VIX."""
    asked = to_search(text)
    return bool(asked) and to_search(name)[:len(asked)] == asked


def to_search(text: str) -> list[str]:
    """Just the words, so brackets and colons don't get in the way of finding something."""
    return re.sub(r"[^\w&.'/+-]", " ", text.upper()).split()


def split_bundle(ticker: str) -> tuple[str, float]:
    """Cheap tokens trade in bundles: 1000PEPE, kPEPE and SHIB1000 are all a thousand.

    A number at the end is often part of the name, as in KODEX200, so there it has to be a thousand or more.
    """
    if re.fullmatch(r"k[A-Z]+", ticker):
        return ticker[1:], 1000.0
    if match := re.fullmatch(r"(10{2,})([A-Z]\w*)", ticker):
        return match[2], float(match[1])
    if match := re.fullmatch(r"([A-Z]+)(10{3,})", ticker):
        return match[1], float(match[2])
    return ticker, 1.0


def with_a_dot(ticker: str) -> str:
    """Some sites write Berkshire's B shares as BRK-B. Exchanges here use BRK.B."""
    return ticker.replace("-", ".") if re.fullmatch(r"[A-Za-z]{1,5}-[A-Za-z]", ticker.strip()) else ticker


def one_option(target: str) -> tuple[str, str, str] | None:
    """The coin or share, expiry and strike in a name such as deribit:BTC-29JAN27-43000-P."""
    found = re.fullmatch(r"\w+:(\w+?)(?:_\w+)?-(\d{1,2}[A-Z]{3}\d{2})-([\d.D]+)-[CP](?:-\w+)?", target.strip().upper())
    if not found:
        return None
    return found[1], datetime.strptime(found[2], "%d%b%y").date().isoformat(), found[3].replace("D", ".")
