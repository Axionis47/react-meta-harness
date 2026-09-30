#!/usr/bin/env python3
"""Local JSON-lines kernel service. The host binds the world factory, never a client."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kernel import PRIMITIVES
from react_runtime.loop import parse_json
from repair_runtime.metaharness import MetaHarness
from repair_runtime.store import Archive


async def dispatch(host, message, *, admin=False):
    if not isinstance(message, dict) or set(message) != {"method", "arguments"}:
        raise ValueError("Expected method and arguments")
    name, args = message["method"], message["arguments"]
    if not isinstance(args, dict):
        raise ValueError("Expected named arguments")
    if name == "primitives" and not args:
        return PRIMITIVES
    if name == "status" and not args:
        return host.status()
    if name == "run" and set(args) == {"request_id", "case"}:
        return await host.request(**args)
    if name == "definitions" and set(args) == {"request_id"}:
        return host.inspect(**args)
    if name == "trace" and set(args) == {"request_id", "expression"}:
        return host.inspect(**args)
    if admin:
        if name == "optimize" and not args:
            return await host.optimize()
        if name == "benchmark" and not args:
            return await host.benchmark()
        if name == "rollback" and set(args) == {"expected"}:
            return host.rollback(**args)
    raise ValueError("Unsupported request or missing administrator role")


async def serve(host, *, admin=False):
    """One private process per trusted host. No user-provided code or transport settings."""
    for line in sys.stdin:
        try:
            if len(line.encode()) > 65536:
                raise ValueError("Oversized request")
            response = await dispatch(host, parse_json(line), admin=admin)
        except (KeyError, TypeError, ValueError, RuntimeError) as exc:
            response = {"error": type(exc).__name__}
        print(json.dumps(response, allow_nan=False), flush=True)


async def main():
    from examples.warehouse import CASES, SUITE, warehouse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--admin", action="store_true")
    args = parser.parse_args()
    a = Archive(args.archive, create=not args.archive.exists())
    try:
        host = MetaHarness(a, "warehouse", SUITE, trial_factory=warehouse, **CASES)
        await serve(host, admin=args.admin)
    finally:
        a.close()


if __name__ == "__main__":
    asyncio.run(main())
