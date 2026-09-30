"""Declarative MCP binding for complete tables and single-field mutations."""

from copy import deepcopy

from react_runtime.completion import equal, fingerprint

from .evals import Eval, EvalSuite
from .mcp import MCPAdapter
from .react import Job, qwen
from .runtime import Kernel


async def bind_table(sessions, spec, *, scope, task, actor=qwen, external=None):
    """Trusted host configuration only. Sessions already have the caller's credentials.

    Reads must explicitly attest complete coverage. Writes take the row's key
    and either increment or set one field. Other effect types use Kernel callbacks.
    """
    spec = deepcopy(spec)
    kind, key, read = spec["type"], spec["key"], spec["read"]
    fields = set(spec["fields"])
    if not fields or not set(spec["visible"]) <= fields or key in fields:
        raise ValueError("Invalid field projection")
    effects = spec["effects"]
    if read in effects or not effects:
        raise ValueError("Reading and writing must be disjoint")
    for effect in effects.values():
        if (
            effect["field"] not in fields
            or effect["op"] not in ("add", "set")
            or not isinstance(effect["argument"], str)
        ):
            raise ValueError("Unsupported mutation")
    access = {read: "read", **dict.fromkeys(effects, "write")}
    adapter = await MCPAdapter.connect(sessions, access=access.get, max_calls=spec.get("calls", 32))
    if set(adapter.catalog.tools) != set(access):
        raise ValueError("Missing declared MCP tool")
    adapter.inspect(read)
    for name, effect in effects.items():
        schema = adapter.inspect(name)["tool"]["inputSchema"]
        if effect["argument"] not in schema.get("properties", {}):
            raise ValueError("Missing bound argument")

    async def observe(mcp):
        response = await mcp("read", name=read, arguments={})
        page = response["structuredContent"]
        if (
            page.get("complete") is not True
            or page.get("nextCursor") is not None
            or not isinstance(page["rows"], list)
        ):
            raise ValueError("Incomplete observation")
        entities = [
            {
                "id": row[key],
                "type": kind,
                "properties": {field: row[field] for field in sorted(fields)},
            }
            for row in page["rows"]
        ]
        return {
            "scope": scope,
            "complete": True,
            "revision": fingerprint(page),
            "entities": entities,
            "relations": [],
        }

    def choices(graph):
        for name in effects:
            for identity in graph.query(["lookup", kind]):
                yield name, {effects[name]["argument"]: identity}

    def authorize(graph, name, args):
        if name not in effects:
            return False
        arg = effects[name]["argument"]
        return set(args) == {arg} and args[arg] in graph.entities

    def project(graph, name, args):
        effect = effects[name]
        props = graph.entities[args[effect["argument"]]]["properties"]
        field = effect["field"]
        if effect["op"] == "set":
            props[field] = effect["value"]
        else:
            if any(type(v) not in (int, float) for v in (props[field], effect["value"])):
                raise ValueError("Invalid numeric effect")
            props[field] += effect["value"]
        return graph

    def present(graph, name, args):
        props = graph.entities[args[effects[name]["argument"]]]["properties"]
        return {f: props[f] for f in spec["visible"]}

    def verify(before, after, name, args):
        expected = project(before, name, args)
        return equal(expected.entities, after.entities) and expected.edges == after.edges

    suite = EvalSuite(Eval(**row) for row in spec["checks"])
    job = Job(
        task,
        spec["focus"],
        choices,
        actor,
        fingerprint(spec),
        turns=spec.get("turns", 12),
        seconds=spec.get("seconds", 180),
        present=present,
        external=external,
    )
    return Kernel(
        scope,
        observe,
        adapter=adapter,
        authorize=authorize,
        verifier=verify,
        project=project,
        evaluations=suite,
        job=job,
    )
