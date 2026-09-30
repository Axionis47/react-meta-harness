"""Independent, resettable in-memory MCP worlds for measuring the operator service."""

import json
import random
from contextlib import asynccontextmanager
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

from kernel import Eval, EvalSuite, qwen
from kernel.bindings import bind_table

SPEC = json.loads((Path(__file__).resolve().parents[1] / "warehouse.json").read_text())
SUITE = EvalSuite(Eval(**item) for item in SPEC["checks"])
CASES = {"train": ["101", "102"], "development": ["203", "204"], "test": ["305", "306"]}


def rows_for(case):
    rng = random.Random(int(case))
    rows = [
        {"sku": sku, "zone": zone, "stock": stock, "requested": requested}
        for sku, (zone, stock, requested) in zip(
            rng.sample(list("abcdefghijklmnpqrstuvxyz"), 8),
            [
                (zone, stock, requested)
                for zone in ("cold", "ambient")
                for stock, requested in ((0, True), (0, False), (0, False), (1, False))
            ],
        )
    ]
    return sorted(rows, key=lambda row: row["sku"])


@asynccontextmanager
async def warehouse(case, actor=qwen):
    rows = rows_for(case)
    server = FastMCP("shop")

    @server.tool()
    def inventory() -> dict[str, object]:
        """Return the full warehouse table."""
        return {"rows": rows, "complete": True}

    @server.tool()
    def replenish(sku: str) -> dict[str, object]:
        """Add one unit to this SKU."""
        next(row for row in rows if row["sku"] == sku)["stock"] += 1
        return {"received": True}

    async def verify(state):
        # Independent terminal check also detects a change to an unrequested item.
        expected = rows_for(case)
        for row in expected:
            if row["requested"]:
                row["stock"] = 1
        return {"state": "PASS" if rows == expected else "FAIL", "version": "orders/1"}

    async with create_connected_server_and_client_session(server) as client:
        yield await bind_table(
            {"shop": client},
            SPEC,
            scope="warehouse:" + case,
            task="Add one unit only to each requested empty item. Never exceed stock 1.",
            actor=actor,
            external=verify,
        )
