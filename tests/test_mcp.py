import io
import json
import threading
import time
import unittest
from unittest import mock

from agent_terminal import __version__, mcp, watch
from agent_terminal.commands import COMMANDS

from .fakes import one_market

VERSION = "io.modelcontextprotocol/protocolVersion"
SERVER = {"name": "studiotrade-agent-terminal", "version": __version__}
ALL_VERSIONS = ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]


def still_working():
    return [thread for thread in threading.enumerate() if "(handle)" in thread.name]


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

    def test_every_older_version_is_agreed_to_and_an_unknown_one_gets_the_newest_of_them(self):
        for asked, agreed in (*((version, version) for version in ALL_VERSIONS[1:]), ("1999-01-01", "2025-11-25")):
            reply = self.talk({"id": 1, "method": "initialize", "params": {"protocolVersion": asked}})[1]
            self.assertEqual(reply, {"jsonrpc": "2.0", "id": 1, "result": {
                "protocolVersion": agreed, "capabilities": {"tools": {}}, "instructions": mcp.INSTRUCTIONS,
                "serverInfo": SERVER}})

    def test_only_the_list_of_tools_may_be_kept_and_never_a_price(self):
        about = {"_meta": {VERSION: "2026-07-28"}}
        replies = self.talk({"id": 1, "method": "server/discover", "params": about},
                            {"id": 2, "method": "tools/list", "params": about},
                            {"id": 3, "method": "tools/call",
                             "params": {**about, "name": "price", "arguments": {"target": "BTC"}}},
                            {"id": 4, "method": "tools/list"})
        kept = {"resultType": "complete", "_meta": {"io.modelcontextprotocol/serverInfo": SERVER},
                "ttlMs": 3600000, "cacheScope": "public"}
        self.assertEqual(replies[1]["result"], {**kept, "supportedVersions": ALL_VERSIONS, "capabilities": {"tools": {}},
                                                "instructions": mcp.INSTRUCTIONS})
        self.assertEqual(replies[2]["result"], {**kept, "tools": mcp.tools()})
        self.assertEqual(set(replies[3]["result"]), {"resultType", "_meta", "content", "isError"})
        self.assertEqual(replies[4]["result"], {"tools": mcp.tools()})

    def test_tools_say_what_they_take(self):
        tools = {tool["name"]: tool for tool in mcp.tools()}
        self.assertIn("What to divide: an asset (TSLA", tools["ratio"]["inputSchema"]["properties"]["top"]["description"])
        for tool in tools.values():
            for described in (tool, *tool["inputSchema"]["properties"].values()):
                self.assertTrue(described.pop("description"), tool)
        self.assertEqual(tools["history"], {
            "name": "history", "annotations": {"readOnlyHint": True, "destructiveHint": False},
            "inputSchema": {"type": "object", "additionalProperties": False, "required": ["target"], "properties": {
                "target": {"type": "string"},
                "interval": {"type": "string", "enum": ["1m", "5m", "15m", "1h", "4h", "1d"], "default": "1d"},
                "limit": {"type": "integer", "default": 30}, "funding": {"type": "boolean", "default": False}}}})
        self.assertEqual(tools["watch"], {
            "name": "watch", "annotations": {"readOnlyHint": False, "destructiveHint": False},
            "inputSchema": {"type": "object", "additionalProperties": False, "required": ["action"], "properties": {
                "action": {"type": "string", "enum": ["add", "list", "wait", "remove"]}, "target": {"type": "string"},
                "above": {"type": "number"}, "below": {"type": "number"}, "id": {"type": "integer"},
                "seconds": {"type": "number", "default": 50.0}}}})

    def test_an_answer_says_whether_it_worked(self):
        t = one_market()

        def call(given):
            return mcp.answer(t, {"id": 1, "method": "tools/call", "params": {"name": "price", **given}})["result"]

        worked = call({"arguments": {"target": "BTC"}})
        self.assertEqual((worked["isError"], [part["type"] for part in worked["content"]]), (False, ["text"]))
        self.assertEqual(json.loads(worked["content"][0]["text"])["markets"][0]["price"], 100.0)
        self.assertEqual(call({}), {"isError": True, "content": [
            {"type": "text", "text": '{"error": "bad_request", "message": "target is missing"}'}]})
        with mock.patch.object(t, "price", side_effect=KeyError("FAKEKEY")):
            broke = call({"arguments": {"target": "BTC"}})
        said = json.loads(broke["content"][0]["text"])
        self.assertEqual((broke["isError"], said["error"]), (True, "bug"))
        self.assertRegex(said["message"], r"^Something broke: KeyError in commands\.py on line \d+$")

    def test_what_it_cant_do_is_refused_with_the_right_code(self):
        def call(**params):
            return {"id": 7, "method": "tools/call", "params": params}

        for message, number, code, says in (
                ([1], None, -32600, "valid request"), ({"id": 7, "method": 5}, None, -32600, "valid request"),
                ({"id": 7, "method": "ping", "params": "x"}, 7, -32602, "params should be an object"),
                ({"id": 7, "method": "prompts/list"}, 7, -32601, "prompts/list"),
                (call(name="buy"), 7, -32602, "no tool called 'buy'"),
                (call(name="price", arguments=["BTC"]), 7, -32602, "arguments should be an object")):
            reply = mcp.answer(one_market(), message)
            self.assertEqual(reply, {"jsonrpc": "2.0", "id": number, "error": {"code": code, "message": mock.ANY}})
            self.assertIn(says, reply["error"]["message"])
        self.assertIsNone(mcp.answer(one_market(), {"method": "notifications/initialized"}), "nothing was asked")
        reply = self.talk({"id": 7, "method": "ping", "params": {"_meta": {VERSION: "1999-01-01"}}})[7]
        self.assertEqual(reply["error"], {"code": -32022, "message": "Unsupported protocol version",
                                          "data": {"supported": ALL_VERSIONS, "requested": "1999-01-01"}})

    def test_it_reads_what_the_agent_sends_and_carries_on_after_nonsense(self):
        class Sent(io.StringIO):
            def flush(self):
                sent.append(self.getvalue())

        sent, lines = [], ["\n", "{oops\n", "[1]\n", '{"method": "notifications/cancelled", "params": {"requestId": 9}}\n',
                           '{"id": 2, "method": "ping"}\n']
        with mock.patch("sys.stdin", io.StringIO("".join(lines))), mock.patch("sys.stdout", Sent()):
            mcp.run(one_market())
        replies = [json.loads(line) for line in sent[-1].splitlines()]
        self.assertCountEqual(replies, [
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Not valid JSON"}},
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Not a valid request"}},
            {"jsonrpc": "2.0", "id": 2, "result": {}}])

    def test_a_long_wait_doesnt_keep_it_running_once_the_agent_has_gone(self):
        t, wait = one_market(), {"id": 1, "method": "tools/call",
                                 "params": {"name": "watch", "arguments": {"action": "wait", "seconds": 600}}}
        watch.add(t, "BTC", above=200, below=None)
        with mock.patch.object(mcp, "FINISH_WITHIN_SECONDS", 0.02), mock.patch.object(watch, "CHECK_EVERY_SECONDS", 0.005):
            mcp.run(t, [json.dumps(wait)], io.StringIO())
            waiting = still_working()
            self.assertEqual([thread.daemon for thread in waiting], [True])
            watch.remove(t, 1)
            waiting[0].join(5)

    def test_a_badly_formed_message_still_gets_a_reply_and_doesnt_stop_the_next(self):
        replies = self.talk({"id": 1, "method": "ping", "params": {"_meta": "2026-07-28"}},
                            {"method": "notifications/cancelled", "params": [1]}, {"id": 2, "method": "ping"})
        self.assertEqual((replies[1]["error"]["code"], replies[2]["result"]), (-32602, {}))

    def test_a_cancelled_wait_ends_quietly(self):
        t, out = one_market(), io.StringIO()
        watch.add(t, "BTC", above=200, below=None)
        started = time.monotonic()
        mcp.run(t, [json.dumps(m) for m in (
            {"id": 1, "method": "tools/call", "params": {"name": "watch", "arguments": {"action": "wait", "seconds": 600}}},
            {"method": "notifications/cancelled", "params": {"requestId": 1}}, {"id": 2, "method": "ping"})], out)
        self.assertEqual([json.loads(line)["id"] for line in out.getvalue().splitlines()], [2])
        self.assertLess(time.monotonic() - started, 5)
        for thread in still_working():
            thread.join(1)
        self.assertEqual(still_working(), [], "a cancelled wait has to stop, or it takes the next alert")

    def test_an_alert_nobody_received_is_kept_for_next_time(self):
        def cancelled_at_the_last_moment(terminal, message):
            reply = answer(terminal, message)
            watch.worker.stop.set()
            return reply

        class Gone(io.StringIO):
            def write(self, text):
                raise BrokenPipeError

        answer, wait = mcp.answer, json.dumps({"id": 1, "method": "tools/call",
                                               "params": {"name": "watch", "arguments": {"action": "wait", "seconds": 0}}})
        for how, change, out in (("cancelled", cancelled_at_the_last_moment, io.StringIO()), ("agent gone", answer, Gone())):
            t = one_market()
            watch.add(t, "BTC", above=110, below=None)
            t.sources["bybit"].prices = {"bybit:BTCUSDT": 111.0}
            with mock.patch.object(mcp, "answer", change):
                mcp.run(t, [wait], out)
            self.assertEqual([event["what"] for event in watch.wait(t, None, 0)["events"]], ["crossed"], how)
