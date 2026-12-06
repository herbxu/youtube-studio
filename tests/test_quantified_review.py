import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from youtube_studio.caption_review import caption_result
from youtube_studio.core import StudioError, write
from youtube_studio.episode_checks import manual_status, review_form, voice_receipt
from youtube_studio.research_review import calculated, research_issues
from youtube_studio.rsi_metrics import benchmark


class QuantifiedReview(unittest.TestCase):
    def test_legacy_voice_receipt_must_belong_to_the_same_request(self):
        with TemporaryDirectory() as directory:
            raw = Path(directory) / "pending.response.json"
            short = Path(directory) / "pending.receipt.json"
            write(raw, {"fingerprint":"content", "response":{"request_id":"first"}})
            write(short, {"request_id":"other", "audio_sha256":"wav"})
            self.assertFalse(voice_receipt(short))
            write(short, {"request_id":"first", "audio_sha256":"wav"})
            self.assertEqual(voice_receipt(raw), voice_receipt(short))
            self.assertEqual(voice_receipt(raw)["audio_sha256"], "wav")

    def test_percentile_and_critical_thresholds_include_boundary(self):
        cues=[{"start":i+.4, "end":i+.8, "text":str(i)} for i in range(20)]
        spoken=[{"start":i+.2, "critical":i==0,"text":str(i)} for i in range(20)]
        frames=[c["start"] for c in cues]
        frames[0]=.5
        self.assertEqual(caption_result(cues,spoken,frames,21)["status"],"passed")
        frames[0]=.501
        self.assertEqual(caption_result(cues,spoken,frames,21)["status"],"failed")
        frames[0]=.5
        frames[1]=1.401
        self.assertEqual(caption_result(cues,spoken,frames,21)["within_200ms"],18)

    def test_missing_glyph_and_srt_overlap_each_fail(self):
        cues=[dict(start=.3,end=1.4,text="甲"),dict(start=1.2,end=2,text="乙")]
        audio=[dict(start=c["start"],text=c["text"],critical=False) for c in cues]
        result=caption_result(cues,audio,[None,1.2],2)
        self.assertEqual(result["status"],"failed")
        self.assertEqual((result["matching"],result["valid_time"]),(1,1))

    def test_research_rejects_future_information_and_miscalculation(self):
        p=["按十元买。","查财报再决定。"]
        f=dict(id="per",object="公司",period="去年",unit="元",kind="推导",value="2.01",
               quote="按十元买",formula="10/5",available="2026-10-01",source="财报")
        b=dict(choice=p[0],decisive_evidence="现金",closing_question=p[1],opening_quote=p[0],
               opening_estimate_seconds=10,decision_date="2025-04-25",historical_decision_quote=p[1],
               next_disclosure=dict(material="报表",metric="现金",trigger="价格"),feedback=[],figures=[f],
               claims=[dict(quote=p[0],evidence_quote=p[1],source="报表",figures=["per"])])
        self.assertTrue(research_issues(b,p))
        f["value"]="2.00"
        self.assertTrue(research_issues(b,p))
        f["available"]="2025-04-24"
        self.assertFalse(research_issues(b,p))
        f["published_at"] = "2025-04-24"
        f["retrieved_at"] = "2026-12-06"
        self.assertFalse(research_issues(b,p))
        f["available"] = f["retrieved_at"]
        self.assertTrue(research_issues(b,p))
        f.pop("available")
        self.assertFalse(research_issues(b,p))
        f["retrieved_at"] = "2024-01-01"
        self.assertTrue(research_issues(b,p))
        f["retrieved_at"] = "2026-12-06"
        b["opening_estimate_seconds"]=30.01
        self.assertTrue(research_issues(b,p))
        with self.assertRaises(ValueError):
            calculated("round(10/5)")

    def test_missing_observation_and_missing_shot_do_not_pass(self):
        contract={"shots":["a","b"], "pronunciations":["8.10"], "joins":[], "feedback":[]}
        form=review_form(contract)
        for row in form["desktop"].values():
            row.update(shots=["a"],observation="抽帧",obstructions=0,overflows=0,production_labels=0,
                       cover_lines=1,opening_title_lines=1)
        form["pronunciations"]["8.10"]={"observation":"读错小数","errors":1}
        todo,fail=manual_status(contract,form)
        self.assertIn("1280x720 全镜及两处封面",todo)
        self.assertIn("读音 8.10",fail)
        self.assertIn("哪条证据最关键",todo)

    def test_duplicate_movie_cannot_validate_a_rule(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            path=root/"cases.json"
            cases={role:{"topic":topic,"bundle":role,"manifest":"m"} for role,topic in
                   (("old","a"),("fixed","a"),("independent","b"))}
            write(path,dict(rules=["chapter_audio"],**cases))
            def inspect(bundle,manifest):
                return {"movie_sha256":"one" if bundle.name=="old" else "two",
                        "chapter_audio":[{"passed":bundle.name!="old"}]}
            with patch("youtube_studio.rsi_metrics.inspect_av",inspect), self.assertRaises(StudioError):
                benchmark(path)
