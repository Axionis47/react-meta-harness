#!/usr/bin/env python3
"""Offline checks on warehouse experiments. Never dispatch a tool."""

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kernel.react import metrics
from react_runtime.completion import fingerprint
from repair_runtime.metaharness import gate, load_plan, plan_data
from repair_runtime.store import Archive


def require(condition, message):
    if not condition:
        raise ValueError(message)


def summarize(records):
    groups = defaultdict(list)
    for row in records:
        groups[row["arm"]].append(row)
    result = {}
    for arm, rows in sorted(groups.items()):
        fields = (
            "model_calls",
            "tool_calls",
            "writes",
            "denials",
            "exclusions",
            "tokens",
            "context_bytes",
            "elapsed_ms",
        )
        item = {
            key: sum(r["metrics"][key] for r in rows)
            if all(r.get("metrics", {}).get(key) is not None for r in rows)
            else None
            for key in fields
        }
        item.update(
            episodes=len(rows),
            passed=sum(r["state"] == "PASS" for r in rows),
            unknown=sum(r["state"] == "UNKNOWN" for r in rows),
        )
        if all("native_calls" in r.get("external", {}) for r in rows):
            for key in ("native_calls", "checks", "passed"):
                item["official_" + key] = sum(r["external"][key] for r in rows)
        result[arm] = item
    return result


def check_run(run):
    if run["state"] == "UNKNOWN":
        return
    require(
        run["metrics"] == {**metrics(run), "elapsed_ms": run["metrics"]["elapsed_ms"]},
        "Metrics mismatch",
    )
    if run["state"] == "PASS":
        require(
            run["stop"] == "COMPLETE"
            and all(v == "PASS" for v in run["final"].values())
            and run.get("external", {"state": "PASS"})["state"] == "PASS",
            "Unsupported pass",
        )
    for stage in run["stages"]:
        for event in stage["events"]:
            if "selected" in event:
                option = event["choices"][event["selected"]]
                require(option["digest"] == event["action"], "Choice mismatch")
                require(
                    (option["reason"] == "allowed") == bool(event.get("verified")),
                    "Invalid dispatch",
                )


def operators(path):
    # Open immutable objects against their recorded source revision without resuming a writer.
    a = Archive.__new__(Archive)
    a.root = path.resolve()
    a.db = sqlite3.connect(a.root.as_uri() + "/archive.sqlite?mode=ro", uri=True)
    a.db.row_factory = sqlite3.Row
    try:
        audit = a.audit()
        for name, ref in a.meta("source_snapshots").items():
            require(
                sha256(a.get(ref)["text"].encode()).hexdigest() == a.meta("sources")[name],
                "Source mismatch",
            )
        config = a.meta("operators")
        trials, reviews = [], []
        for ref in a.meta("operator_batches").values():
            require(ref != "STARTED", "Incomplete experiment")
            batch = a.get(ref)
            for review in batch["reviews"]:
                receipt = a.get(review)
                request = a.get(receipt["input"])
                require(
                    fingerprint(request["operators"]) == batch["parent"], "Review parent mismatch"
                )
                for item in request["evidence"].values():
                    sample = a.get(item["receipt"])
                    require(
                        sample["case"] in config["cases"]["train"]
                        and sample["plan"] == batch["parent"]
                        and sample["state"] == item["state"],
                        "Evidence outside training split",
                    )
                    check_run(sample)
                if "envelope" in receipt:
                    envelope = a.get(receipt["envelope"])
                    require(
                        receipt["models"] == sorted(envelope["stats"]["models"]),
                        "Model identity mismatch",
                    )
                reviews.append({k: receipt.get(k) for k in ("role", "models", "status")})
            for trial in batch.get("trials", []):
                pairs, records = [], []
                for row in trial["pairs"]:
                    pair = dict(row)
                    for side, ref in (("before", batch["parent"]), ("after", trial["candidate"])):
                        run = a.get(row[side])
                        check_run(run)
                        require(
                            run["plan"] == ref
                            and run["case"] == row["case"]
                            and not run.get("plain"),
                            "Trial identity mismatch",
                        )
                        pair[side] = run
                        records.append({"arm": side, **run})
                    if row["matched"]:
                        require(
                            pair["before"]["inputs"] == pair["after"]["inputs"]
                            and pair["before"]["model"] == pair["after"]["model"],
                            "False pair",
                        )
                    pairs.append(pair)
                require(
                    trial["status"] == gate(pairs, trial["edit"], config["cases"]),
                    "Decision mismatch",
                )
                trials.append(
                    {"edit": trial["edit"], "status": trial["status"], "arms": summarize(records)}
                )
            if batch["status"] == "ACCEPTED":
                require(
                    any(
                        t["status"] == "ACCEPTED" and batch["candidate"] == t["candidate"]
                        for t in batch["trials"]
                    ),
                    "Unsupported release",
                )
        result = {
            "audit": audit,
            "scope": config["family"],
            "trials": trials,
            "reviews": reviews,
            "active": a.get(a.meta("schedule")),
        }
        if a.meta("operator_test"):
            report = a.get(a.meta("operator_test"))
            rows = report["rows"]
            schedule = load_plan(a.get(report["active"]))
            arms = "ABCD" if len(schedule) == 1 and len(schedule[0].goals) > 1 else "ABC"
            expected = {(case, arm) for case in config["test"] for arm in arms}
            require(
                len(rows) == len(expected) and {(r["case"], r["arm"]) for r in rows} == expected,
                "Missing or duplicate test case",
            )
            if report["status"] == "EVALUATED":
                require(
                    all(r["state"] != "UNKNOWN" and r["model"] and r["inputs"] for r in rows)
                    and len({fingerprint(r["model"]) for r in rows}) == 1
                    and all(
                        len({r["inputs"] for r in rows if r["case"] == c}) == 1
                        for c in config["test"]
                    ),
                    "Unpaired test conditions",
                )
            for row in rows:
                run = a.get(row["receipt"])
                check_run(run)
                require(
                    run.get("plain") == (row["arm"] == "A")
                    and (row["arm"] != "C" or run["plan"] == fingerprint(plan_data(schedule))),
                    "Test arm mismatch",
                )
                require(
                    all(run.get(k) == v for k, v in row.items() if k not in ("receipt", "arm"))
                    and run["purpose"] == "held_out_" + row["arm"],
                    "Test receipt mismatch",
                )
            result.update(held_out=summarize(rows), test_status=report["status"], rows=rows)
        return result
    finally:
        a.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--operators", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(operators(args.operators), indent=2))
