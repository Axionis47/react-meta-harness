"""Example customer MCP server. One independent inventory per subprocess."""

import os

from mcp.server.fastmcp import FastMCP

from examples.warehouse import rows_for

server = FastMCP("inventory")


@server.tool()
def inventory() -> dict[str, object]:
    """Read a complete inventory page."""
    return {"rows": rows, "complete": True}


@server.tool()
def replenish(sku: str) -> dict[str, object]:
    """Increment an item's stock by one."""
    next(r for r in rows if r["sku"] == sku)["stock"] += 1
    return {"received": True}


if __name__ == "__main__":
    rows = rows_for(os.environ["OAK_CASE_ID"])
    server.run(transport="stdio")
