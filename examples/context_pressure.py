"""Controlled load experiment. Limit the public JSON observation to 512 bytes per step."""

import argparse
import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

from examples.warehouse import SUITE, warehouse
from repair_runtime.metaharness import MetaHarness
from repair_runtime.store import Archive

CASES = {"train": ["411", "412"], "development": ["511", "512"], "test": ["611", "612"]}


@asynccontextmanager
async def constrained(case):
    async with warehouse(case) as kernel:
        base = kernel.job

        def requested(graph):
            # Restrict the product surface to the order list, including already filled rows.
            for name, args in base.choices(graph):
                if graph.entities[args["sku"]]["properties"]["requested"]:
                    yield name, args

        source = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        kernel.job = replace(
            base, choices=requested, context_chars=512, version=base.version + source
        )
        yield kernel


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()
    a = Archive(args.archive, create=True)
    try:
        with a.db:
            a.event(
                "PRESSURE_PROFILE",
                {"source": a.put(Path(__file__).read_text()), "budget_bytes": 512},
            )
        host = MetaHarness(a, "warehouse_pressure", SUITE, trial_factory=constrained, **CASES)
        for case in CASES["train"]:
            print(json.dumps(await host.request("case-" + case, case)), flush=True)
        result = await host.optimize()
        print(json.dumps(result), flush=True)
        print(json.dumps(host.status()), flush=True)
        if result["status"] in ("ACCEPTED", "RETAINED", "ABSTAINED"):
            print(json.dumps(await host.benchmark()), flush=True)
    finally:
        a.close()


if __name__ == "__main__":
    asyncio.run(main())
