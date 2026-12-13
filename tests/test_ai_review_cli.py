"""Unified review entry retains evidence gates and existing project history."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


class AIReviewCLITests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "review"

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "youtube_studio", *map(str, args)],
            capture_output=True, text=True, timeout=30,
        )

    def initialize(self, command="ai-review"):
        args = [command]
        if command == "ai-review":
            args += ["--action", "init"]
        result = self.cli(*args, "--workflow", self.root, "--title", "isolated review fixture")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(json.loads(result.stdout)["status"], "initialized")

    def test_default_check_keeps_unobserved_work_pending_and_legacy_equivalent(self):
        self.initialize()
        before = {p.name: p.read_bytes() for p in self.root.glob("*.json")}
        current = self.cli("ai-review", "--workflow", self.root)
        legacy = self.cli("rsi-check", "--workflow", self.root)
        self.assertEqual(current.returncode, 3, current.stderr)
        self.assertEqual(legacy.returncode, 3, legacy.stderr)
        self.assertEqual(json.loads(current.stdout), json.loads(legacy.stdout))
        self.assertEqual(json.loads(current.stdout)["next"], "brief")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.glob("*.json")})
        self.assertFalse(list(self.root.rglob("*.mp4")))

    def test_existing_project_is_readable_and_reinitialization_cannot_overwrite_it(self):
        self.initialize("rsi-init")
        before = (self.root / "plan.json").read_bytes()
        result = self.cli("ai-review", "--action", "progress", "--workflow", self.root)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        retry = self.cli("ai-review", "--action", "init", "--workflow", self.root)
        self.assertEqual(retry.returncode, 2)
        self.assertEqual(json.loads(retry.stdout)["status"], "error")
        self.assertEqual(before, (self.root / "plan.json").read_bytes())

    def test_blank_observation_cannot_be_recorded_as_passed(self):
        self.initialize()
        ledger = self.root / "ledger.json"
        before = ledger.read_bytes()
        result = self.cli("ai-review", "--action", "record", "--workflow", self.root,
                          "--source", self.root / "forms" / "brief.json")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(json.loads(result.stdout)["status"], "error")
        self.assertEqual(before, ledger.read_bytes())

    def test_drive_without_checker_does_not_invent_observations(self):
        self.initialize()
        ledger = self.root / "ledger.json"
        before = ledger.read_bytes()
        result = self.cli("ai-review", "--action", "drive", "--workflow", self.root)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(json.loads(result.stdout)["status"], "error")
        self.assertEqual(before, ledger.read_bytes())

    def test_repair_without_contract_fails_with_public_command_and_no_output(self):
        destination = self.root / "repair"
        result = self.cli("ai-review", "--action", "repair", "--source", self.root / "missing.json",
                          "--destination", destination)
        self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["command"], "ai-review --action repair")
        self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main()
