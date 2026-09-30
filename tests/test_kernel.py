"""Local graph, MCP protocol and failure-mode checks. No native task scores."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from jsonschema import ValidationError

from kernel import PRIMITIVES, Graph, Kernel, MCPAdapter, QueryError, diff
from kernel.graph import ARITY
from kernel.mcp import list_tools
from repair_runtime.store import runtime_sources

TICKETS = ["lookup", "Ticket"]
OPEN = ["filter", TICKETS, ["compare", "status", "eq", "open"]]
WEST = ["resolve", "Customer", "region", "west"]
RELATED = ["traverse", WEST, "belongs_to", "in"]


def fixture():
    data = json.loads(Path(__file__).with_name("graph.json").read_text())
    for item in data["entities"]:
        if item["type"] == "Ticket":
            i = int(item["id"].split(":")[1])
            item["properties"].update(cost=i, owner="customer:east" if i == 3 else "customer:west")
    return data


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture()
        self.query = Graph(self.data).query

    def test_all_primitives_listed_and_pinned(self):
        operations = {op for group in PRIMITIVES.values() for op in group}
        self.assertEqual(len(operations), 28)
        self.assertEqual(
            operations - (set(ARITY) | {"and", "or"}),
            {
                "observe",
                "diff",
                "invalidate",
                "applicable",
                "execute",
                "verify",
                "mcp",
                "react",
                "evaluate",
            },
        )
        for path in (Path(__file__).parents[1] / "kernel").glob("*.py"):
            self.assertIn("kernel/" + path.name, runtime_sources())

    def test_relationships_and_sets(self):
        self.assertEqual(self.query(["intersection", OPEN, RELATED]), ["ticket:1", "ticket:2"])
        self.assertEqual(self.query(["union", OPEN, RELATED]), self.query(TICKETS))
        self.assertEqual(self.query(["difference", OPEN, RELATED]), ["ticket:3"])
        self.assertEqual(
            self.query(["traverse", OPEN, "belongs_to", "out"]), ["customer:east", "customer:west"]
        )
        self.assertEqual(
            self.query(["join", OPEN, WEST, "owner", "@id"]),
            [["ticket:1", "customer:west"], ["ticket:2", "customer:west"]],
        )
        self.assertEqual(self.query(["resolve", "Ticket", "@id", "ticket:3"]), ["ticket:3"])
        for status in ("open", "unknown"):
            with self.assertRaises(QueryError):
                self.query(["resolve", "Ticket", "status", status])

    def test_nested_boolean_and_aggregation(self):
        where = [
            "and",
            ["exists", "cost"],
            ["not", ["compare", "reviewed", "eq", True]],
            ["or", ["compare", "cost", "gte", 3], ["compare", "cost", "lt", 2]],
        ]
        selected = ["filter", OPEN, where]
        costs = ["select", selected, "cost"]
        self.assertEqual(self.query(costs), [1, 3])
        self.assertTrue(self.query(["compare", ["sum", costs], "eq", 4]))
        self.assertEqual(self.query(["count", selected]), 2)
        self.assertEqual(self.query(["min", costs]), 1)
        self.assertEqual(self.query(["max", costs]), 3)
        self.assertFalse(self.query(["exists", ["difference", OPEN, OPEN]]))
        self.assertEqual(
            self.query(["group_by", OPEN, "owner"]),
            [
                {"key": "customer:east", "ids": ["ticket:3"]},
                {"key": "customer:west", "ids": ["ticket:1", "ticket:2"]},
            ],
        )
        self.assertFalse(self.query(["compare", False, "eq", 0]))

    def test_missing_evidence_budget_and_effect_separation(self):
        with self.assertRaises(QueryError):
            Graph({**self.data, "complete": False})
        for bad in (
            ["filter", OPEN, ["not", ["compare", "unknown", "eq", 0]]],
            ["sum", ["select", OPEN, "reviewed"]],
            ["union", OPEN, ["count", WEST]],
            ["execute", "erase"],
            ["count", ["mcp", "read", {}]],
            ["count", ["invalidate"]],
            ["filter", ["lookup", "Void"], ["untrusted"]],
            ["traverse", OPEN, "link", "sideways"],
        ):
            with self.subTest(expr=bad), self.assertRaises(QueryError):
                self.query(bad)
        expr = ["exists", OPEN]
        for _ in range(20):
            expr = ["not", expr]
        with self.assertRaises(QueryError):
            self.query(expr)
        rows = [{"type": "Test", "id": str(i), "properties": {"value": 1}} for i in range(400)]
        graph = Graph({**self.data, "entities": rows, "relations": []})
        with self.assertRaisesRegex(QueryError, "work limit"):
            graph.query(["join", ["lookup", "Test"], ["lookup", "Test"], "value", "value"])

    def test_graph_diff_and_scope(self):
        before = Graph(self.data)
        self.data["entities"][-1]["properties"]["reviewed"] = True
        self.data["relations"].pop()
        delta = diff(before, Graph(self.data))
        self.assertEqual(delta["changed"], ["ticket:4"])
        self.assertEqual(delta["links_removed"], [("ticket:4", "belongs_to", "customer:west")])
        with self.assertRaises(ValueError):
            diff(before, Graph({**self.data, "scope": "other"}))

    def test_cli_does_not_need_an_archive(self):
        body = {"snapshot": self.data, "expression": ["count", ["intersection", OPEN, RELATED]]}
        cmd = [sys.executable, "scripts/kernel.py", "query"]
        run = subprocess.run(
            cmd,
            cwd=Path(__file__).parents[1],
            input=json.dumps(body),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(run.stdout)["result"], 2)


SCHEMA = {"type": "object", "required": ["number"], "properties": {"number": {"type": "integer"}}}


class Session:
    def __init__(self, name, size=2):
        self.name, self.size = name, size
        self.calls, self.cursors = [], []
        self.error = None

    async def list_tools(self, cursor=None):
        self.cursors.append(cursor)
        start = 0 if cursor is None else int(cursor.removeprefix("opaque-"))
        stop = min(start + 100, self.size)
        return {
            "tools": [
                {"name": f"tool_{i:04}", "description": "search records", "inputSchema": SCHEMA}
                for i in range(start, stop)
            ],
            "nextCursor": f"opaque-{stop}" if stop < self.size else None,
        }

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if self.error == "timeout":
            raise TimeoutError()
        return {"isError": self.error == "tool", "structuredContent": {"server": self.name}}


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_5000_scoped_tools_two_servers_no_per_tool_wrappers(self):
        one, two = Session("one", 5000), Session("two", 2)

        def access(name):
            return None if name == "two:tool_0001" else "read"

        adapter = await MCPAdapter.connect({"one": one, "two": two}, access=access, max_calls=2)
        episode = Kernel("local", None, adapter=adapter)
        self.assertEqual(len(one.cursors), 50)
        self.assertEqual(one.cursors[-1], "opaque-4900")
        page = await episode.run(["mcp", "discover", {"query": "one:", "limit": 10}])
        self.assertEqual(page["total_matches"], 5000)
        self.assertEqual(len(page["tools"]), 10)
        self.assertNotIn("inputSchema", json.dumps(page))
        self.assertEqual(page["next_offset"], 10)
        self.assertEqual(adapter.discover("one:", 4999)["tools"][0]["name"], "one:tool_4999")
        self.assertEqual(adapter.discover("two:")["total_matches"], 1)
        with self.assertRaises(KeyError):
            adapter.inspect("two:tool_0001")
        with self.assertRaises(ValueError):
            adapter.discover(limit=11)
        with self.assertRaises(ValueError):
            await episode.mcp("read", name="one:tool_0000", arguments={"number": 1})
        for server in ("one", "two"):
            name = server + ":tool_0000"
            inspected = await episode.run(["mcp", "inspect", {"name": name}])
            inspected["tool"]["inputSchema"]["required"].clear()
            for args in ({}, {"number": True}, {"number": 2, "extra": 1}):
                with self.assertRaises(ValidationError):
                    await episode.mcp("read", name=name, arguments=args)
            result = await episode.mcp("read", name=name, arguments={"number": 1})
            self.assertEqual(result["structuredContent"]["server"], server)
        with self.assertRaises(ValueError):
            await episode.mcp("read", name=name, arguments={"number": 2})
        self.assertEqual(one.calls, [("tool_0000", {"number": 1})])
        self.assertEqual(len(adapter.receipts), 2)
        self.assertNotIn("arguments", json.dumps(adapter.receipts))

    async def test_refuse_incomplete_pages_duplicate_tools_and_remote_references(self):
        session = Session("loop")

        async def repeat(cursor=None):
            return {"tools": [], "nextCursor": "repeat"}

        session.list_tools = repeat
        with self.assertRaises(ValueError):
            await list_tools(session)
        with self.assertRaises(ValueError):
            await list_tools(Session("big", 200), max_pages=1)
        with self.assertRaises(ValueError):
            await list_tools(Session("big", 200), max_tools=20)
        for records in (
            [{"name": "tool", "inputSchema": SCHEMA}] * 2,
            [{"name": "tool", "inputSchema": {"type": "object", "$ref": "file:///unsupported"}}],
        ):

            async def malformed(cursor=None):
                return {"tools": records}

            session.list_tools = malformed
            with self.assertRaises(ValueError):
                await MCPAdapter.connect({"local": session}, access=lambda n: "read")

    async def asyncSetUp(self):
        self.session = Session("db")
        self.adapter = await MCPAdapter.connect({"db": self.session}, access=lambda name: "write")
        self.name = "db:tool_0000"
        self.adapter.inspect(self.name)
        self.data = fixture()

        async def observe(mcp):
            return self.data

        self.episode = Kernel(
            self.data["scope"],
            observe,
            adapter=self.adapter,
            authorize=lambda graph, name, args: (
                "ticket:" + str(args["number"]) in graph.query(OPEN)
            ),
            verifier=lambda before, after, name, args: before.query(OPEN) != after.query(OPEN),
        )

    async def test_admission_rechecks_state_and_verification_requires_a_real_effect(self):
        k = self.episode
        self.assertFalse(k.applicable(self.name, {"number": 1}))
        revision = await k.run(["observe"])
        self.assertFalse(await k.run(["applicable", self.name, {"number": 4}]))
        with self.assertRaises(PermissionError):
            await k.mcp("read", name=self.name, arguments={"number": 1})
        with self.assertRaises(ValueError):
            await k.mcp("execute", name=self.name, arguments={"number": 1})
        self.data["entities"][-1]["properties"]["cost"] += 1
        with self.assertRaises(PermissionError):
            await k.execute(self.name, {"number": 1}, revision=revision)
        self.assertFalse(self.session.calls)
        self.assertEqual((await k.run(["diff"]))["changed"], ["ticket:4"])
        revision = await k.observe()
        result = await k.run(["execute", self.name, {"number": 1}, revision])
        self.assertFalse(result["verified"])
        self.assertFalse(await k.run(["verify"]))
        await k.run(["invalidate"])
        self.assertIsNone(k.verify())
        with self.assertRaises(ValueError):
            k.query(OPEN)

    async def test_uncertain_dispatch_cannot_be_retried(self):
        k = self.episode
        self.session.error = "timeout"
        with self.assertRaises(TimeoutError):
            await k.execute(self.name, {"number": 1}, revision=await k.observe())
        k.invalidate()
        with self.assertRaises(RuntimeError):
            await k.execute(self.name, {"number": 1}, revision=await k.observe())
        self.assertEqual(len(self.session.calls), 1)
        self.assertEqual(self.adapter.receipts[-1]["status"], "UNKNOWN")

    async def test_tool_error_or_invalid_readback_blocks_further_writes(self):
        k = self.episode
        self.session.error = "tool"
        with self.assertRaises(RuntimeError):
            await k.execute(self.name, {"number": 1}, revision=await k.observe())
        self.assertFalse(k.applicable(self.name, {"number": 1}))
        self.assertIsNone(k.verify())
        self.assertEqual(self.adapter.receipts[-1]["status"], "TOOL_ERROR")


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_inventory_transaction_through_mcp_sdk(self):
        from examples.mcp_kernel import demo

        result = await demo()
        self.assertTrue(result["result"]["verified"])
        self.assertEqual(result["choices_before"], ["a"])
        self.assertEqual(result["choices_after"], [])
        self.assertEqual(
            result["calls"],
            ["shop:inventory", "shop:inventory", "shop:replenish", "shop:inventory"],
        )

    async def test_real_session_can_call_the_last_tool_in_5000(self):
        from mcp import types
        from mcp.server import Server
        from mcp.shared.memory import create_connected_server_and_client_session

        server = Server("fixture")
        cursors = []

        @server.list_tools()
        async def page(request: types.ListToolsRequest) -> types.ListToolsResult:
            cursor = request.params.cursor if request.params else None
            cursors.append(cursor)
            start = 0 if cursor is None else int(cursor.split("/")[1])
            stop = start + 100
            return types.ListToolsResult(
                tools=[
                    types.Tool(name=f"fetch_{i:04}", inputSchema=SCHEMA) for i in range(start, stop)
                ],
                nextCursor=f"page/{stop}" if stop < 5000 else None,
            )

        @server.call_tool()
        async def fetch(name, arguments):
            return {"name": name, "number": arguments["number"]}

        async with create_connected_server_and_client_session(server) as session:
            adapter = await MCPAdapter.connect({"sample": session}, access=lambda n: "read")
            k = Kernel("fixture", None, adapter=adapter)
            result = await k.mcp("discover", query="4999")
            self.assertEqual(len(cursors), 50)
            self.assertEqual(result["total_matches"], 1)
            name = result["tools"][0]["name"]
            await k.mcp("inspect", name=name)
            output = await k.mcp("read", name=name, arguments={"number": 5})
            self.assertEqual(output["structuredContent"], {"name": "fetch_4999", "number": 5})
