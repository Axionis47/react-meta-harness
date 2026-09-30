"""Bounded, read-only JSON expressions over one complete observation."""

import operator
from collections import defaultdict
from copy import deepcopy
from math import isfinite

from react_runtime.completion import equal, index_snapshot
from react_runtime.store import json_bytes

OPERATORS = {
    "retrieval": ("lookup", "resolve", "select"),
    "filtering": ("filter", "compare", "exists"),
    "relationships": ("join", "traverse"),
    "sets": ("union", "intersection", "difference"),
    "aggregation": ("count", "sum", "min", "max", "group_by"),
    "logic": ("and", "or", "not"),
}
ORDER = {"gt": operator.gt, "gte": operator.ge, "lt": operator.lt, "lte": operator.le}
SETS = {"union": set.union, "intersection": set.intersection, "difference": set.difference}
ARITY = {
    "lookup": 1,
    "resolve": 3,
    "select": 2,
    "filter": 2,
    "compare": 3,
    "exists": 1,
    "join": 4,
    "traverse": 3,
    **dict.fromkeys(SETS, 2),
    "count": 1,
    "sum": 1,
    "min": 1,
    "max": 1,
    "group_by": 2,
    "not": 1,
}
MISSING = object()
MAX_ENTITIES, MAX_EDGES, MAX_WORK = 2000, 8000, 100000


class QueryError(ValueError):
    pass


def _key(value):
    # Avoid conflating JSON booleans with numbers in joins and grouping.
    if type(value) not in (str, int, float, bool):
        raise QueryError("A non-null scalar key is required")
    return ("number" if type(value) in (int, float) else type(value).__name__, value)


def compare(left, test, right):
    if left is MISSING or right is MISSING:
        return None
    if test in ("eq", "ne"):
        return equal(left, right) == (test == "eq")
    if test not in ORDER:
        raise QueryError("Unknown comparison")
    if type(left) not in (int, float) or type(right) not in (int, float):
        return None
    return ORDER[test](left, right)


def _validate(expr, depth=0):
    if depth > 16 or not isinstance(expr, list) or not expr or not isinstance(expr[0], str):
        raise QueryError("Expected a bounded [operator, ...arguments] expression")
    op, *args = expr
    if op in ("and", "or"):
        if not 1 <= len(args) <= 40:
            raise QueryError("Expected 1 to 40 conditions")
        for child in args:
            _validate(child, depth + 1)
        return
    if ARITY.get(op) != len(args):
        raise QueryError("Unsupported operation or argument count")
    if op in ("lookup", "resolve"):
        fields = args[:1] if op == "lookup" else args[:2]
    elif op in ("compare", "exists"):
        if op == "compare" and args[1] not in (*ORDER, "eq", "ne"):
            raise QueryError("Unknown comparison")
        if isinstance(args[0], list):
            _validate(args[0], depth + 1)
        fields = []
    else:
        n = 2 if op in (*SETS, "filter", "join") else 1
        for child in args[:n]:
            _validate(child, depth + 1)
        fields = args[n:]
        if op == "traverse" and args[2] not in ("in", "out"):
            raise QueryError("Expected in or out")
    if any(not isinstance(x, str) or not x for x in fields):
        raise QueryError("Invalid type or field name")


class Graph:
    def __init__(self, snapshot):
        if (
            snapshot.get("complete") is not True
            or len(snapshot["entities"]) > MAX_ENTITIES
            or len(snapshot["relations"]) > MAX_EDGES
        ):
            raise QueryError("Query requires bounded complete observations")
        self.entities, self.edges = index_snapshot(deepcopy(snapshot))
        self.scope, self.revision = snapshot["scope"], snapshot["revision"]

    def query(self, expression):
        """Set results are sorted canonical IDs. No state or adapter calls are legal here."""
        if len(json_bytes(expression)) > 65536:
            raise QueryError("Expression is too large")
        _validate(expression)
        self.remaining = MAX_WORK
        value = self._eval(expression)
        if value is None:
            raise QueryError("Missing query evidence")
        return sorted(value) if isinstance(value, set) else deepcopy(value)

    def _spend(self, amount):
        self.remaining -= amount
        if self.remaining < 0:
            raise QueryError("Query work limit")

    def _field(self, key, field):
        if not isinstance(field, str):
            raise QueryError("Expected a field name")
        if field == "@id":
            return key
        return self.entities[key]["properties"].get(field, MISSING)

    def _ids(self, expr):
        result = self._eval(expr)
        if not isinstance(result, set):
            raise QueryError("Expected an entity set")
        return result

    def _eval(self, expr, row=None):
        op, *args = expr
        self._spend(1)
        if op in ("lookup", "resolve"):
            self._spend(len(self.entities))
            ids = {k for k, e in self.entities.items() if e["type"] == args[0]}
            if op == "lookup":
                return ids
            matches = {k for k in ids if compare(self._field(k, args[1]), "eq", args[2])}
            if len(matches) != 1 or any(self._field(k, args[1]) is MISSING for k in ids):
                raise QueryError("Identity is unresolved or ambiguous")
            return matches
        if op in ("compare", "exists"):
            value = args[0]
            if isinstance(value, list):
                value = self._eval(value)
            elif row is not None:
                value = self._field(row, value)
            if op == "exists":
                if isinstance(args[0], list):
                    if not isinstance(value, (set, list)):
                        raise QueryError("Expected a collection")
                    return bool(value)
                if row is None:
                    raise QueryError("Field existence requires a row")
                return value is not MISSING
            if isinstance(value, set):
                raise QueryError("Compare a scalar, not an entity set")
            return compare(value, args[1], args[2])
        if op in ("and", "or", "not"):
            values = [self._eval(child, row) for child in args]
            if any(v is not None and type(v) is not bool for v in values):
                raise QueryError("Expected boolean conditions")
            if op == "not":
                return None if values[0] is None else not values[0]
            decisive = op == "or"
            if decisive in values:
                return decisive
            return None if None in values else not decisive
        if op in ("count", "sum", "min", "max"):
            values = self._eval(args[0])
            if not isinstance(values, (list, set)):
                raise QueryError("Expected a collection")
            self._spend(len(values))
            if op == "count":
                return len(values)
            if not values or any(type(v) not in (int, float) for v in values):
                raise QueryError("Expected nonempty numeric values")
            result = {"sum": sum, "min": min, "max": max}[op](values)
            if isinstance(result, float) and not isfinite(result):
                raise QueryError("Numeric overflow")
            return result
        ids = self._ids(args[0])
        self._spend(len(ids))
        if op in SETS:
            return SETS[op](ids, self._ids(args[1]))
        if op == "filter":
            selected = set()
            for key in ids:
                ok = self._eval(args[1], key)
                if type(ok) is not bool:
                    raise QueryError("Missing query evidence or invalid predicate")
                if ok:
                    selected.add(key)
            return selected
        if op == "traverse":
            self._spend(len(self.edges))
            return {
                dst if args[2] == "out" else src
                for src, name, dst in self.edges
                if name == args[1] and (src if args[2] == "out" else dst) in ids
            }
        if op == "join":
            right = self._ids(args[1])
            self._spend(len(right))
            index = defaultdict(list)
            for k in sorted(right):
                index[_key(self._field(k, args[3]))].append(k)
            pairs = []
            for k in sorted(ids):
                matched = index.get(_key(self._field(k, args[2])), ())
                self._spend(len(matched))
                pairs.extend([k, other] for other in matched)
            return pairs
        if op == "select":
            values = [self._field(k, args[1]) for k in sorted(ids)]
            if any(v is MISSING for v in values):
                raise QueryError("Missing projection field")
            return values
        if op == "group_by":
            groups = defaultdict(list)
            for k in sorted(ids):
                groups[_key(self._field(k, args[1]))].append(k)
            return [{"key": key, "ids": group} for (_, key), group in sorted(groups.items())]
        raise QueryError("Unsupported operation")
