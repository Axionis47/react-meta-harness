"""Read the structured response of an AppWorld MCP call."""

import json


def response(result):
    if result.get("rejected"):
        raise ValueError(result.get("message", "MCP call rejected"))
    result = result["mcp_result"]
    if result.get("isError"):
        raise ValueError("MCP returned an explicit tool error")
    value = result.get("structuredContent")
    if value is None:
        value = json.loads(next(c["text"] for c in result["content"] if c["type"] == "text"))
    return value["response"]
