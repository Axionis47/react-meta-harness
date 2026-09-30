"""Offline MCP demo. A local inventory server, a scoped observer and one guarded write."""

import argparse
import asyncio
import json

from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

from kernel import Eval, EvalSuite, Job, Kernel, MCPAdapter, qwen

ITEMS = ["lookup", "Item"]
EMPTY = ["filter", ITEMS, ["compare", "stock", "eq", 0]]


async def demo(actor=None):
    server = FastMCP("inventory")
    stock = {"a": 0, "b": 0 if actor else 7}

    @server.tool()
    def inventory() -> dict[str, object]:
        """Read the entire inventory and its revision."""
        return {"stock": stock.copy(), "revision": str(sum(stock.values()))}

    @server.tool()
    def replenish(sku: str) -> dict[str, object]:
        """Add one unit of the requested item."""
        stock[sku] += 1
        return {"received": True}

    async def observe(mcp):
        result = await mcp("read", name="shop:inventory", arguments={})
        page = result["structuredContent"]
        return {
            "scope": "warehouse",
            "revision": page["revision"],
            "complete": True,
            "entities": [
                {"id": sku, "type": "Item", "properties": {"stock": units}}
                for sku, units in page["stock"].items()
            ],
            "relations": [],
        }

    def authorize(graph, name, args):
        return name == "shop:replenish" and args["sku"] in graph.query(EMPTY)

    def project(graph, name, args):
        graph.entities[args["sku"]]["properties"]["stock"] += 1
        return graph

    def verify(before, after, name, args):
        expected = project(before, name, args)
        return after.entities == expected.entities and before.edges == after.edges

    async with create_connected_server_and_client_session(server) as session:
        access = {"shop:inventory": "read", "shop:replenish": "write"}
        adapter = await MCPAdapter.connect({"shop": session}, access=access.get)
        if actor:
            adapter.inspect("shop:inventory")
            suite = EvalSuite(
                [
                    Eval(
                        "first",
                        "shacl",
                        """@prefix sh: <http://www.w3.org/ns/shacl#> .
                    [] a sh:NodeShape ; sh:targetNode <urn:oak:entity:a> ;
                       sh:property [ sh:path <urn:oak:property:stock> ; sh:minCount 1 ; sh:hasValue 1 ] .""",
                    ),
                    Eval(
                        "second",
                        "query",
                        [
                            "exists",
                            [
                                "filter",
                                ["resolve", "Item", "@id", "b"],
                                ["compare", "stock", "eq", 1],
                            ],
                        ],
                    ),
                    Eval(
                        "ceiling",
                        "query",
                        ["compare", ["max", ["select", ITEMS, "stock"]], "lte", 1],
                        invariant=True,
                    ),
                ]
            )
            job = Job(
                "Restock both empty items once.",
                {"first": "Restock a", "second": "Restock b"},
                lambda g: [("shop:replenish", {"sku": key}) for key in g.query(EMPTY)],
                actor,
                "inventory/1",
                turns=4,
            )
            kernel = Kernel(
                "warehouse",
                observe,
                adapter=adapter,
                authorize=authorize,
                verifier=verify,
                project=project,
                evaluations=suite,
                job=job,
            )
            return await kernel.run(["react"])
        kernel = Kernel("warehouse", observe, adapter=adapter, authorize=authorize, verifier=verify)
        page = await kernel.mcp("discover", query="shop:")
        for tool in page["tools"]:
            await kernel.mcp("inspect", name=tool["name"])
        revision = await kernel.observe()
        choices = kernel.query(EMPTY)
        result = await kernel.execute("shop:replenish", {"sku": choices[0]}, revision=revision)
        return {
            "choices_before": choices,
            "result": result,
            "choices_after": kernel.query(EMPTY),
            "calls": [r["name"] for r in adapter.receipts],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--react",
        action="store_true",
        help="Run the configured local Qwen with both evaluation types",
    )
    print(json.dumps(asyncio.run(demo(qwen if parser.parse_args().react else None)), indent=2))
