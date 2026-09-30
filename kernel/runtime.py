"""One host-bound episode. Queries have no authority to invoke the adapter."""

import asyncio
from copy import deepcopy

from react_runtime.completion import equal, fingerprint

from .evals import PASS, UNKNOWN
from .graph import Graph


def diff(before, after):
    """Compute a deterministic delta without accepting facts from another scope."""
    if before.scope != after.scope:
        raise ValueError("Cannot compare different scopes")
    old, new = before.entities, after.entities
    return {
        "added": sorted(new.keys() - old.keys()),
        "removed": sorted(old.keys() - new.keys()),
        "changed": sorted(k for k in old.keys() & new.keys() if not equal(old[k], new[k])),
        "links_added": sorted(after.edges - before.edges),
        "links_removed": sorted(before.edges - after.edges),
    }


class Kernel:
    """Host callbacks bind observations, permission checks and postconditions.

    The asynchronous observer receives only the MCP primitive. Authorization and
    verification are synchronous, trusted functions over copies of local state.
    """

    def __init__(
        self,
        scope,
        observer,
        *,
        adapter=None,
        authorize=None,
        verifier=None,
        evaluations=None,
        project=None,
        job=None,
    ):
        if not isinstance(scope, str) or not scope:
            raise ValueError("Expected an episode scope")
        self.scope, self._observer, self._adapter = scope, observer, adapter
        self._authorize, self._verifier = authorize, verifier
        self.evaluations, self._project, self._initial = evaluations, project, None
        self.job = job
        self._lock = asyncio.Lock()
        self._pending = False
        self._clear()

    def _clear(self):
        self._current = self._previous = self._revision = self._verified = None

    async def run(self, expression):
        """Single data-only entry point. Effects are legal only at the root."""
        if not isinstance(expression, list) or not expression or not isinstance(expression[0], str):
            raise ValueError("Expected a primitive expression")
        op, *args = expression
        if op == "react" and not args:
            return await self.react()
        if op == "mcp" and len(args) == 2 and isinstance(args[1], dict):
            return await self.mcp(args[0], **args[1])
        if op == "observe" and not args:
            return await self.observe()
        if op == "diff" and not args:
            return self.diff()
        if op == "invalidate" and not args:
            return self.invalidate()
        if op == "applicable" and len(args) == 2:
            return self.applicable(*args)
        if op == "execute" and len(args) == 3:
            return await self.execute(*args[:2], revision=args[2])
        if op == "verify" and not args:
            return self.verify()
        if op == "evaluate" and not args:
            return self.evaluate()
        return self.query(expression)

    async def react(self, plan=None):
        from .react import ReAct, run_episode

        if self.job is None or self.evaluations is None or self._adapter is None:
            raise ValueError("ReAct needs a host-bound job, evaluations and adapter")
        if plan is None:
            plan = (ReAct(self.evaluations.goals),)
        return await run_episode(self, self.job, tuple(plan))

    async def mcp(self, operation, /, **params):
        if self._adapter is None:
            raise ValueError("No MCP adapter bound")
        if operation == "discover":
            return self._adapter.discover(**params)
        if operation == "inspect":
            return self._adapter.inspect(**params)
        if operation == "read" and set(params) == {"name", "arguments"}:
            return await self._adapter._dispatch(params["name"], params["arguments"], "read")
        raise ValueError("Use discover, inspect or read. Mutations require execute.")

    async def _refresh(self):
        previous = self._current
        self._clear()
        snapshot = await self._observer(self.mcp)
        graph = Graph(snapshot)
        if graph.scope != self.scope:
            raise ValueError("Observation outside this episode")
        self._revision = fingerprint(snapshot)
        if self._initial is None:
            self._initial = deepcopy(graph)
        self._previous, self._current = previous, graph
        return self._revision

    async def observe(self):
        async with self._lock:
            return await self._refresh()

    def invalidate(self):
        if self._lock.locked():
            raise RuntimeError("Observation in progress")
        self._clear()

    def query(self, expression):
        if self._current is None:
            raise ValueError("Observe the current state first")
        return self._current.query(expression)

    def diff(self):
        if self._previous is None:
            raise ValueError("Two observations required")
        return diff(self._previous, self._current)

    @property
    def revision(self):
        return self._revision

    def evaluate(self):
        if self.evaluations is None or self._current is None:
            raise ValueError("Observe state and bind evaluations first")
        return self.evaluations.evaluate(self._initial, self._current)

    def _guards(self, preserve):
        if self.evaluations is None:
            if preserve:
                raise ValueError("Guard requires a bound evaluation")
            return set()
        now = self.evaluate()
        if not set(preserve) <= set(self.evaluations.goals):
            raise ValueError("Unknown goal guard")
        if UNKNOWN in now.values() or any(now[k] != PASS for k in self.evaluations.invariants):
            return None
        return set(self.evaluations.invariants) | {k for k in preserve if now[k] == PASS}

    def applicable(self, name, arguments, *, preserve=()):
        return self.assess(name, arguments, preserve=preserve)[0] == "allowed"

    def assess(self, name, arguments, *, preserve=(), project=False):
        """Private evidence for the controller. Never give eval reports to the actor."""
        if (
            self._pending
            or self._current is None
            or self._adapter is None
            or self._authorize is None
            or self._verifier is None
        ):
            return "unavailable", {}
        self._adapter.validate(name, arguments, "write")
        if self._authorize(deepcopy(self._current), name, deepcopy(arguments)) is not True:
            return "permission", {}
        guards = self._guards(preserve)
        if guards is None:
            return "unknown", {}
        if not guards and (not project or self._project is None):
            return "allowed", {}
        if self._project is None:
            return "unknown", {}
        predicted = self._project(deepcopy(self._current), name, deepcopy(arguments))
        if not isinstance(predicted, Graph) or predicted.scope != self.scope:
            return "unknown", {}
        checks = self.evaluations.evaluate(self._initial, predicted)
        if any(checks[k] == UNKNOWN for k in guards):
            return "unknown", checks
        if any(checks[k] != PASS for k in self.evaluations.invariants):
            return "invariant", checks
        if any(checks[k] != PASS for k in guards):
            return "guard", checks
        return "allowed", checks

    def verify(self):
        """Result of the last independent readback, or None without current evidence."""
        return self._verified

    async def execute(self, name, arguments, *, revision, preserve=()):
        async with self._lock:
            args = deepcopy(arguments)
            if self._pending:
                raise RuntimeError("Unknown write outcome requires reconciliation")
            preserve = tuple(preserve)
            if revision != self._revision or not self.applicable(name, args, preserve=preserve):
                raise PermissionError("Action is stale or inapplicable")
            if await self._refresh() != revision or not self.applicable(
                name, args, preserve=preserve
            ):
                raise PermissionError("Observed state changed. Query again.")
            guards = self._guards(preserve)
            if guards is None:
                raise PermissionError("Cannot establish guards")
            before = self._current
            self._clear()
            self._pending = True
            # Cancellation, tool errors, malformed responses and readback failures
            # leave writes blocked. Never retry an ambiguous native operation.
            await self._adapter._dispatch(name, args, "write")
            await self._refresh()
            self._previous = before
            verified = self._verifier(deepcopy(before), deepcopy(self._current), name, args)
            if type(verified) is not bool:
                raise ValueError("Unknown postcondition")
            if guards:
                actual = self.evaluate()
                if any(actual[k] == UNKNOWN for k in guards):
                    raise ValueError("Unknown guard outcome")
                verified &= all(actual[k] == PASS for k in guards)
            self._verified, self._pending = verified, False
            return {"verified": verified, "revision": self._revision, "diff": self.diff()}
