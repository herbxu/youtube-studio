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
from youtube_studio.rsi_contract import PREVIEW_CHECKS, QUESTIONS, STAGES
from youtube_studio.cut_review import FILES, deliver, stage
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
        spec = next(s for s in read(root / "plan.json")["contract"]["stages"] if s["id"] == stage_id)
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
        obs = form["observations"]
        if stage_id == "script":
            self.attach_preproduction(form)
        if stage_id == "brief":
            obs["expected"]["responses"] = {q: f"模拟预期 {q}" for q in QUESTIONS}
        if stage_id == "layout":
            obs["rough_cut"]["responses"] = {q: {"locator": "00:20", "answer": q, "correct": True} for q in PREVIEW_CHECKS}
        if stage_id == "review":
            self.attach_candidate(form)
        if stage_id == "delivery":
            receipt = self.folder / "delivery.json"
            if not receipt.exists():
                result = deliver(self.folder, self.base / "backup")
                self.assertEqual(result["status"], "delivered", result)
            form["artifacts"]["delivery_receipt"] = {"path": str(receipt), "sha256": file_hash(receipt)}
        return form

    def attach_preproduction(self, form):
        from youtube_studio.preproduction import template
        data = template()
        data["script_sha256"] = form["artifacts"]["script"]["sha256"]
        data["decision"] = {key: "synthetic evidence only" for key in data["decision"]}
        data["decision_supported"] = True
        for key in ("voice_profile", "style_spec"):
            data[key] = self.ref(self.root / "fixture" / key, "fixture " + key)
        for key, row in data["trials"].items():
            row.update(media=self.ref(self.root / "fixture" / key, "synthetic media " + key),
                       start=0, end=30, reviewer="fixture only", kind="human", method="synthetic test",
                       observation="fixture", first_confusion="none in fixture", passed=True)
        form["artifacts"]["script_review"] = self.ref(Path(form["artifacts"]["script_review"]["path"]),
                                                     json.dumps({"preproduction": data}))

    def test_early_trials_cannot_be_replaced_by_pass_counts(self):
        self.through("structure")
        form = self.form("script")
        path = Path(form["artifacts"]["script_review"]["path"])
        doc = read(path)
        doc["preproduction"]["trials"]["voice"]["kind"] = "model_av"
        write(path, doc)
        form["artifacts"]["script_review"]["sha256"] = file_hash(path)
        result = self.submit(form)
        self.assertEqual(result["stages"]["script"]["measurements"]["trials"]["status"], "pending")
        with self.assertRaises(StudioError):
            admit(self.root, "voice")
        from youtube_studio.portable import produce
        script = self.base / "current.md"
        script.write_bytes(Path(form["artifacts"]["script"]["path"]).read_bytes())
        with patch("youtube_studio.portable.prepare") as prepare:
            with self.assertRaisesRegex(StudioError, "整体验收未通过"):
                produce(script, None, self.base / "not-produced", workflow=self.root)
            prepare.assert_not_called()

    def test_trial_media_change_invalidates_script_gate(self):
        self.through("script")
        (self.root / "fixture" / "comparison").write_text("changed")
        self.assertEqual(assess(self.root, "voice")["stages"]["script"]["status"], "stale")

    def test_v2_contract_still_loads_without_new_trial_requirements(self):
        path = self.root / "plan.json"
        plan = read(path)
        plan["contract"]["version"] = "rsi-acceptance/2"
        for stage in plan["contract"]["stages"]:
            stage["metrics"] = [m for m in stage["metrics"] if m["id"] not in ("decision", "trials")]
        plan.pop("duration")
        write(path, plan)
        self.assertEqual(assess(self.root)["contract_version"], "rsi-acceptance/2")
        for stage in ("brief", "research", "structure", "script"):
            form = self.form(stage)
            form["observations"].pop("decision", None)
            form["observations"].pop("trials", None)
            self.submit(form)
        self.assertEqual(assess(self.root, "voice")["status"], "passed")

    def test_trial_failure_requires_media_revision_not_only_new_report(self):
        self.through("structure")
        form = self.form("script")
        path = Path(form["artifacts"]["script_review"]["path"])
        doc = read(path)
        doc["preproduction"]["trials"]["comparison"]["passed"] = False
        write(path, doc)
        form["artifacts"]["script_review"]["sha256"] = file_hash(path)
        self.assertEqual(self.submit(form)["stages"]["script"]["status"], "failed")
        doc["preproduction"]["trials"]["comparison"]["passed"] = True
        write(path, doc)
        form["artifacts"]["script_review"]["sha256"] = file_hash(path)
        form["repairs"]["metric:trials"] = dict(cause="fixture", change="changed report only",
                                                retest="审稿原记录", source="script_review")
        self.assertEqual(self.submit(form)["stages"]["script"]["status"], "failed")
        doc["preproduction"]["trials"]["opening"]["media"] = self.ref(self.root / "fixture" / "opening", "unrelated new opening")
        write(path, doc)
        form["artifacts"]["script_review"]["sha256"] = file_hash(path)
        self.assertEqual(self.submit(form)["stages"]["script"]["status"], "failed")
        media = self.root / "fixture" / "comparison"
        doc["preproduction"]["trials"]["comparison"]["media"] = self.ref(media, "corrected synthetic media")
        write(path, doc)
        form["artifacts"]["script_review"]["sha256"] = file_hash(path)
        self.assertEqual(self.submit(form)["stages"]["script"]["status"], "passed")

    def test_duration_is_episode_specific_and_frozen(self):
        path = self.root / "plan.json"
        plan = read(path)
        plan["duration"] = {"range": [800, 1000], "reason": "作者指定约15分钟"}
        write(path, plan)
        self.through("research")
        form = self.form("structure")
        form["observations"]["estimated_duration"]["value"] = 900
        self.assertEqual(self.submit(form)["stages"]["structure"]["status"], "passed")
        plan["duration"]["range"] = [500, 700]
        write(path, plan)
        with self.assertRaises(StudioError):
            assess(self.root)

    def test_optional_suggestion_does_not_block_or_erase_prior_error(self):
        form = self.form("brief")
        issue = dict(id="style", locator="opening", problem="try alternative", source="brief",
                     criterion="compare", kind="optimization", hypothesis="clearer", benefit="clarity",
                     tradeoff="time", comparison="blind comparison")
        form["findings"] = [issue]
        self.assertEqual(self.submit(form)["stages"]["brief"]["status"], "passed")
        issue["kind"] = "comprehension"
        self.assertEqual(self.submit(form)["stages"]["brief"]["status"], "failed")
        issue["kind"] = "optimization"
        self.assertEqual(self.submit(form)["stages"]["brief"]["status"], "failed")

    def attach_candidate(self, form):
        fixture = self.root / "fixture"
        bundle = self.base / "bundle"
        bundle.mkdir(exist_ok=True)
        sources = {"正片.mp4": "export-movie", "封面.jpg": "layout-cover", "中文字幕.zh-Hans.srt": "captions-captions"}
        for name in FILES:
            (bundle / name).write_bytes((fixture / sources[name]).read_bytes() if name in sources else name.encode())
        qa = {"duration": 600, "machine_checks": "passed",
              "editorial": {"status": "passed", "script_sha256": file_hash(fixture / "script-script")},
              "inventory": {"schema": 2, "pending": [], "checks": {}, "shots": ["fixture"]},
              "movie_sha256": file_hash(bundle / "正片.mp4")}
        candidate = stage(self.base / "cuts", bundle, self.base / "upload/模拟选题", [], qa, "fixture", self.root)
        self.folder = Path(candidate["round"])
        log = read(self.folder / "review.json")
        for goal in log["goals"].values():
            goal.update(status="passed", observation="fixture")
        for role in ("continuous_viewing", "listening"):
            log[role].update(status="passed", start=0, end=600, speed=1, observation="fixture")
        for row in log["quantified"]["desktop"].values():
            row.update(shots=["fixture"], cover_lines=1, opening_title_lines=1,
                       obstructions=0, overflows=0, production_labels=0, observation="fixture")
        for q, row in log["quantified"]["recall"].items():
            row.update(answer=f"模拟实际回答 {q}", correct=True)
        write(self.folder / "review.json", log)
        for key, path in (("review_log", self.folder / "review.json"), ("package", self.folder / "candidate.json"),
                          ("movie", bundle / "正片.mp4"), ("cover", bundle / "封面.jpg")):
            form["artifacts"][key] = {"path": str(path), "sha256": file_hash(path)}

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
        files = read(form["artifacts"]["package"]["path"])["files"]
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
        self.assertEqual(after["first_pass"]["passed"], 4)

    def test_missing_expected_and_unheard_preview_cannot_pass_by_count(self):
        brief = self.form("brief")
        brief["observations"]["expected"]["responses"].pop(QUESTIONS[0])
        self.assertEqual(self.submit(brief)["stages"]["brief"]["status"], "pending")
        self.through("assets")
        form = self.form("layout")
        responses = form["observations"]["rough_cut"]["responses"]
        responses[PREVIEW_CHECKS[-1]]["answer"] = " "
        self.assertEqual(self.submit(form)["stages"]["layout"]["status"], "pending")
        responses[PREVIEW_CHECKS[-1]].update(answer="把集团支出当成单产品成本", correct=False)
        self.assertIn("metric:rough_cut", self.submit(form)["stages"]["layout"]["issues"])

    def test_final_recall_and_listening_are_read_from_cut(self):
        self.through("export")
        form = self.form("review")
        path = self.folder / "review.json"
        log = read(path)
        log["quantified"]["recall"][QUESTIONS[1]]["answer"] = ""
        log["listening"]["end"] = 30
        write(path, log)
        form["artifacts"]["review_log"]["sha256"] = file_hash(path)
        result = self.submit(form)["stages"]["review"]
        for key in ("recall", "viewing", "open"):
            self.assertEqual(result["measurements"][key]["status"], "pending")
        log["listening"]["end"] = 600
        log["quantified"]["recall"][QUESTIONS[1]].update(answer="把算例当披露", correct=False)
        write(path, log)
        form["artifacts"]["review_log"]["sha256"] = file_hash(path)
        result = self.submit(form)["stages"]["review"]
        self.assertEqual(result["measurements"]["recall"]["value"], 2)
        self.assertEqual(result["observations"]["recall"]["responses"], log["quantified"]["recall"])
        self.assertIn("metric:recall", result["issues"])

    def test_wrong_recall_requires_a_revised_movie_and_new_review(self):
        self.through("export")
        first = self.form("review")
        previous_round = self.folder
        path = self.folder / "review.json"
        log = read(path)
        log["quantified"]["recall"][QUESTIONS[1]].update(answer="认错付款人", correct=False)
        write(path, log)
        first["artifacts"]["review_log"]["sha256"] = file_hash(path)
        self.assertEqual(self.submit(first)["stages"]["review"]["status"], "failed")

        second = self.form("review")
        for issue in ("metric:recall", "metric:open"):
            second["repairs"][issue] = {"cause": "比较段付款人混淆", "change": "重剪比较段",
                                        "source": "movie", "retest": "审片表"}
        self.assertEqual(self.folder, previous_round)
        self.assertIn("metric:recall", self.submit(second)["stages"]["review"]["issues"])
        exported = self.form("export")
        movie = Path(exported["artifacts"]["movie"]["path"])
        exported["artifacts"]["movie"] = self.ref(movie, "revised simulated cut with payer identified")
        self.submit(exported)
        revised = self.form("review")
        revised["repairs"] = second["repairs"]
        self.assertNotEqual(self.folder, previous_round)
        self.assertEqual(self.submit(revised)["status"], "passed")
        self.submit(self.form("delivery"))
        self.submit(self.form("learning"))
        self.assertEqual(assess(self.root, "closed")["status"], "passed")

    def test_swapped_srt_is_rejected_then_original_can_release(self):
        self.through("export")
        form = self.form("review")
        path = self.folder / "files/中文字幕.zh-Hans.srt"
        original = path.read_bytes()
        path.write_bytes(b"captions from another cut")
        with self.assertRaisesRegex(StudioError, "中文字幕"):
            self.submit(form)
        self.assertEqual(assess(self.root)["next"], "review")
        path.write_bytes(original)
        self.assertEqual(self.submit(form)["status"], "passed")
        pointer = self.folder.parent / "current.json"
        write(pointer, {"round": "round-002"})
        self.assertEqual(assess(self.root)["stages"]["review"]["status"], "stale")

    def test_changed_voice_invalidates_sound_picture_and_subtitles(self):
        self.through("review")
        voice = self.form("voice")
        path = Path(voice["artifacts"]["voice"]["path"])
        voice["artifacts"]["voice"] = self.ref(path, "modified simulated voice")
        report = assess(self.root)
        self.assertEqual(report["next"], "voice")
        self.assertEqual(report["stages"]["captions"]["status"], "blocked")
        self.submit(voice)
        for stage_id in ("layout", "mix"):
            self.assertEqual(assess(self.root)["stages"][stage_id]["status"], "stale")
        for stage_id in ("layout", "mix", "captions", "export", "review"):
            self.submit(self.form(stage_id))
        self.assertEqual(assess(self.root)["status"], "passed")

    def test_wrong_backup_blocks_delivery_and_later_changes_reopen_it(self):
        self.through("review")
        form = self.form("delivery")
        backup = Path(read(form["artifacts"]["delivery_receipt"]["path"])["backup"])
        srt = backup / "中文字幕.zh-Hans.srt"
        original = srt.read_bytes()
        srt.write_text("different backup")
        with self.assertRaisesRegex(StudioError, "独立备份"):
            self.submit(form)
        self.assertEqual(assess(self.root, "delivery")["next"], "delivery")
        srt.write_bytes(original)
        self.submit(form)
        self.submit(self.form("learning"))
        self.assertEqual(assess(self.root, "closed")["status"], "passed")
        (backup / "old-notes.txt").write_text("unexpected")
        self.assertEqual(assess(self.root, "closed")["next"], "delivery")
        (backup / "old-notes.txt").unlink()
        srt.write_text("modified after delivery")
        self.assertEqual(assess(self.root, "closed")["stages"]["delivery"]["status"], "stale")

    def test_new_production_requires_workflow_and_legacy_keeps_original_version(self):
        from youtube_studio.cut_review import production_workflow, register_cut
        from youtube_studio.rsi import cycle
        from youtube_studio.portable import produce
        script = self.base / "script.md"
        script.write_text("offline fixture")
        dest = self.base / "formal"
        calls = [lambda: produce(script, None, dest), lambda: register_cut(self.base, dest, []),
                 lambda: cycle(script, None, self.base, dest, self.base / "av.json")]
        for call in calls:
            with self.assertRaisesRegex(StudioError, "--workflow"):
                call()
        self.assertIsNone(production_workflow(dest, None, technical_preview=True))
        plan = read(self.root / "plan.json")
        plan["contract"]["version"] = "rsi-acceptance/1"
        for s in plan["contract"]["stages"]:
            s["metrics"] = [m for m in s["metrics"] if m["id"] not in ("expected", "rough_cut", "decision", "trials")]
            s["artifacts"] = [a for a in s["artifacts"] if a not in ("opening_preview", "comparison_preview")]
        write(self.root / "plan.json", plan)
        self.assertEqual(assess(self.root)["contract_version"], "rsi-acceptance/1")
        plan["contract"]["stages"][0]["metrics"][0]["target"] = 0
        write(self.root / "plan.json", plan)
        with self.assertRaisesRegex(StudioError, "契约不同"):
            assess(self.root)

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
