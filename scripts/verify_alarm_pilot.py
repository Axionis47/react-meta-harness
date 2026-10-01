"""Check a local AppWorld comparison offline. Emit aggregate measurements only."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from appworld_runtime.surface import check_inputs, fingerprint_inputs
from examples.appworld_alarm_pilot import EDIT, ORIGINAL, WRITE, training_cases
from kernel import ReAct
from react_runtime.completion import fingerprint
from repair_runtime.store import ROOT, runtime_sources
from scripts.verify_operators import check_run, require, summarize


def read(path):
    return json.loads(path.read_text())


def verify(archive, root, first_pair=False):
    manifest = read(archive / "manifest.json")
    tasks = training_cases(root)
    if first_pair:
        tasks = tasks[:1]
    order = [
        [task, repeat, arm]
        for repeat in range(1 if first_pair else 2)
        for i, task in enumerate(tasks)
        for arm in (("split", "one") if (i + repeat) % 2 else ("one", "split"))
    ]
    names = [f"{task}-{repeat}-{arm}" for task, repeat, arm in order]
    require(manifest["tasks"] == tasks and manifest["order"] == order, "Unexpected design")
    require(set(names) == {d.name for d in archive.iterdir() if d.is_dir()}, "Incomplete batch")
    src = runtime_sources()
    require(src == manifest["sources"], "Source mismatch")
    require(fingerprint_inputs(root, tasks, "phone") == manifest["inputs"], "Different data")
    check_inputs(root, manifest["inputs"])
    plans = {"one": ORIGINAL, "split": (ReAct(("reschedule",)), ReAct(("disable",)))}
    hashes = {k: fingerprint([asdict(stage) for stage in v]) for k, v in plans.items()}
    require(
        fingerprint(manifest["schedule"]) == hashes["one"] and manifest["edit"] == EDIT,
        "Unexpected edit",
    )
    rows, starts, worlds, sequences = [], {}, set(), {}
    for name, (task, repeat, arm) in zip(names, order):
        directory = archive / name
        run = read(directory / "run.json")
        require(run["state"] in ("PASS", "FAIL"), "Unresolved episode")
        check_run(run)
        require(run["arm"] == arm and run["task"] == task and not run["plain"], "Wrong arm")
        require(run["plan"] == fingerprint(run["schedule"]) == hashes[arm], "Schedule mismatch")
        start = [run[k] for k in ("initial", "inputs", "suite", "model")]
        require(starts.setdefault(task, start) == start, "Unequal starting conditions")
        evaluation = read(directory / "evaluation.json")
        world = run["experiment"]
        require(
            world not in worlds and world in Path(evaluation["native_output_directory"]).parts,
            "Repeated or mismatched world",
        )
        worlds.add(world)
        receipt = run["external"]
        result = evaluation["native_result"]
        require(
            evaluation["status"] == "EVALUATED"
            and receipt["receipt"] == fingerprint(evaluation)
            and receipt["inputs"] == fingerprint(manifest["inputs"])
            and receipt["state"] == run["state"]
            and result["success"] == (run["state"] == "PASS")
            and receipt["checks"]
            == result["num_tests"]
            == len(result["passes"]) + len(result["failures"])
            and receipt["passed"] == len(result["passes"]),
            "Official result mismatch",
        )
        log = (directory / "session/mcp-transcript.jsonl").read_text().splitlines()
        started = [e for e in map(json.loads, log) if e["event"] == "call_started"]
        calls = [e["name"] for e in started]
        sequences[task, repeat, arm] = [
            fingerprint(e["arguments"]) for e in started if e["name"] == WRITE
        ]
        require(
            len(calls) == receipt["native_calls"]
            and calls.count(WRITE) == run["metrics"]["writes"],
            "API call mismatch",
        )
        events = [e for stage in run["stages"] for e in stage["events"]]
        require(
            sum(e.get("verified") is True for e in events) == calls.count(WRITE),
            "Unverified writes",
        )
        rows.append(run)
    require(
        all(all(row[k] == rows[0][k] for k in ("model", "appworld", "db")) for row in rows),
        "Model or environment mismatch",
    )
    totals = summarize(rows)
    for arm, counts in totals.items():
        for key in ("elapsed_ms", "tool_calls"):
            del counts[key]
        counts["episodes_using_all_stages"] = sum(
            r["arm"] == arm
            and len(r["stages"]) == len(plans[arm])
            and all(s["events"] for s in r["stages"])
            for r in rows
        )
    matching = sum(
        sequences[task, repeat, "one"] == sequences[task, repeat, "split"]
        for task, repeat, arm in order
        if arm == "one"
    )
    return {
        "scope": "AppWorld phone alarms, exposed training variants of one task",
        "design": "Setup pair"
        if first_pair
        else "Two fixed schedules in both orders on each variant",
        "appworld": rows[0]["appworld"],
        "db": rows[0]["db"],
        "model": rows[0]["model"],
        "training_variants": len(tasks),
        "distinct_worlds": len(worlds),
        "paired_comparisons": len(rows) // 2,
        "pairs_with_identical_update_sequence": matching,
        "schedules": {k: [list(op.goals) for op in v] for k, v in plans.items()},
        "notes": [
            "Each run used a fresh world. Paired runs had the same initial state, inputs and model.",
            "The host calculated the permitted updates. Qwen selected one at a time.",
            "The split changed the focus and reset action history. Both stages shared the world and budget.",
            "The outer controller did not propose, choose or activate a schedule in this pilot.",
            "passed counts successful episodes. official_passed counts individual AppWorld checks.",
            "official_native_calls counts all API calls, including login, reads, writes and completion.",
            "context_bytes counts JSON observations. tokens counts Qwen input and output tokens.",
        ],
        "totals": totals,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--root", type=Path, default=ROOT / ".appworld")
    parser.add_argument("--first-pair", action="store_true")
    args = parser.parse_args()
    print(json.dumps(verify(args.archive, args.root.resolve(), args.first_pair), indent=2))
