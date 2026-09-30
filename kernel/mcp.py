"""Bridge initialized MCP client sessions to one episode's scoped tool catalog."""

import asyncio
import re
from copy import deepcopy

from react_runtime.completion import fingerprint
from react_runtime.store import json_bytes

from .catalog import ToolCatalog


def _object(value):
    if isinstance(value, dict):
        return deepcopy(value)
    return value.model_dump(mode="json", by_alias=True)


async def list_tools(session, *, max_pages=1000, max_tools=20000):
    """Consume every opaque cursor or refuse the partial catalog."""
    cursor, seen, tools = None, set(), []
    for _ in range(max_pages):
        page = _object(await session.list_tools(cursor=cursor))
        if not isinstance(page.get("tools"), list):
            raise ValueError("Malformed MCP page")
        tools.extend(page["tools"])
        if len(tools) > max_tools:
            raise ValueError("MCP catalog size limit")
        cursor = page.get("nextCursor")
        if cursor is None:
            return tools
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise ValueError("Invalid or repeated MCP cursor")
        seen.add(cursor)
    raise ValueError("MCP catalog page limit")


async def invoke(session, name, arguments):
    return _object(await session.call_tool(name, arguments=arguments))


class MCPAdapter:
    """Host supplies authenticated sessions and an explicit access policy.

    Classification is pinned at connection. Server annotations cannot grant
    permissions. Writes are dispatched by Kernel.execute after a fresh check.
    """

    @classmethod
    async def connect(cls, sessions, *, access, max_calls=128, timeout=60):
        if type(max_calls) is not int or max_calls <= 0 or not 0 < timeout <= 300:
            raise ValueError("Invalid MCP budget")
        tools, routes, effects = [], {}, {}
        for server, session in sessions.items():
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", server):
                raise ValueError("Invalid MCP namespace")
            records = await asyncio.wait_for(list_tools(session), timeout)
            for record in records:
                local = record["name"]
                if not isinstance(local, str) or not local or ":" in local:
                    raise ValueError("Invalid local MCP tool name")
                name = f"{server}:{local}"
                effect = access(name)
                if effect is None:
                    continue
                if effect not in ("read", "write"):
                    raise ValueError("Expected read, write or None")
                if len(tools) >= 20000:
                    raise ValueError("Combined MCP catalog size limit")
                tools.append(
                    {
                        "name": name,
                        "description": record.get("description") or "",
                        "inputSchema": record["inputSchema"],
                        "effect": effect,
                    }
                )
                routes[name] = (session, local)
                effects[name] = effect
        return cls(ToolCatalog(tools), routes, effects, max_calls, timeout)

    def __init__(self, catalog, routes, effects, max_calls, timeout):
        self.catalog, self._routes, self._effects = catalog, routes, effects
        self._inspected = set()
        self._timeout, self._remaining = timeout, max_calls
        self.max_calls, self.timeout = max_calls, timeout
        self.receipts = []

    def discover(self, query="", offset=0, limit=5):
        page = self.catalog.discover(query, offset, limit)
        for tool in page["tools"]:
            tool["effect"] = self._effects[tool["name"]]
        return page

    def inspect(self, name):
        result = self.catalog.describe(name)
        self._inspected.add(name)
        return result

    def validate(self, name, arguments, effect):
        if name not in self._inspected:
            raise ValueError("Inspect this tool before calling it")
        if self._effects[name] != effect:
            raise PermissionError("Operation outside granted access")
        if self._remaining <= 0:
            raise ValueError("MCP call budget exhausted")
        self.catalog.validate_call(name, arguments)

    async def _dispatch(self, name, arguments, effect):
        self.validate(name, arguments, effect)
        session, local = self._routes[name]
        args = deepcopy(arguments)
        receipt = {
            "call_id": len(self.receipts) + 1,
            "name": name,
            "effect": effect,
            "catalog": self.catalog.revision,
            "input_hash": fingerprint(args),
            "status": "UNKNOWN",
        }
        self.receipts.append(receipt)
        self._remaining -= 1
        result = await asyncio.wait_for(invoke(session, local, args), self._timeout)
        if not isinstance(result, dict) or len(json_bytes(result)) > 2000000:
            raise ValueError("Invalid or oversized MCP output")
        receipt["output_hash"] = fingerprint(result)
        if result.get("isError", False) is not False:
            receipt["status"] = "TOOL_ERROR"
            raise RuntimeError("The MCP tool reported an error")
        receipt["status"] = "RETURNED"
        return result
