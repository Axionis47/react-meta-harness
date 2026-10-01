"""Actual MCP subprocess, in-memory inventory and an explicitly local fixture actor."""

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from examples.warehouse import SPEC
from repair_runtime.store import ROOT, Archive
from scripts.mcp_service import build_host


class StdioServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.archive = Archive(Path(folder.name) / "test", create=True)
        self.addCleanup(self.archive.close)
        self.plan = json.loads((ROOT / "examples/warehouse-plan.json").read_text())
        self.command = [sys.executable, "-m", "examples.warehouse_stdio"]

    async def test_stdio_server_is_reset_and_observed(self):
        host = build_host(self.archive, SPEC, self.plan, self.command)

        async def fixture(context):
            index = next(c["index"] for c in context["choices"] if c["observation"]["requested"])
            return index, {"provider": "fixture", "model": "stdio-test"}

        initials = []
        for _ in range(2):
            async with host.factory("701") as kernel:
                kernel.job = replace(kernel.job, actor=fixture)
                report = await host.run(kernel)
                self.assertEqual(report["state"], "PASS")
                self.assertEqual(report["metrics"]["writes"], 2)
                self.assertEqual(report["metrics"]["exclusions"], 5)
                initials.append(report["initial"])
        self.assertEqual(initials[0], initials[1])

    async def test_host_pin_prevents_silent_change_of_revision_or_mode(self):
        build_host(self.archive, SPEC, self.plan, self.command)
        with self.assertRaises(ValueError):
            build_host(
                self.archive, SPEC, {**self.plan, "server_revision": "different"}, self.command
            )
        with self.assertRaises(ValueError):
            build_host(self.archive, SPEC, self.plan, self.command, isolated=True)
        with self.assertRaises(ValueError):
            build_host(self.archive, SPEC, {**self.plan, "tasks": {}}, self.command)
