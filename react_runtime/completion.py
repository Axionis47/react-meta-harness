"""Check the shape and identity of observed graphs."""

import hashlib

from .store import json_bytes


def fingerprint(value):
    return hashlib.sha256(json_bytes(value)).hexdigest()


def equal(left, right):
    """JSON equality that does not confuse a boolean with a numeric value."""
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    return left == right


def index_snapshot(snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != {
        "scope",
        "revision",
        "complete",
        "entities",
        "relations",
    }:
        raise ValueError("Snapshot requires scope, revision, complete, entities and relations")
    if (
        not isinstance(snapshot["scope"], str)
        or not isinstance(snapshot["revision"], str)
        or not snapshot["revision"]
    ):
        raise ValueError("Snapshot scope and revision must be source-bound strings")
    if (
        type(snapshot["complete"]) is not bool
        or not isinstance(snapshot["entities"], list)
        or not isinstance(snapshot["relations"], list)
    ):
        raise ValueError("Invalid snapshot collections or coverage marker")
    json_bytes(snapshot)
    entities = {}
    for entity in snapshot["entities"]:
        if not isinstance(entity, dict) or set(entity) != {"id", "type", "properties"}:
            raise ValueError("Entity requires id, type and properties")
        if not all(
            isinstance(entity[k], str) and entity[k] for k in ("id", "type")
        ) or not isinstance(entity["properties"], dict):
            raise ValueError("Invalid entity identity or properties")
        if entity["id"] in entities:
            raise ValueError("Duplicate entity identity")
        entities[entity["id"]] = entity
    relations = set()
    for relation in snapshot["relations"]:
        if not isinstance(relation, dict) or set(relation) != {"source", "type", "target"}:
            raise ValueError("Relation requires source, type and target")
        if not all(isinstance(relation[k], str) and relation[k] for k in relation):
            raise ValueError("Invalid relation identity")
        edge = (relation["source"], relation["type"], relation["target"])
        if edge in relations:
            raise ValueError("Duplicate relation")
        if edge[0] not in entities or edge[2] not in entities:
            raise ValueError("Relation endpoint is unobserved")
        relations.add(edge)
    return entities, relations
