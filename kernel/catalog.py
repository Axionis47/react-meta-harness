"""A bounded actor-facing view of a discovered MCP catalog."""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from copy import deepcopy

from jsonschema import Draft202012Validator

from react_runtime.policy import rank_tools


def _local_references(schema):
    """Untrusted tool schemas must never cause network or file lookups."""
    if isinstance(schema, list):
        for item in schema:
            _local_references(item)
    elif isinstance(schema, dict):
        for key, value in schema.items():
            if key in ("$ref", "$dynamicRef") and (
                not isinstance(value, str) or not value.startswith("#")
            ):
                raise ValueError("External JSON schema references are unsupported")
            _local_references(value)


class ToolCatalog:
    def __init__(self, tools):
        self.tools = {}
        checked = set()
        for original in tools:
            tool = deepcopy(original)
            name = tool["name"]
            if not isinstance(name, str) or not name or len(name) > 256:
                raise ValueError("Invalid tool name")
            if tool.get("description") is None:
                tool["description"] = ""
            if name in self.tools:
                raise ValueError(f"Duplicate MCP tool: {name}")
            schema = tool.get("inputSchema", tool.get("input_schema"))
            if not isinstance(schema, dict) or schema.get("type", "object") != "object":
                raise ValueError(f"Missing MCP input schema: {name}")
            key = json.dumps(schema, sort_keys=True, allow_nan=False)
            if key not in checked:
                _local_references(schema)
                Draft202012Validator.check_schema(schema)
                checked.add(key)
            tool["inputSchema"] = schema
            self.tools[name] = tool
        if not self.tools:
            raise ValueError("No tools discovered for the selected task surface")
        self.revision = hashlib.sha256(json.dumps(self.tools, sort_keys=True).encode()).hexdigest()
        self.cache = OrderedDict()

    def discover(
        self, query: str = "", offset: int = 0, limit: int = 5, strategy: str = "legacy"
    ) -> dict:
        if (
            type(offset) is not int
            or type(limit) is not int
            or offset < 0
            or not 1 <= limit <= 10
            or not isinstance(query, str)
            or len(query) > 512
        ):
            raise ValueError("Discovery requires offset >= 0 and 1 <= limit <= 10")
        key = (self.revision, query, json.dumps(strategy, sort_keys=True))
        if key not in self.cache:
            if strategy == "legacy":
                words = query.casefold().split()
                matches = [
                    t
                    for _, t in sorted(self.tools.items())
                    if all(
                        w in (t["name"] + " " + t.get("description", "")).casefold() for w in words
                    )
                ]
            else:
                matches = rank_tools(self.tools.values(), query, strategy)
            self.cache[key] = matches
            if len(self.cache) > 32:
                self.cache.popitem(last=False)
        self.cache.move_to_end(key)
        matches = self.cache[key]
        page = matches[offset : offset + limit]
        return {
            "catalog_revision": self.revision,
            "total_matches": len(matches),
            "tools": [
                {"name": t["name"], "description": t.get("description", "")[:220]} for t in page
            ],
            "next_offset": offset + len(page) if offset + len(page) < len(matches) else None,
        }

    def describe(self, name: str) -> dict:
        if name not in self.tools:
            raise KeyError("Tool is outside the discovered task surface")
        return {"catalog_revision": self.revision, "tool": deepcopy(self.tools[name])}

    def validate_call(self, name: str, arguments: dict) -> dict:
        tool = self.describe(name)["tool"]
        # Native schemas are authoritative. Reject undeclared API parameters
        # rather than allowing SDK-internal override kwargs through the bridge.
        if not isinstance(arguments, dict):
            raise ValueError("Expected an argument object")
        schema = deepcopy(tool["inputSchema"])
        schema["additionalProperties"] = False
        Draft202012Validator(schema).validate(arguments)
        return tool
