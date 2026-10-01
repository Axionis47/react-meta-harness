#!/usr/bin/env python3
"""Run the local operator service with a host-selected stdio MCP server."""

import argparse
import asyncio
import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from kernel import Eval, EvalSuite
from kernel.bindings import bind_table
from react_runtime.completion import fingerprint
from react_runtime.loop import parse_json
from repair_runtime.metaharness import MetaHarness
from repair_runtime.store import Archive
from scripts.operator_service import serve


def build_host(archive, binding, plan, command, *, isolated=False):
    """A local administrator supplies the process, schema, task map and revision.

    Trial mode requires a server that creates a fresh independent world on every
    launch. Sending a new case ID alone cannot establish sandbox isolation.
    """
    if not command or not plan.get("server_revision") or not plan.get("namespace"):
        raise ValueError("A fixed command, namespace and server revision are required")
    splits = plan["cases"]
    if set(plan["tasks"]) != {case for cases in splits.values() for case in cases}:
        raise ValueError("Task map must match the case split")
    version = fingerprint(
        [plan, binding, command, isolated, sha256(Path(__file__).read_bytes()).hexdigest()]
    )
    with archive.db:
        if archive.db.execute("SELECT 1 FROM meta WHERE key='stdio_binding'").fetchone():
            if archive.meta("stdio_binding") != version:
                raise ValueError("Changed stdio binding or server revision")
        else:
            if archive.db.execute("SELECT 1 FROM meta WHERE key='operators'").fetchone():
                raise ValueError("Use a new archive for a new host")
            archive.set("stdio_binding", version)
            archive.event(
                "MCP_HOST_BOUND",
                {"version": version, "source": archive.put(Path(__file__).read_text())},
            )

    @asynccontextmanager
    async def world(case):
        params = StdioServerParameters(
            command=command[0], args=command[1:], env={"OAK_CASE_ID": case}
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            async with asyncio.timeout(30):
                await client.initialize()
            kernel = await bind_table(
                {plan["namespace"]: client},
                binding,
                scope=plan["family"] + ":" + case,
                task=plan["tasks"][case],
            )
            kernel.job = replace(kernel.job, version=version)
            yield kernel

    suite = EvalSuite(Eval(**check) for check in binding["checks"])
    return MetaHarness(archive, plan["family"], suite, trial_factory=world, **splits)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--binding", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument(
        "--isolated-trials",
        action="store_true",
        help="Enable admin experiments only with a fresh, disposable world per process",
    )
    parser.add_argument(
        "--server",
        required=True,
        nargs=argparse.REMAINDER,
        help="Fixed local MCP server command followed by arguments. Must come last.",
    )
    args = parser.parse_args()
    archive = Archive(args.archive, create=not args.archive.exists())
    try:
        host = build_host(
            archive,
            parse_json(args.binding.read_text()),
            parse_json(args.plan.read_text()),
            args.server,
            isolated=args.isolated_trials,
        )
        await serve(host, admin=args.isolated_trials)
    finally:
        archive.close()


if __name__ == "__main__":
    asyncio.run(main())
