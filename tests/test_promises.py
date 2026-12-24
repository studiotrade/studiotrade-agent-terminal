"""What the README promises, checked against the code we ship.

If one of these fails, change the code. Loosening a check needs the maintainer's yes.
"""

import ast
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
SHIPPED = [ROOT / "agent-terminal", *sorted((ROOT / "agent_terminal").rglob("*.py"))]

READ_ONLY = (
    "https://api.bybit.com/v5/market/",
    "https://api.bybit.com/v5/spot-margin-trade/data",
    "https://api.hyperliquid.xyz/info",
    "https://api.exchange.coinbase.com/products",
    "https://data.alpaca.markets/v2/stocks/",
    "https://www.deribit.com/api/v2/public/get_",
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/",
    "https://markets.newyorkfed.org/api/",
    "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/",
    "https://gamma-api.polymarket.com/events/",
    "https://api.elections.kalshi.com/trade-api/v2/events?",
)
WITH_A_KEY = (
    "https://api.bybit.com/v5/user/query-api",
    "https://api.bybit.com/v5/account/wallet-balance",
    "https://api.bybit.com/v5/asset/transfer/query-account-coins-balance",
    "https://api.bybit.com/v5/position/list",
    "https://api.bybit.com/v5/order/realtime",
)
THIS_COMPUTER = "http://127.0.0.1:"

FETCH = "Fetch through net.fetch_json, which keeps every request safe."
PROGRAMS = "The terminal doesn't start other programs."
PLAIN = "Write the code out so people can read it."
FORBIDDEN = {
    **dict.fromkeys(("asyncio", "ftplib", "http.client", "imaplib", "poplib", "smtplib", "socket", "socketserver", "ssl",
                     "urllib.request", "webbrowser", "xmlrpc"), FETCH),
    **dict.fromkeys(("ctypes", "multiprocessing", "os.popen", "os.system", "pty", "subprocess"), PROGRAMS),
    **dict.fromkeys(("__import__", "compile", "eval", "exec", "importlib", "runpy"), PLAIN),
}
ALLOWED = {
    "agent_terminal/net.py": {"urllib.request", "https://"},
    "agent_terminal/sources/__init__.py": {"importlib"},
    "agent_terminal/sources/bybit_account.py": {*WITH_A_KEY},
}


def imports(tree: ast.AST) -> set[str]:
    """Every outside module, as `urllib` and as `urllib.request`."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and not node.level:
            found |= {node.module, *(f"{node.module}.{alias.name}" for alias in node.names)}
    return found | {name.split(".")[0] for name in found}


def addresses(tree: ast.AST) -> set[str]:
    return {address for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
            for address in re.findall(r"\w+://[^\s'\"`]*", node.value)}


def calls(tree: ast.AST) -> set[str]:
    """Plain calls such as `eval` or `os.system`."""
    return {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}


def broken_promises(name: str, code: str) -> list[str]:
    tree, allowed = ast.parse(code), ALLOWED.get(name, set())
    used = imports(tree)
    outside = {module.split(".")[0] for module in used} - set(sys.stdlib_module_names) - {"agent_terminal"}
    return [
        *(f"{name} imports {module}. Only use what comes with Python." for module in sorted(outside)),
        *(f"{name} uses {thing}. {FORBIDDEN[thing]}" for thing in sorted((used | calls(tree)) & set(FORBIDDEN) - allowed)),
        *(f"{name} mentions {address}. Shipped code may only use the addresses in READ_ONLY, which give out data and "
          "can't take an order, or in ALLOWED." for address in sorted(addresses(tree) - allowed)
          if ".." in address or not address.startswith((*READ_ONLY, THIS_COMPUTER))),
    ]


class Promises(unittest.TestCase):
    def test_the_code_we_ship_keeps_them(self):
        problems = [problem for path in SHIPPED
                    for problem in broken_promises(str(path.relative_to(ROOT)), path.read_text())]
        self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_every_read_only_address_is_still_used(self):
        used = {address for path in SHIPPED for address in addresses(ast.parse(path.read_text()))}
        self.assertEqual([kept for kept in READ_ONLY if not any(address.startswith(kept) for address in used)], [])
        self.assertEqual(set(WITH_A_KEY) - used, set())

    def test_the_checks_catch_what_they_should(self):
        for code in ("import requests", "from numpy import array", "import urllib.request", "from urllib import request",
                     "from http import client", "import subprocess", "eval('1')",
                     "import os; os.system('ls')", "from importlib import import_module", "url = 'https://' + host",
                     "API = 'https://api.bybit.com/v5/order/create'",
                     "API = 'https://api.bybit.com/v5/spot-margin-trade/switch-mode'",
                     *(f"API = 'https://api.bybit.com/v5/{path}'" for path in (
                         "order/cancel", "order/cancel-all", "order/amend", "order/create-batch", "order/realtime/../create",
                         "position/set-leverage", "position/trading-stop", "position/list/../trading-stop",
                         "position/list?a=b", "position/", "order/", "account/", "account/set-margin-mode",
                         "account/transaction-log", "asset/", "asset/transfer/inter-transfer",
                         "asset/transfer/universal-transfer", "asset/withdraw/create", "user/",
                         "user/update-api", "user/create-sub-api", "user/query-api-key")),
                     *(f"API = '{address}'" for address in WITH_A_KEY),
                     "API = 'https://api.bybit.com/v5/market/../order/create'",
                     "API = 'https://api.hyperliquid.xyz/exchange'",
                     "API = 'https://www.deribit.com/api/v2/public/auth'", "API = 'https://www.deribit.com/api/v2/private/buy'",
                     "API = f'https://paper-api.alpaca.markets/v2/orders/{number}'", "API = 'wss://example.com'",
                     "API = 'https://api.elections.kalshi.com/trade-api/v2/portfolio/orders'",
                     "API = 'https://clob.polymarket.com/order'"):
            self.assertTrue(broken_promises("agent_terminal/new.py", code), code)
        for wrong in ("order/create", "position/list?a=b", "position/list/../trading-stop"):
            code = f"API = 'https://api.bybit.com/v5/{wrong}'"
            self.assertTrue(broken_promises("agent_terminal/sources/bybit_account.py", code), code)
