"""Offline fixture checks for the optional pilot. No model or native calls."""

import unittest
from copy import deepcopy

from examples.appworld_alarm_pilot import TOOL, contract, parse_task, permitted, shifted


def row(name, time, enabled):
    return {"type": "Alarm", "properties": {"label": name, "time": time, "enabled": enabled}}


class AlarmPilotTests(unittest.TestCase):
    def setUp(self):
        self.task = "I am going on a vacation. Move my reading-time phone alarm to 25 minutes earlier and disable the rest."
        self.rows = {
            "alarm:8": row("Reading time", "00:10", True),
            "alarm:9": row("Gym", "06:00", True),
            "alarm:10": row("Call", "08:00", False),
        }

    def test_contract_and_remaining_actions(self):
        old = deepcopy(self.rows)
        targets, expected = contract(self.rows, self.task)
        self.assertEqual(targets, {"alarm:8"})
        self.assertEqual(self.rows, old)
        self.assertEqual(expected["alarm:10"], old["alarm:10"])
        self.assertEqual(expected["alarm:8"]["properties"]["time"], "23:45")
        choices = list(permitted(old, self.rows, expected, targets))
        self.assertEqual(
            choices,
            [(TOOL, {"alarm_id": 8, "time": "23:45"}), (TOOL, {"alarm_id": 9, "enabled": False})],
        )
        old["alarm:8"] = expected["alarm:8"]
        self.assertEqual(list(permitted(old, self.rows, expected, targets)), choices[1:])
        self.assertEqual(list(permitted(expected, self.rows, expected, targets)), [])

    def test_stale_and_unsupported(self):
        targets, expected = contract(self.rows, self.task)
        current = deepcopy(self.rows)
        current["alarm:8"]["properties"]["time"] = "00:11"
        self.assertEqual(
            list(permitted(current, self.rows, expected, targets)),
            [(TOOL, {"alarm_id": 9, "enabled": False})],
        )
        with self.assertRaises(ValueError):
            parse_task("Remove every alarm")
        with self.assertRaises(ValueError):
            contract(self.rows, self.task.replace("reading-time", "dinner"))

    def test_multiple_matches_and_day_boundary(self):
        self.rows["alarm:11"] = row("Reading Time", "22:45", False)
        targets, expected = contract(self.rows, self.task)
        self.assertEqual(targets, {"alarm:8", "alarm:11"})
        self.assertEqual(expected["alarm:11"]["properties"]["time"], "22:20")
        self.assertFalse(expected["alarm:11"]["properties"]["enabled"])
        self.assertEqual(shifted("23:30", 60), "00:30")


class TrainingCasesTests(unittest.TestCase):
    def test_discovery_uses_only_supported_public_training_tasks(self):
        import json
        import tempfile
        from pathlib import Path

        from examples.appworld_alarm_pilot import training_cases

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            split = root / "data/datasets/train.txt"
            split.parent.mkdir(parents=True)
            for i in range(5):
                spec = root / "data/tasks" / f"fixture_{i}" / "specs.json"
                spec.parent.mkdir(parents=True)
                instruction = f"I am going on a vacation. Move my reading phone alarm to {10 + i} minutes earlier and disable the rest."
                if i == 0:
                    instruction = "Open my calendar."
                spec.write_text(json.dumps({"instruction": instruction}))
            split.write_text("fixture_2\nfixture_0\nfixture_1\nfixture_3\n")
            self.assertEqual(training_cases(root), ["fixture_1", "fixture_2", "fixture_3"])
            split.write_text("fixture_1\nfixture_2\n")
            with self.assertRaises(ValueError):
                training_cases(root)
