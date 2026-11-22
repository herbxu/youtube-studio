"""Offline contract tests; synthetic files are never video acceptance evidence."""
import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from youtube_studio.core import StudioError, file_hash, read, write
from youtube_studio.rsi_contract import STAGES
from youtube_studio.rsi_workflow import (
    admit, assess, initialize, load, measure, metrics, record, rule_check, drive,
)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "workflow"
        initialize(self.root, "纯测试选题A")

    def ref(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return {"path": str(path), "sha256": file_hash(path)}

    def form(self, stage_id, root=None):
        root = root or self.root
        spec = next(s for s in STAGES if s["id"] == stage_id)
        form = read(root / "forms" / f"{stage_id}.json")
        form["reviewer"] = "synthetic-test-only"
        for name in form["artifacts"]:
            form["artifacts"][name] = self.ref(root / "fixture" / f"{stage_id}-{name}", f"{root.name}:{stage_id}:{name}")
        form["evidence"]["report"] = self.ref(root / "fixture" / f"{stage_id}-evidence", f"synthetic measurements {stage_id}")
        for m in spec["metrics"]:
            value = m["target"]
            if m["op"] == "range":
                value = sum(value) / 2
            elif m["op"].startswith("ratio"):
                value = {"hit": value * 100, "total": 100}
            form["observations"][m["id"]].update(value=value, locator="fixture only", note="synthetic observation", method_version="fixture/1")
        return form

    def submit(self, form, root=None):
        root = root or self.root
        path = root / "forms" / f'{form["stage"]}.json'
        write(path, form)
        return record(root, path)

    def through(self, stage_id):
        for s in STAGES:
            self.submit(self.form(s["id"]))
            if s["id"] == stage_id:
                break

    def repair(self, form, key, role):
        path = Path(form["artifacts"][role]["path"])
        form["artifacts"][role] = self.ref(path, path.read_text() + " corrected")
        proof = Path(form["evidence"]["report"]["path"])
        form["evidence"]["report"] = self.ref(proof, proof.read_text() + " retested current input")
        form["repairs"][key] = {"cause": "fixture cause", "change": "fixture corrected",
                                  "source": role, "retest": "report"}
        return form

    def test_blank_workflow_blocks_all_gates_and_production(self):
        report = assess(self.root)
        self.assertEqual(report["next"], "brief")
        self.assertEqual(report["stages"]["research"]["status"], "blocked")
        script = self.base / "script.md"
        script.write_text("# test\n\nfixture")
        from youtube_studio.portable import produce
        with patch("youtube_studio.portable.prepare") as prepare:
            with self.assertRaisesRegex(StudioError, "整体验收未通过"):
                produce(script, None, self.base / "delivery", workflow=self.root)
            prepare.assert_not_called()

    def test_upstream_required_and_same_observation_is_idempotent(self):
        with self.assertRaisesRegex(StudioError, "上游"):
            self.submit(self.form("research"))
        form = self.form("brief")
        self.assertTrue(self.submit(form)["recorded"])
        self.assertFalse(self.submit(form)["recorded"])
        self.assertEqual(len(load(self.root)[2]["events"]), 1)

    def test_status_flag_cannot_replace_measurement_or_evidence(self):
        form = self.form("brief")
        form["observations"]["question"] = {"status": "passed"}
        self.assertEqual(self.submit(form)["stages"]["brief"]["status"], "pending")
        form = self.form("brief")
        form["observations"]["question"]["evidence"] = []
        self.assertEqual(self.submit(form)["stages"]["brief"]["status"], "pending")

    def test_invalid_values_and_boundary_coverage(self):
        spec = next(m for s in STAGES if s["id"] == "captions" for m in s["metrics"] if m["id"] == "start")
        form = self.form("captions")
        obs = form["observations"]["start"]
        scopes = read(self.root / "plan.json")["scopes"]
        for value, expected in [({"hit": 95, "total": 100}, "passed"),
                                ({"hit": 94, "total": 100}, "failed"),
                                ({"hit": 0, "total": 0}, "pending"),
                                ({"hit": True, "total": 1}, "pending"),
                                ({"hit": 101, "total": 100}, "pending")]:
            obs["value"] = value
            self.assertEqual(measure(spec, obs, form["evidence"], scopes)["status"], expected)
        spec = STAGES[0]["metrics"][0]
        for bad in (True, float("nan"), float("inf"), -1, "1"):
            obs["value"] = bad
            self.assertEqual(measure(spec, obs, form["evidence"], scopes)["status"], "pending")

    def test_missing_or_replaced_evidence_invalidates_stage_and_descendants(self):
        self.through("script")
        self.assertEqual(assess(self.root, "voice")["status"], "passed")
        event = load(self.root)[2]["events"][1]
        Path(event["form"]["evidence"]["report"]["path"]).unlink()
        result = assess(self.root, "voice")
        self.assertEqual(result["stages"]["research"]["status"], "stale")
        self.assertEqual(result["stages"]["script"]["status"], "blocked")

    def test_new_upstream_record_requires_downstream_retest(self):
        self.through("script")
        form = read(self.root / "forms/brief.json")
        form["observations"]["question"]["note"] += " revised observation"
        self.submit(form)
        result = assess(self.root)
        self.assertEqual(result["stages"]["research"]["status"], "stale")
        self.assertEqual(result["stages"]["script"]["status"], "blocked")

    def test_failed_metric_requires_changed_source_and_fresh_retest(self):
        form = self.form("brief")
        form["observations"]["question"]["value"] = 2
        self.assertEqual(self.submit(form)["stages"]["brief"]["status"], "failed")
        form["observations"]["question"]["value"] = 1
        self.assertEqual(self.submit(form)["stages"]["brief"]["status"], "failed")
        self.repair(form, "metric:question", "brief")
        self.assertEqual(self.submit(form)["stages"]["brief"]["status"], "passed")

    def test_manual_finding_cannot_be_deleted_or_closed_without_new_evidence(self):
        form = self.form("brief")
        form["findings"] = [{"id": "clarity", "locator": "paragraph 1", "problem": "unclear",
                              "source": "brief", "criterion": "specific choice"}]
        self.submit(form)
        form["findings"] = []
        self.assertEqual(self.submit(form)["stages"]["brief"]["issues"], ["finding:clarity"])
        self.repair(form, "finding:clarity", "brief")
        self.assertEqual(self.submit(form)["stages"]["brief"]["status"], "passed")

    def test_contract_and_scope_frozen_after_first_observation(self):
        self.submit(self.form("brief"))
        plan = read(self.root / "plan.json")
        plan["scopes"]["concept"] = {"active": False, "reason": "changed scope"}
        write(self.root / "plan.json", plan)
        with self.assertRaisesRegex(StudioError, "目标或标准"):
            assess(self.root)

    def test_explicit_inapplicability_does_not_use_empty_denominator(self):
        plan = read(self.root / "plan.json")
        plan["scopes"]["feedback"] = {"active": False, "reason": "首个流程试验，未收到单片意见"}
        write(self.root / "plan.json", plan)
        form = self.form("brief")
        form["observations"]["feedback"]["value"] = None
        result = self.submit(form)["stages"]["brief"]
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["measurements"]["feedback"]["status"], "not_applicable")

    def test_history_tamper_and_wrong_hash_are_rejected(self):
        form = self.form("brief")
        bad = copy.deepcopy(form)
        bad["artifacts"]["brief"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(StudioError, "指纹"):
            self.submit(bad)
        self.submit(form)
        ledger = read(self.root / "ledger.json")
        ledger["events"][0]["measurements"]["question"]["status"] = "failed"
        write(self.root / "ledger.json", ledger)
        with self.assertRaisesRegex(StudioError, "历史"):
            assess(self.root)

    def test_release_precedes_backup_and_learning(self):
        self.through("review")
        self.assertEqual(assess(self.root, "release")["status"], "passed")
        self.assertEqual(assess(self.root, "delivery")["next"], "delivery")
        self.submit(self.form("delivery"))
        self.assertEqual(assess(self.root, "closed")["next"], "learning")
        self.submit(self.form("learning"))
        self.assertEqual(assess(self.root, "closed")["status"], "passed")

    def test_release_requires_exact_movie_and_six_file_package(self):
        self.through("export")
        form = self.form("review")
        from youtube_studio.cut_review import FILES
        files = {name: "0" * 64 for name in FILES}
        files["正片.mp4"] = form["artifacts"]["movie"]["sha256"]
        form["artifacts"]["package"] = self.ref(Path(form["artifacts"]["package"]["path"]), json.dumps({"files": files}))
        self.submit(form)
        admit(self.root, "release", files=files)
        files["封面.jpg"] = "1" * 64
        with self.assertRaisesRegex(StudioError, "六件套"):
            admit(self.root, "release", files=files)

    def test_rule_requires_old_failure_and_distinct_holdout(self):
        form = self.form("brief")
        form["observations"]["question"]["value"] = 2
        old = self.submit(form)["stages"]["brief"]["record"]
        form["observations"]["question"]["value"] = 1
        fixed = self.submit(self.repair(form, "metric:question", "brief"))["stages"]["brief"]["record"]
        other = self.base / "independent"
        initialize(other, "纯测试选题B")
        independent = self.submit(self.form("brief", other), other)["stages"]["brief"]["record"]
        proposal = {"id": "specific-choice", "hypothesis": "明确选择", "stage": "brief", "metric": "question", "method_version": "fixture/1",
                    "old": {"workflow": str(self.root), "record": old},
                    "fixed": {"workflow": str(self.root), "record": fixed},
                    "independent": {"workflow": str(other), "record": independent}}
        path = self.base / "rule.json"
        write(path, proposal)
        self.assertEqual(rule_check(self.root, path)["status"], "validated")
        proposal["independent"] = proposal["fixed"]
        write(path, proposal)
        self.assertEqual(rule_check(self.root, path)["status"], "candidate")

    def test_metrics_count_unexamined_in_denominator(self):
        before = metrics(self.root)
        self.assertEqual(before["first_pass"]["passed"], 0)
        self.submit(self.form("brief"))
        after = metrics(self.root)
        self.assertEqual(before["first_pass"]["total"], after["first_pass"]["total"])
        self.assertEqual(after["first_pass"]["passed"], 3)

    def test_cli_returns_nonzero_for_unfinished_and_does_not_render(self):
        p = subprocess.run([sys.executable, "-m", "youtube_studio", "rsi-check", "--workflow", str(self.root)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertEqual(json.loads(p.stdout)["next"], "brief")

    def test_autonomous_driver_requires_fresh_observations_not_exit_code(self):
        with patch("youtube_studio.rsi.invoke", return_value=0):
            with self.assertRaisesRegex(StudioError, "完整观察表"):
                drive(self.root, self.base / "fake-checker", gate="voice")
        forms = {s["id"]: self.form(s["id"]) for s in STAGES[:4]}
        def inspect(program, request, payload):
            write(payload["output"], forms[payload["stage"]])
            return 0
        with patch("youtube_studio.rsi.invoke", side_effect=inspect):
            result = drive(self.root, self.base / "fake-checker", gate="voice")
        self.assertEqual(result["status"], "passed")

    def test_autonomous_driver_stops_on_no_progress_and_budget(self):
        form = self.form("brief")
        form["observations"]["question"]["value"] = 2
        def no_fix(program, request, payload):
            if payload["action"] == "inspect":
                write(payload["output"], form)
            return 0
        with patch("youtube_studio.rsi.invoke", side_effect=no_fix):
            result = drive(self.root, self.base / "check", self.base / "repair", max_rounds=5)
        self.assertIn("没有进展", result["stop"])
        self.assertEqual(result["status"], "needs_work")
        self.assertEqual(len(load(self.root)[2]["events"]), 1)

    def test_autonomous_driver_repairs_and_retests(self):
        forms = {s["id"]: self.form(s["id"]) for s in STAGES[:4]}
        forms["brief"]["observations"]["question"]["value"] = 2
        actions = []
        def handler(program, request, payload):
            actions.append(payload["action"])
            form = forms[payload["stage"]]
            if payload["action"] == "repair":
                self.repair(form, "metric:question", "brief")
                form["observations"]["question"]["value"] = 1
            else:
                write(payload["output"], form)
            return 0
        with patch("youtube_studio.rsi.invoke", side_effect=handler):
            result = drive(self.root, self.base / "check", self.base / "repair", gate="voice")
        self.assertEqual(result["status"], "passed")
        self.assertEqual(actions[:3], ["inspect", "repair", "inspect"])


if __name__ == "__main__":
    unittest.main()
