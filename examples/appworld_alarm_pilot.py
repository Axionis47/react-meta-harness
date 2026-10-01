"""Isolated AppWorld training pilot for a fixed schedule comparison. No promotion."""

import argparse
import asyncio
import json
import os
import re
import traceback
import uuid
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

from appworld_runtime.inference import response
from appworld_runtime.rpc import request
from appworld_runtime.session import AppWorldSession
from appworld_runtime.surface import check_inputs, fingerprint_inputs
from kernel import Eval, EvalSuite, Job, Kernel, MCPAdapter, ReAct, qwen
from kernel.evals import FAIL, PASS, UNKNOWN
from kernel.react import run_episode
from react_runtime.completion import fingerprint
from repair_runtime.metaharness import apply_edit, plan_data
from repair_runtime.store import ROOT, runtime_sources

WRITE = "phone__update_alarm"
TOOL = "native:" + WRITE
READ = "phone__show_alarms"
EDIT = {"operator": 0, "kind": "split", "goals": ["reschedule"]}
ORIGINAL = (ReAct(("reschedule", "disable")),)


def parse_task(text):
    """Support the public two-part alarm request only."""
    m = re.fullmatch(
        r"I am going on a vacation\. Move my (.+?) phone alarm to (\d+) "
        r"(hours?|minutes?) (earlier|later) and disable the rest\.",
        text,
    )
    if not m:
        raise ValueError("Unsupported task binding")
    minutes = int(m[2]) * (60 if m[3].startswith("hour") else 1)
    if minutes <= 0 or minutes >= 1440:
        raise ValueError("Unsupported shift")
    return normalise(m[1]), minutes if m[4] == "later" else -minutes


def training_cases(root):
    """Find the three supported variants using public training instructions only."""
    data = root / "data"
    matches = []
    for task in (data / "datasets/train.txt").read_text().splitlines():
        if not re.fullmatch(r"[a-zA-Z0-9_]+", task):
            raise ValueError("Invalid training task identifier")
        instruction = json.loads((data / "tasks" / task / "specs.json").read_text())["instruction"]
        try:
            parse_task(instruction)
        except ValueError:
            continue
        matches.append(task)
    if len(matches) != 3 or len(set(matches)) != 3:
        raise ValueError("Expected three distinct training variants for the alarm pilot")
    return sorted(matches)


def normalise(label):
    return " ".join(label.casefold().replace("-", " ").split())


def shifted(time, minutes):
    return (datetime.strptime(time, "%H:%M") + timedelta(minutes=minutes)).strftime("%H:%M")


def contract(initial, text):
    label, delta = parse_task(text)
    targets = {
        key for key, row in initial.items() if normalise(row["properties"]["label"]) == label
    }
    if not targets or targets == set(initial):
        raise ValueError("Missing target or comparison group")
    expected = deepcopy(initial)
    for key, row in expected.items():
        fields = row["properties"]
        if key in targets:
            fields["time"] = shifted(fields["time"], delta)
        else:
            fields["enabled"] = False
    return targets, expected


def permitted(current, initial, expected, targets):
    """Offer each remaining required field update. Skip unchanged or stale rows."""
    for key in sorted(initial):
        if current[key] != initial[key] or current[key] == expected[key]:
            continue
        field = "time" if key in targets else "enabled"
        yield TOOL, {"alarm_id": int(key.split(":")[1]), field: expected[key]["properties"][field]}


class PhoneSession:
    def __init__(self, session):
        self.s = session

    def call(self, name, args):
        request(self.s.address, "describe", {"name": name})
        return response(request(self.s.address, "call", {"name": name, "arguments": args}))

    def login(self):
        accounts = self.call("supervisor__show_account_passwords", {})
        password = next(r["password"] for r in accounts if r["account_name"].casefold() == "phone")
        login = self.call(
            "phone__login",
            {"username": self.s.info["supervisor"]["phone_number"], "password": password},
        )
        bound = request(
            self.s.address,
            "bind_credentials",
            {"application": "phone", "values": {"access_token": login["access_token"]}},
        )
        if bound.get("rejected"):
            raise ValueError("Credential binding failed")

    async def list_tools(self, cursor=None):
        return {"tools": [request(self.s.address, "describe", {"name": WRITE})["tool"]]}

    async def call_tool(self, name, arguments):
        if name != WRITE:
            raise PermissionError("Unexpected tool")
        return request(self.s.address, "call", {"name": name, "arguments": arguments})["mcp_result"]

    def observe(self):
        rows = {}
        for page in range(8):
            alarms = self.call(READ, {"page_index": page, "page_limit": 20})
            if not isinstance(alarms, list) or len(alarms) > 20:
                raise ValueError("Incomplete page")
            for alarm in alarms:
                key = "alarm:" + str(int(alarm["alarm_id"]))
                if key in rows or type(alarm["enabled"]) is not bool:
                    raise ValueError("Ambiguous inventory")
                props = {
                    k: alarm[k]
                    for k in (
                        "time",
                        "enabled",
                        "label",
                        "repeat_days",
                        "snooze_minutes",
                        "vibration",
                        "created_at",
                    )
                }
                rows[key] = {"id": key, "type": "Alarm", "properties": props}
            if len(alarms) < 20:
                return rows
        raise ValueError("Missing final page")


async def episode(session, path, root, pins, source_id, arm):
    client = PhoneSession(session)
    text = session.info["instruction"]
    parse_task(text)
    client.login()
    initial = client.observe()
    targets, expected = contract(initial, text)
    scope = "appworld:" + session.task_id + ":phone-alarms"
    adapter = await MCPAdapter.connect(
        {"native": client}, access=lambda k: "write" if k == TOOL else None, max_calls=12
    )

    async def observe(mcp):
        rows = client.observe()
        if set(rows) != set(initial):
            raise ValueError("Alarm coverage changed")
        return {
            "scope": scope,
            "entities": [rows[k] for k in sorted(rows)],
            "relations": [],
            "revision": fingerprint(rows),
            "complete": True,
        }

    def actions(graph):
        return permitted(graph.entities, initial, expected, targets)

    def project(graph, name, args):
        fields = graph.entities["alarm:" + str(args["alarm_id"])]["properties"]
        fields.update({k: v for k, v in args.items() if k != "alarm_id"})
        return graph

    def authorise(graph, name, args):
        return (name, args) in actions(graph)

    def verify(before, after, name, args):
        return (
            project(before, name, args).entities == after.entities and before.edges == after.edges
        )

    def present(graph, name, args):
        item = graph.entities["alarm:" + str(args["alarm_id"])]["properties"]
        return {key: item[key] for key in ("label", "time", "enabled")}

    def goal(group):
        def check(before, current):
            if before.entities != initial:
                return None
            return all(current.entities[k] == expected[k] for k in group)

        return check

    def invariant(before, current):
        return before.entities == initial and all(
            current.entities[k] in (initial[k], expected[k]) for k in initial
        )

    suite = EvalSuite(
        [
            Eval("reschedule", "check", goal(targets), version=source_id),
            Eval("disable", "check", goal(set(initial) - targets), version=source_id),
            Eval("preserve", "check", invariant, invariant=True, version=source_id),
        ]
    )

    async def external(status):
        if status == PASS:
            client.call("supervisor__complete_task", {"status": "success"})
        evaluation = session.evaluate()
        dump(path / "evaluation.json", evaluation)
        check_inputs(root, pins)
        native = evaluation["native_result"]
        log = (path / "session/mcp-transcript.jsonl").read_text().splitlines()
        return {
            "state": (PASS if native["success"] else FAIL)
            if evaluation["status"] == "EVALUATED"
            else UNKNOWN,
            "checks": native["num_tests"],
            "passed": len(native["passes"]),
            "native_calls": sum(json.loads(x)["event"] == "call_started" for x in log),
            "inputs": fingerprint(pins),
            "receipt": fingerprint(evaluation),
        }

    job = Job(
        text,
        {
            "reschedule": "Move the named alarm as requested.",
            "disable": "Disable the other alarms.",
        },
        actions,
        qwen,
        fingerprint([pins, text, source_id, initial]),
        turns=12,
        seconds=300,
        present=present,
        external=external,
    )
    kernel = Kernel(
        scope,
        observe,
        adapter=adapter,
        authorize=authorise,
        verifier=verify,
        project=project,
        evaluations=suite,
        job=job,
    )
    plan = ORIGINAL if arm == "one" else apply_edit(ORIGINAL, EDIT, suite)
    run = await run_episode(kernel, job, plan)
    run.update(
        arm=arm,
        schedule=plan_data(plan),
        appworld=session.info["appworld_version"],
        db=session.info["db_version"],
        task=session.task_id,
        experiment=session.experiment,
    )
    return run


def dump(path, data):
    with path.open("x") as f:
        json.dump(data, f, indent=2, allow_nan=False)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=ROOT / ".appworld")
    parser.add_argument("--first-pair", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    root = args.root.resolve()
    archive = args.archive.resolve()
    archive.mkdir(mode=0o700, parents=True, exist_ok=False)
    tasks = training_cases(root)
    if args.first_pair:
        tasks = tasks[:1]
    src = runtime_sources()
    pins = fingerprint_inputs(root, list(tasks), "phone")
    order = [
        (task, repeat, arm)
        for repeat in range(1 if args.first_pair else 2)
        for i, task in enumerate(tasks)
        for arm in (("one", "split") if (i + repeat) % 2 == 0 else ("split", "one"))
    ]
    dump(
        archive / "manifest.json",
        {
            "tasks": tasks,
            "sources": src,
            "inputs": pins,
            "schedule": plan_data(ORIGINAL),
            "edit": EDIT,
            "order": order,
            "type": "prespecified comparison, no learning",
        },
    )
    for task, repeat, arm in order:
        directory = archive / f"{task}-{repeat}-{arm}"
        directory.mkdir(mode=0o700)
        try:
            with AppWorldSession(
                root=root,
                task_id=task,
                application="phone",
                experiment="alarm_compare_" + uuid.uuid4().hex,
                log_directory=directory / "session",
                max_api_calls=128,
            ) as session:
                run = await episode(session, directory, root, pins, fingerprint(src), arm)
        except Exception as exc:
            (directory / "error.txt").write_text(traceback.format_exc())
            run = {"state": UNKNOWN, "error": type(exc).__name__}
        dump(directory / "run.json", run)
        print(
            task,
            repeat,
            arm,
            run["state"],
            run.get("stop"),
            run.get("error"),
            run.get("metrics"),
            "official checks",
            run.get("external", {}).get("passed"),
            run.get("external", {}).get("checks"),
            flush=True,
        )
        if run["state"] == UNKNOWN:
            raise SystemExit("Unknown outcome. Retained the run and stopped the batch.")


if __name__ == "__main__":
    asyncio.run(main())
