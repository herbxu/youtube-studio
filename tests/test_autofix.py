import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image, ImageDraw

from youtube_studio.autofix import loop, propose
from youtube_studio.bundle_check import preflight
from youtube_studio.core import StudioError, file_hash, read, write
from youtube_studio.visual_audit import caption_measure, inspect

RENDERER = Path(__file__).parent / "fixtures/render_visual_faults.py"


class EncodedAutofix(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "layout.json"
        self.movie = self.root / "original.mp4"
        self.srt = self.root / "captions.srt"
        self.srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nCAPTION\n\n2\n00:00:02,000 --> 00:00:04,000\nCAPTION\n")
        (self.root / "voice.wav").write_bytes(b"protected cached voice")
        (self.root / "renderer.py").write_bytes(RENDERER.read_bytes())
        write(self.source, {"caption_x": 130, "hold_until": .3})
        self.spec = dict(schema="encoded-visual/v1", size=[320, 180], sample_step=.2,
            caption=dict(roi=[0, 140, 280, 35], foreground=[20,20,20], colour_tolerance=60,
                         center_tolerance=3, min_pixels=20, logo_box=[290,147,22,17], min_logo_gap=8,
                         repair=dict(pointer="/caption_x", limits=[80,240])),
            evidence=[dict(id="compare", start=.4, end=1.5, roi=[20,40,280,90], background=[245,247,250],
                           colour_distance=40, min_fraction=.02, max_blank_seconds=.4,
                           repair=dict(pointer="/hold_until", operation="retain_until", value=1.5,
                                       limits=[0,1.5], reason="retain already established evidence until new object"))])
        self.plan = dict(schema="rsi-autofix/v1", source="layout.json", movie="original.mp4", captions="captions.srt",
                         inputs=["renderer.py"], protected=["voice.wav"], audit=self.spec,
                         render=dict(offline=True, timeout=30, argv=[sys.executable, "renderer.py", "{source}", "{output}"]))
        self.config = self.root / "autofix.json"
        write(self.config, self.plan)
        subprocess.run([sys.executable, str(RENDERER), str(self.source), str(self.movie)], check=True)

    def test_real_mp4_faults_repair_render_and_retest_without_touching_originals(self):
        original = {p.name:file_hash(p) for p in (self.source, self.movie, self.root / "voice.wav")}
        result = loop(self.config, self.root / "runs", max_rounds=3)
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["machine_status"], "passed")
        self.assertFalse(result["released"])
        self.assertEqual(result["rounds"], 2)
        ledger = read(result["ledger"])
        self.assertIn("caption_center:0", ledger["rounds"][0]["issue_ids"])
        self.assertIn("evidence_blank:compare", ledger["rounds"][0]["issue_ids"])
        self.assertEqual(ledger["repairs"][0]["status"], "retested")
        self.assertNotEqual(ledger["rounds"][0]["movie_sha256"], ledger["rounds"][1]["movie_sha256"])
        self.assertTrue(list(Path(result["run"]).glob("inspection-*/frames/*.png")))
        self.assertEqual({p.name:file_hash(p) for p in (self.source, self.movie, self.root / "voice.wav")}, original)
        with patch("youtube_studio.autofix.render", side_effect=AssertionError("must reuse complete run")):
            again = loop(self.config, self.root / "runs")
        self.assertEqual(again["run"], result["run"])
        Path(result["movie"]).write_bytes(b"changed")
        with self.assertRaisesRegex(StudioError, "证据被修改"):
            loop(self.config, self.root / "runs")

    def test_budget_resume_does_not_repeat_completed_inspection(self):
        first = loop(self.config, self.root / "runs", max_rounds=1)
        self.assertEqual(first["status"], "budget_exhausted")
        self.assertEqual(first["rounds"], 1)
        second = loop(self.config, self.root / "runs", max_rounds=2)
        self.assertEqual(second["status"], "needs_review")
        self.assertEqual(second["rounds"], 2)

    def test_resumption_rejects_modified_report(self):
        first = loop(self.config, self.root / "runs", max_rounds=1)
        report = Path(read(first["ledger"])["rounds"][0]["report"])
        report.write_text("{}")
        with self.assertRaisesRegex(StudioError, "证据被修改"):
            loop(self.config, self.root / "runs")

    def test_resumption_rejects_modified_screenshot(self):
        first = loop(self.config, self.root / "runs", max_rounds=1)
        report = read(read(first["ledger"])["rounds"][0]["report"])
        Path(next(iter(report["screenshot_sha256"]))).write_bytes(b"changed frame")
        with self.assertRaisesRegex(StudioError, "实帧截图被修改"):
            loop(self.config, self.root / "runs")

    def test_normal_movie_needs_no_repair(self):
        write(self.source, {"caption_x": 160, "hold_until": 1.5})
        subprocess.run([sys.executable, str(RENDERER), str(self.source), str(self.movie)], check=True)
        result = loop(self.config, self.root / "runs")
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["repairs"], 0)
        self.assertEqual(result["rounds"], 1)

    def test_exit_zero_is_not_a_repair_and_repetition_stops(self):
        self.plan["render"]["argv"] += ["--mode", "ignore"]
        write(self.config, self.plan)
        result = loop(self.config, self.root / "runs")
        self.assertEqual(result["status"], "no_progress")
        self.assertEqual(result["rounds"], 2)

    def test_regression_rejects_candidate_and_keeps_prior(self):
        self.plan["render"]["argv"] += ["--mode", "regress"]
        write(self.config, self.plan)
        result = loop(self.config, self.root / "runs")
        self.assertEqual(result["status"], "regression")
        self.assertEqual(Path(result["movie"]), self.movie.resolve())
        self.assertTrue(read(result["ledger"])["rejected_candidate"])

    def test_failure_and_timeout_do_not_overwrite_source_or_movie(self):
        original = file_hash(self.source), file_hash(self.movie)
        for mode in ("fail", "timeout"):
            self.plan["render"]["argv"] = [sys.executable, "renderer.py", "{source}", "{output}", "--mode", mode]
            self.plan["render"]["timeout"] = .2 if mode == "timeout" else 30
            write(self.config, self.plan)
            result = loop(self.config, self.root / "runs")
            self.assertEqual(result["status"], "render_error")
            self.assertEqual((file_hash(self.source), file_hash(self.movie)), original)

    def test_missing_binding_is_an_actionable_failure_not_a_pass(self):
        self.plan["audit"]["caption"].pop("repair")
        self.plan["audit"]["evidence"][0].pop("repair")
        write(self.config, self.plan)
        result = loop(self.config, self.root / "runs")
        self.assertEqual(result["status"], "unrepairable")
        self.assertTrue(result["pending"])

    def test_wrong_dimensions_out_of_range_and_srt_overrun_reject(self):
        spec = copy.deepcopy(self.spec)
        spec["size"] = [640,360]
        with self.assertRaisesRegex(StudioError, "画幅"):
            inspect(self.movie, self.srt, spec, self.root / "bad")
        self.srt.write_text("1\n00:00:00,000 --> 00:00:05,000\nCAPTION\n")
        with self.assertRaisesRegex(StudioError, "超出"):
            inspect(self.movie, self.srt, self.spec, self.root / "bad2")

    def test_protected_input_mutation_stops_loop(self):
        def mutate(*args):
            (self.root / "voice.wav").write_bytes(b"changed externally")
            return 0
        with patch("youtube_studio.autofix.render", side_effect=mutate):
            result = loop(self.config, self.root / "runs")
        self.assertEqual(result["status"], "render_error")
        self.assertIn("保护输入", result["reason"])

    def test_cli_failures_are_machine_readable(self):
        for command, args in [("rsi-auto", ["--source", str(self.config)]),
                              ("rsi", ["--script", str(self.source), "--source", str(self.root),
                                       "--destination", str(self.root / "formal"), "--av-manifest", str(self.config)])]:
            p = subprocess.run([sys.executable, "-m", "youtube_studio", command, *args], capture_output=True, text=True)
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertEqual(json.loads(p.stdout)["status"], "error")


class IndependentPixelChecks(unittest.TestCase):
    def test_center_is_frame_center_not_roi_center_and_logo_overlap_detected(self):
        im = Image.new("RGB", (320,180), "white")
        ImageDraw.Draw(im).rectangle((90,145,170,165), fill="black")
        spec = dict(roi=[0,140,280,35], foreground=[0,0,0], colour_tolerance=10,
                    min_pixels=10, logo_box=[160,140,30,30])
        m = caption_measure(im, spec)
        self.assertEqual(m["offset"], -30)
        self.assertLess(m["logo_gap"], 0)

    def test_no_srt_placeholder_or_auto_delete_in_preflight(self):
        with TemporaryDirectory() as d:
            p = Path(d)
            (p / "正片.mp4").write_bytes(b"movie")
            (p / "private.txt").write_text("private")
            result = preflight(p)
            self.assertEqual(result["status"], "failed")
            self.assertIn("package:中文字幕.zh-Hans.srt", [r["id"] for r in result["issues"]])
            self.assertTrue((p / "private.txt").exists())


if __name__ == "__main__":
    unittest.main()
