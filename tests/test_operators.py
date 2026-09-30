"""Isolated controller and protocol experiments. All actors here are explicit fixtures."""

import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from examples.warehouse import SUITE, warehouse
from kernel import Eval, EvalSuite, Graph, Job, Kernel, MCPAdapter, ReAct
from kernel.knowledge import trajectory
from kernel.react import validate_plan
from repair_runtime.metaharness import MetaHarness, apply_edit, gate
from repair_runtime.store import Archive
from scripts.operator_service import dispatch

MODEL = {"provider": "fixture", "name": "controlled-test"}
FLAGS = EvalSuite(
    [
        Eval(k, "query", ["exists", ["filter", ["lookup", "Unit"], ["compare", k, "eq", True]]])
        for k in ("a", "b")
    ]
)
CASES = {"train": ["t1", "t2"], "development": ["d1", "d2"], "test": ["h1", "h2"]}


class World:
    def __init__(self, mode="split", broken=None, turns=3):
        self.mode, self.broken, self.turns = mode, broken, turns
        self.calls, self.worlds, self.contexts = [], [], []

    @asynccontextmanager
    async def fresh(self, case):
        self.worlds.append(case)
        props = {"a": self.mode == "guard", "b": False, "tick": 0}
        if self.broken == "drift" and case == "d2":
            props["tick"] = self.worlds.count(case)

        def effect(p, key):
            p["tick"] += 1
            if key in ("a", "b"):
                p[key] = True
            if key == "harm":
                p.update(a=False, b=True)

        class Session:
            async def list_tools(self, cursor=None):
                return {
                    "tools": [
                        {
                            "name": "act",
                            "inputSchema": {
                                "type": "object",
                                "required": ["job"],
                                "properties": {"job": {"type": "string"}},
                            },
                        }
                    ]
                }

            async def call_tool(_, name, arguments):
                self.calls.append(arguments["job"])
                effect(props, arguments["job"])
                if self.broken == "timeout":
                    raise TimeoutError()
                return {"isError": False}

        async def observe(mcp):
            return {
                "scope": case,
                "revision": str(props["tick"]),
                "complete": True,
                "relations": [],
                "entities": [{"id": "private-123", "type": "Unit", "properties": dict(props)}],
            }

        def project(g, name, args):
            effect(g.entities["private-123"]["properties"], args["job"])
            return g

        def choices(g):
            jobs = (
                ["a", "b", "idle"]
                if self.mode != "guard"
                else ([] if props["b"] else ["harm", "b"])
            )
            return [("db:act", {"job": k}) for k in jobs]

        async def actor(context):
            self.contexts.append(context)
            if self.mode == "guard":
                return 0, MODEL
            action = "idle" if context["history"] else context["focus"][0]
            if self.broken == "dev" and case == "d2":
                action = "idle"
            selected = next(
                (c["index"] for c in context["choices"] if c["arguments"]["job"] == action), 0
            )
            return selected, MODEL

        async def external(state):
            return {"state": "FAIL" if self.broken == "external" else state}

        adapter = await MCPAdapter.connect({"db": Session()}, access=lambda k: "write")
        yield Kernel(
            case,
            observe,
            adapter=adapter,
            authorize=lambda g, n, a: True,
            verifier=lambda b, a, n, x: project(b, n, x).entities == a.entities,
            project=project,
            evaluations=FLAGS,
            job=Job(
                "set two flags",
                {"a": "a", "b": "b"},
                choices,
                actor,
                "test/1",
                turns=self.turns,
                external=external,
            ),
        )


def fake_review(kind, inputs, fault=None):
    def ask(config, body):
        packet = json.loads(body)
        inputs.append(packet)
        if fault == "judge" or fault == "proposer" and packet["diagnosis"]:
            raise RuntimeError()
        if packet["diagnosis"] is None:
            response = {
                "operator": 0,
                "citations": ["T1", "T1" if fault == "refs" else "T2"],
                "reason": "Fixture intervention",
            }
        else:
            goals = {"split": ["a"], "guard": ["a"], "view": ["a", "b"], "compact": []}.get(
                kind, ["x"]
            )
            response = {"edits": [{"kind": kind, "operator": 0, "goals": goals}]}
        return {"stats": {"models": {"fixture": {}}}, "response": json.dumps(response)}

    return ask


class OperatorTests(unittest.IsolatedAsyncioTestCase):
    def harness(self, world):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        archive = Archive(Path(folder.name) / "archive", create=True)
        self.addCleanup(archive.close)
        return MetaHarness(archive, "flags", FLAGS, trial_factory=world.fresh, **CASES)

    async def optimize(self, host, edit="split", fault=None):
        calls = []
        with patch(
            "scripts.check_models.gemini_request", side_effect=fake_review(edit, calls, fault)
        ):
            result = await host.optimize()
        self.assertNotIn("private-123", json.dumps(calls))
        self.assertNotIn("set two flags", json.dumps(calls))
        if len(calls) == 2:
            self.assertIsNone(calls[0]["diagnosis"])
            self.assertIsNotNone(calls[1]["diagnosis"])
        return result

    async def test_split_gated_promoted_and_rollback(self):
        world = World()
        host = self.harness(world)
        initial = host.status()["schedule"]
        original = await host.request("first", "t1")
        self.assertEqual(original["state"], "FAIL")
        result = await self.optimize(host)
        self.assertEqual(result["status"], "ACCEPTED")
        self.assertNotEqual(initial, result["schedule"])
        self.assertEqual(len(host.plan()), 2)
        self.assertFalse(set(world.worlds) & set(CASES["test"]))
        trials = host.a.get(result["receipt"])["trials"]
        self.assertEqual(len(trials[0]["pairs"]), 8)
        self.assertEqual(len(host.a.get(result["receipt"])["reviews"]), 2)
        self.assertEqual(await host.request("first", "t1"), original)
        self.assertEqual((await host.request("second", "t1"))["state"], "PASS")
        self.assertEqual(world.contexts[-1]["history"], [])
        self.assertEqual(world.contexts[-1]["remaining"], 2)
        self.assertTrue(host.a.audit()["complete"])
        with self.assertRaises(ValueError):
            host.rollback(initial)
        self.assertEqual(host.rollback(result["schedule"])["schedule"], initial)
        self.assertEqual((await self.optimize(host))["status"], "ALREADY_REVIEWED")

    async def test_guard_preserves_goal_and_excludes_harm(self):
        world = World("guard")
        host = self.harness(world)
        self.assertEqual((await self.optimize(host, "guard"))["status"], "ACCEPTED")
        self.assertEqual(host.plan()[0].preserve, ("a",))
        result = await host.request("guarded", "t2")
        self.assertEqual(result["state"], "PASS")
        self.assertEqual(world.calls[-1], "b")
        self.assertEqual(
            host.inspect(
                "guarded",
                ["count", ["filter", ["lookup", "Choice"], ["compare", "reason", "eq", "guard"]]],
            ),
            1,
        )
        self.assertEqual(
            host.inspect("guarded", ["traverse", ["lookup", "Step"], "selected", "out"]),
            ["step:1:choice:1"],
        )
        self.assertNotIn("private-123", json.dumps(host.inspect("guarded")))

    async def test_view_and_external_evaluator(self):
        for fault, expected in ((None, "ACCEPTED"), ("external", "RETAINED")):
            host = self.harness(World(broken=fault))
            result = await self.optimize(host, "view")
            self.assertEqual(result["status"], expected)

    async def test_abstain_on_drift_unknown_or_regression(self):
        for fault, expected in (
            ("timeout", "INCONCLUSIVE"),
            ("dev", "RETAINED"),
            ("drift", "INCONCLUSIVE"),
        ):
            host = self.harness(World(broken=fault))
            result = await self.optimize(host)
            self.assertEqual(result["status"], expected)
            self.assertEqual(len(host.plan()), 1)
        self.assertEqual(gate([], {}, {"train": ["t1"]}), "INCONCLUSIVE")

    async def test_citations_and_provider_errors_have_separate_receipts(self):
        for fault, expected in (
            ("judge", "JUDGE_UNAVAILABLE"),
            ("proposer", "PROPOSER_FAILED"),
            ("refs", "INVALID_DIAGNOSIS"),
            (None, "PROPOSER_FAILED"),
        ):
            host = self.harness(World())
            result = await self.optimize(host, "change_permissions", fault)
            self.assertEqual(result["status"], expected)
            self.assertEqual(len(host.plan()), 1)

    async def test_sealed_test_and_no_budget_reset(self):
        world = World(turns=1)
        host = self.harness(world)
        self.assertEqual((await self.optimize(host))["status"], "RETAINED")
        report = await host.benchmark()
        self.assertEqual(len(report["rows"]), 8)
        self.assertTrue(all(row["metrics"]["model_calls"] == 1 for row in report["rows"]))
        self.assertEqual((await host.optimize())["status"], "SEALED")
        self.assertEqual((await host.benchmark())["status"], "SEALED")
        with self.assertRaises(ValueError):
            await host.request("test", "h1")

    async def test_operator_service_privileges_and_scope(self):
        world = World()
        host = self.harness(world)
        for method in ("optimize", "benchmark", "rollback", "execute", "mcp"):
            with self.assertRaises(ValueError):
                await dispatch(host, {"method": method, "arguments": {}})
        msg = {"method": "run", "arguments": {"case": "t1", "request_id": "one"}}
        before = await dispatch(host, msg)
        self.assertEqual(await dispatch(host, msg), before)
        with self.assertRaises(ValueError):
            await host.request("one", "t2")
        self.assertEqual(len(world.worlds), 1)
        self.assertEqual(
            await dispatch(
                host,
                {
                    "method": "trace",
                    "arguments": {"request_id": "one", "expression": ["count", ["lookup", "Step"]]},
                },
            ),
            3,
        )
        with self.assertRaises(ValueError):
            await dispatch(
                host,
                {
                    "method": "trace",
                    "arguments": {"request_id": "one", "expression": ["mcp", "read", {}]},
                },
            )

    async def test_sdk_shacl_projection_hidden_evals_and_fresh_worlds(self):
        contexts = []

        async def actor(c):
            contexts.append(c)
            return next(x["index"] for x in c["choices"] if x["observation"]["requested"]), MODEL

        async with warehouse("105", actor) as kernel:
            result = await kernel.run(["react"])
        self.assertEqual(result["state"], "PASS")
        self.assertEqual(result["metrics"]["exclusions"], 5)
        self.assertEqual(result["metrics"]["writes"], 2)
        self.assertTrue(all(c["observation"]["stock"] == 0 for c in contexts[0]["choices"]))
        self.assertFalse(any(x in json.dumps(contexts) for x in ("capacity", "sh:", "invariant")))
        self.assertEqual(trajectory(result).query(["count", ["lookup", "Outcome"]]), 3)
        async with warehouse("108", actor) as kernel:
            another = await kernel.run(["react"])
        self.assertEqual(another["definitions"], result["definitions"])
        self.assertNotEqual(another["initial"], result["initial"])
        self.assertEqual(result["suite"], SUITE.digest)

    def test_edit_validation_and_merge(self):
        plan = (ReAct(("a", "b"), ("a",)),)
        split = apply_edit(plan, {"operator": 0, "kind": "split", "goals": ["a"]}, FLAGS)
        self.assertEqual(
            apply_edit(split, {"operator": 0, "kind": "merge", "goals": []}, FLAGS), plan
        )
        for kind, goals in (
            ("split", []),
            ("view", ["x"]),
            ("guard", ["a"]),
            ("split", ["a", "b"]),
        ):
            with self.assertRaises(ValueError):
                apply_edit(plan, {"operator": 0, "kind": kind, "goals": goals}, FLAGS)
        with self.assertRaises(ValueError):
            validate_plan((ReAct(("a", "a")),), FLAGS)

    def test_unknown_missing_target_and_invalid_checks(self):
        graph = Graph(
            {"scope": "a", "revision": "v", "complete": True, "entities": [], "relations": []}
        )
        shape = "@prefix sh: <http://www.w3.org/ns/shacl#> . [] a sh:NodeShape ; sh:targetClass <urn:oak:type:Missing> ."
        for check in (
            Eval("a", "shacl", shape),
            Eval("a", "shacl", "malformed"),
            Eval("a", "check", lambda b, c: 1, version="1"),
        ):
            self.assertEqual(check.evaluate(graph, graph), "UNKNOWN")
        with self.assertRaises(ValueError):
            EvalSuite([Eval("a", "check", lambda b, c: True)])
