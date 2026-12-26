"""Offline fixtures only. No synthetic observations enter the channel workflow."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from youtube_studio.core import read, write, StudioError, file_hash
from youtube_studio.assembly import check_pitch
from youtube_studio.first_listener import compare_reads, comparison_report
from youtube_studio.rsi_contract import APPROACHES, previous_contract, questions_for, QUESTIONS
from youtube_studio.rsi_evidence import collect
from youtube_studio.rsi_metrics import publication_followup
from youtube_studio.rsi_workflow import initialize, load, before_trial, metrics
from youtube_studio.script_review import template, assess, review_path
from youtube_studio.portable import narration
from youtube_studio.episode_checks import review_form


class ResearchEditing(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        initialize(self.root, "研究", production=True, approach="公司研究")
        self.old = self.root/"old.md"
        self.old.write_text("# 旧题\n\n假如有个朋友。")
        self.new = self.root/"new.md"
        self.new.write_text("# 新题\n\n还有多少？\n\n收入上升。\n\n利润受益了吗？\n\n成本未知。")
        self.ps = narration(self.new)[1]
        self.doc = template(self.new,self.ps)
        for item in self.doc["criteria"].values():
            item.update(status="passed", quote="成本未知",evidence="报表未单列")
        for row in self.doc["paragraphs"]:
            row["contribution"]="示例段落"
        self.doc["story"][0].update(action="移动",rights="自制图",source_ids=["x"])
        self.b = self.doc["brief"]
        self.b.update(choice="问题",decisive_evidence="原件",closing_question="未知",
                      opening_quote="还有多少",as_of="2026-12-20",no_decision_numbers_reason="定性",
                      sources={"x":dict(kind="原件",title="报告",locator="第一行",limit="合并",
                                        reference="test.pdf",published_at="2026-11-20")},
                      claims=[dict(kind=k,quote=q,evidence_quote="收入上升",source_ids=["x"])
                              for k,q in zip(["事实","反解释","未知"],self.ps[1:])])

    def result(self):
        write(review_path(self.new),self.doc)
        return assess(self.new,self.ps)["status"]

    def test_evidence_can_precede_claim_but_must_be_real(self):
        self.assertEqual(self.result(),"passed")
        for kind in ("管理层","算例"):
            self.b["sources"]["x"]["kind"]=kind
            self.assertEqual(self.result(),"needs_repair")
        self.b["sources"]["x"].update(kind="原件",published_at="2027-01-01")
        self.assertEqual(self.result(),"needs_repair")

    def test_incomplete_and_hindsight(self):
        self.b.update(decision_date="2026-10-01",historical_decision_quote="成本未知")
        self.assertEqual(self.result(),"needs_repair")
        self.b.pop("decision_date")
        self.doc["criteria"]["gain"]["status"]="pending"
        self.assertEqual(self.result(),"needs_repair")
        self.doc["criteria"]["gain"]["status"]="passed"
        self.doc["story"][0]["source_ids"]=["nonexistent"]
        self.assertEqual(self.result(),"needs_repair")

    def test_prior_view_requires_revisit(self):
        self.b["sources"]["y"]=dict(self.b["sources"]["x"],kind="作者原文")
        self.b["claims"][0].update(kind="作者旧判断",source_ids=["y"])
        self.assertEqual(self.result(),"needs_repair")
        self.b["claims"][0]["revisit"]="收入增长，未重估"
        self.assertEqual(self.result(),"passed")

    def test_pitch_and_early_voice(self):
        pitch=read(self.root/"forms/brief.json")["pitch"]
        for action in ("pending","defer","reframe","drop","proceed"):
            with self.assertRaises(StudioError):
                check_pitch(dict(pitch,decision=action),research=True)
        self.assertEqual(self.result(),"passed")
        with self.assertRaises(StudioError):
            before_trial(self.root,self.new,review_path(self.new))

    def test_questions_round_trip_and_previous_version(self):
        _,plan,_=load(self.root)
        form=read(self.root/"forms/brief.json")
        questions=questions_for(plan)
        self.assertEqual(questions,APPROACHES["公司研究"])
        self.assertEqual(set(review_form({"questions":questions})["recall"]),set(questions))
        row=form["observations"]["expected"]
        row["responses"]=dict.fromkeys(QUESTIONS,"旧答案")
        collect("brief",form,{},self.root,"",questions)
        self.assertIsNone(row["value"])
        row["responses"]=dict.fromkeys(questions,"原话")
        collect("brief",form,{},self.root,"",questions)
        self.assertEqual(row["value"],3)
        plan.pop("approach")
        plan["contract"]=previous_contract()
        write(self.root/"plan.json",plan)
        self.assertEqual(questions_for(load(self.root)[1]),QUESTIONS)

    def test_blind_comparison_frozen_and_scoped(self):
        path=Path(compare_reads(self.root,self.new,self.old)["packet"])
        pkt=read(path)
        self.assertEqual(set(pkt["scripts"]["A"]),{"title","body"})
        self.assertEqual(metrics(self.root)["comparison"]["status"],"pending")
        ans=self.root/"answer.json"
        data=dict(pkt["template"],reviewer="test",kind="human",independent=True)
        write(ans,data)
        with self.assertRaises(StudioError):
            compare_reads(self.root,self.new,self.old,ans)
        for item in data["observations"].values():
            item.update(A="印象甲",B="印象乙",choice="A")
        write(ans,data)
        compare_reads(self.root,self.new,self.old,ans)
        self.assertEqual(comparison_report(self.root,file_hash(self.new))["status"],"observed")
        with self.assertRaises(StudioError):
            compare_reads(self.root,self.new,self.old,ans)
        self.assertEqual(comparison_report(self.root,"another")["status"],"stale")
        path.write_text("{}")
        self.assertEqual(comparison_report(self.root)["status"],"stale")

    def test_three_real_cuts_and_matching_window(self):
        def ep(i):
            return dict(topic=str(i),candidate=i,movie_sha256=str(i),
                        publication=dict(candidate=i,video_id=str(i),movie_sha256=str(i),
                                         evidence_intact=True,visibility="public",
                                         analytics=dict(retention_30s_pct=60,ctr_pct=3,impressions=100,
                                                        window="7d",traffic_source="home")))
        rows=[ep(1),ep(2),ep(3)]
        self.assertTrue(publication_followup(rows)["three_episode_review_due"])
        rows[2]["publication"]["analytics"]["window"]="24h"
        self.assertFalse(publication_followup(rows)["three_episode_review_due"])
        rows[2]["publication"]["evidence_intact"]=False
        self.assertEqual(publication_followup(rows)["verified_public"],2)
        with self.assertRaises(StudioError):
            publication_followup([ep(1),ep(1)])
