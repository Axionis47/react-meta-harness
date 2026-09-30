"""Schema evidence and a queryable execution graph. Instance values stay local."""

from urllib.parse import unquote

from react_runtime.completion import fingerprint

from .graph import Graph


def _terms(check):
    """Extract vocabulary, never literal values or target IDs."""
    terms = set()

    def walk(expr):
        if not isinstance(expr, list) or not expr:
            return
        op, *args = expr
        if op in ("lookup", "resolve"):
            terms.add(("type", args[0]))
        if op in ("compare", "exists") and isinstance(args[0], str):
            terms.add(("property", args[0]))
        if op in ("select", "resolve", "group_by"):
            terms.add(("property", args[1]))
        if op == "join":
            terms.update(("property", f) for f in args[2:])
        if op == "traverse":
            terms.add(("relation", args[1]))
        if op not in ("lookup", "resolve"):
            for child in args[:1] if op == "compare" else args:
                walk(child)

    if check.kind == "query":
        walk(check.spec)
    if check.kind == "shacl":
        from rdflib import Graph as RDFGraph
        from rdflib import URIRef

        for node in RDFGraph().parse(data=check.spec, format="turtle").all_nodes():
            if isinstance(node, URIRef) and str(node).startswith("urn:oak:"):
                kind, _, value = str(node)[8:].partition(":")
                if kind in ("property", "type", "relation"):
                    terms.add((kind, unquote(value)))
    return terms - {("property", "@id")}


def definitions(graph, suite, adapter):
    """Record observed types and witnesses separately from eval requirements."""
    seen, types, links = set(), {}, set()
    for entity in graph.entities.values():
        kind = entity["type"]
        seen.add(("type", kind))
        fields = types.setdefault(kind, {})
        for field, value in entity["properties"].items():
            seen.add(("property", field))
            fields.setdefault(field, set()).add(type(value).__name__)
    for src, name, dst in graph.edges:
        seen.add(("relation", name))
        links.add((graph.entities[src]["type"], name, graph.entities[dst]["type"]))
    terms = {}
    for check in suite.checks:
        terms[check.name] = [
            {"kind": k, "name": n, "observed": (k, n) in seen} for k, n in sorted(_terms(check))
        ]
    tools = {}
    for name, tool in sorted(adapter.catalog.tools.items()):
        fields = tool["inputSchema"].get("properties", {})
        tools[name] = {"access": tool["effect"], "arguments": sorted(fields)}
    return {
        "types": {
            t: {p: sorted(kinds) for p, kinds in fields.items()} for t, fields in types.items()
        },
        "relations": [list(link) for link in sorted(links)],
        "terms": terms,
        "catalog": adapter.catalog.revision,
        "tools": tools,
    }


def trajectory(run):
    """One receipt, one scope. Queries cannot traverse across episodes."""
    entities, edges = [], []

    def node(key, kind, **props):
        entities.append({"id": key, "type": kind, "properties": props})

    def edge(src, verb, dst):
        edges.append({"source": src, "type": verb, "target": dst})

    node("run", "Episode", state=run["state"], plan=run["plan"], stop=run["stop"])
    for i, stage in enumerate(run["stages"]):
        op = f"operator:{i}"
        node(op, "Operator", index=i, stop=stage.get("stop", "INTERRUPTED"), goals=stage["goals"])
        edge("run", "invoked", op)
        for event in stage["events"]:
            step = f"step:{event['turn']}"
            node(
                step,
                "Step",
                **{k: v for k, v in event.items() if k not in ("choices", "before", "after")},
            )
            edge(op, "took", step)
            for j, choice in enumerate(event["choices"]):
                key = f"{step}:choice:{j}"
                node(key, "Choice", **choice)
                edge(step, "considered", key)
                if j == event.get("selected"):
                    edge(step, "selected", key)
            for name, before in event["before"].items():
                key = f"{step}:check:{name}"
                node(
                    key,
                    "Assessment",
                    name=name,
                    before=before,
                    after=event.get("after", {}).get(name, "UNKNOWN"),
                )
                edge(step, "assessed", key)
    for name, state in run.get("final", {}).items():
        node("goal:" + name, "Outcome", name=name, state=state)
        edge("run", "evaluated", "goal:" + name)
    return Graph(
        {
            "scope": "receipt:" + fingerprint(run),
            "revision": fingerprint([entities, edges]),
            "complete": True,
            "entities": entities,
            "relations": edges,
        }
    )
