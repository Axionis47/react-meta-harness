"""Exercise the warehouse harness with a fixed test actor and fixed schedules."""

import asyncio
import logging
from dataclasses import replace

from examples.context_pressure import constrained
from examples.warehouse import SUITE, warehouse
from kernel import ReAct
from kernel.react import run_episode
from repair_runtime.metaharness import apply_edit


async def fixture_actor(observation):
    """Use only the visible menu. Prefer the requested ambient item, then cold."""
    for zone in ("ambient", "cold"):
        for choice in observation["choices"]:
            item = choice["observation"]
            if item["requested"] and item["stock"] == 0 and item["zone"] == zone:
                return choice["index"], {"provider": "fixture", "name": "ambient-first"}
    raise ValueError("No requested empty item in the menu")


async def compare():
    base = (ReAct(("ambient", "cold")),)
    view = apply_edit(base, {"kind": "view", "operator": 0, "goals": ["ambient", "cold"]}, SUITE)
    split = {"kind": "split", "operator": 0, "goals": ["ambient"]}
    # Each row gets a fresh inventory. Only the last two rows have a byte cap of 512.
    settings = [
        ("All items", warehouse, base, True),
        ("Stock limit", warehouse, base, False),
        ("Goal filter", warehouse, view, False),
        ("Filter and split", warehouse, apply_edit(view, split, SUITE), False),
        ("512 bytes, one loop", constrained, base, False),
        ("512 bytes, split", constrained, apply_edit(base, split, SUITE), False),
    ]
    for label, world, schedule, plain in settings:
        async with world("411") as kernel:
            job = replace(kernel.job, actor=fixture_actor)
            run = await run_episode(kernel, job, schedule, plain=plain)
        yield label, run


async def main():
    print("Offline fixture with fixed choices and schedules. No model calls.")
    print(f"{'Configuration':<24}{'Choices':<11}{'Bytes per step':<19}{'Writes':<9}Stop")
    async for label, run in compare():
        if run["state"] == "UNKNOWN":
            raise RuntimeError(f"{label} stopped unexpectedly: {run.get('stop')}")
        events = [event for stage in run["stages"] for event in stage["events"]]
        choices = ", ".join(str(event["available"]) for event in events)
        sizes = ", ".join(str(event["size"]) for event in events)
        print(f"{label:<24}{choices:<11}{sizes:<19}{run['metrics']['writes']:<9}{run['stop']}")


if __name__ == "__main__":
    logging.disable(logging.INFO)
    asyncio.run(main())
