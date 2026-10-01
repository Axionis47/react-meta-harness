"""Check the offline demo against the public measurements without calling a model."""

import json
import unittest

from examples.demo import compare
from repair_runtime.store import ROOT


class DemoTests(unittest.IsolatedAsyncioTestCase):
    async def test_menu_sizes_and_byte_limit(self):
        counts = json.loads((ROOT / "token-counts.json").read_text())["warehouse"]
        pair = json.loads((ROOT / "case-411.json").read_text())
        expected = list(counts["standard"]["arms"].values()) + list(
            counts["limited"]["arms"].values()
        )
        runs = [run async for _, run in compare()]
        self.assertEqual(len(runs), len(expected))
        for run, item in zip(runs, expected):
            steps = [e for stage in run["stages"] for e in stage["events"]]
            self.assertEqual(run["model"]["provider"], "fixture")
            self.assertIsNone(run["metrics"]["tokens"])
            self.assertEqual([e["available"] for e in steps], item["choices_per_step"])
            self.assertEqual(run["state"], "PASS" if item["passed"] else "FAIL")
        for run, original in zip(runs[-2:], (pair["one_loop"], pair["two_loops"])):
            self.assertEqual(run["stop"], original["stop"])
            self.assertEqual(run["metrics"]["writes"], original["counts"]["writes"])
            self.assertEqual(
                [e["size"] for stage in run["stages"] for e in stage["events"]],
                [e["input_bytes"] for e in original["steps"]],
            )
