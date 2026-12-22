import io
import json
import time
import unittest

from agent_terminal import mcp, watch
from agent_terminal.commands import COMMANDS

from .fakes import one_market


class Mcp(unittest.TestCase):
    def talk(self, *messages):
        out = io.StringIO()
        mcp.run(one_market(), [json.dumps(m) for m in messages], out)
        return {reply["id"]: reply for reply in map(json.loads, out.getvalue().splitlines())}

    def test_older_agents(self):
        replies = self.talk({"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                            {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"},
                            {"id": 3, "method": "tools/call", "params": {"name": "price", "arguments": {"target": "NOPE"}}})
        self.assertEqual(replies[1]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual([tool["name"] for tool in replies[2]["result"]["tools"]], list(COMMANDS))
        self.assertTrue(replies[3]["result"]["isError"])
        self.assertEqual(len(replies), 3)

    def test_newer_agents(self):
        def meta(version):
            return {"_meta": {"io.modelcontextprotocol/protocolVersion": version}}
        replies = self.talk({"id": 1, "method": "server/discover", "params": meta("2026-07-28")},
                            {"id": 2, "method": "tools/list", "params": meta("1999-01-01")})
        self.assertIn("2026-07-28", replies[1]["result"]["supportedVersions"])
        self.assertEqual(replies[1]["result"]["resultType"], "complete")
        self.assertEqual(replies[2]["error"]["code"], -32022)

    def test_a_cancelled_wait_ends_quietly(self):
        t, out = one_market(), io.StringIO()
        watch.add(t, "BTC", above=200, below=None)
        started = time.monotonic()
        mcp.run(t, [json.dumps(m) for m in (
            {"id": 1, "method": "tools/call", "params": {"name": "watch", "arguments": {"action": "wait", "seconds": 600}}},
            {"method": "notifications/cancelled", "params": {"requestId": 1}}, {"id": 2, "method": "ping"})], out)
        self.assertEqual([json.loads(line)["id"] for line in out.getvalue().splitlines()], [2])
        self.assertLess(time.monotonic() - started, 5)
