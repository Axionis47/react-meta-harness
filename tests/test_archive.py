"""Exercise the real archive, selection gates and audit with explicit fixture providers."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from repair_runtime.metaharness import MetaHarness
from repair_runtime.store import Archive
from scripts.verify_operators import operators
from tests.test_operators import CASES, FLAGS, World, fake_review


class ArchiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_reopen_and_verify_a_sealed_comparison(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trial"
            archive = Archive(path, create=True)
            try:
                host = MetaHarness(archive, "flags", FLAGS, trial_factory=World().fresh, **CASES)
                with patch(
                    "scripts.check_models.gemini_request", side_effect=fake_review("split", [])
                ):
                    decision = await host.optimize()
                self.assertEqual(decision["status"], "ACCEPTED")
                await host.benchmark()
                sealed = host.status()
            finally:
                archive.close()

            archive = Archive(path)
            try:
                reopened = MetaHarness(
                    archive, "flags", FLAGS, trial_factory=World().fresh, **CASES
                )
                self.assertEqual(reopened.status(), sealed)
                self.assertEqual((await reopened.optimize())["status"], "SEALED")
                result = operators(path)
                self.assertTrue(result["audit"]["complete"])
                self.assertEqual(result["trials"][0]["status"], "ACCEPTED")
                with archive.db:
                    archive.db.execute("UPDATE events SET type='MODIFIED' WHERE seq=1")
                with self.assertRaisesRegex(ValueError, "integrity"):
                    operators(path)
            finally:
                archive.close()
