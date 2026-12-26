"""Local regression examples. No voice, video, network, or production assets."""
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from youtube_studio import cli, directing, screening, voice_pauses
from youtube_studio.bundle_check import compare_package
from youtube_studio.cloud_screen import totals
from youtube_studio.core import StudioError, file_hash, read, validate_script, write
from youtube_studio.cut_review import FILES
from youtube_studio.first_listener import edit_notes, ranked
from youtube_studio.pronunciation import suggestions
from youtube_studio.script_review import template
from youtube_studio.visual_actions import scene_notes


class Local(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)


class Script(Local):
    def test_blind_does_not_read_answers_or_earlier_review(self):
        path = self.root/"episode.md"
        path.write_text("# 话题\n\n> 作者答案\n\n## 章节标题\n\n凭什么？\n\n<!-- 灯光 -->\n\n再看看。\n\n## 不口播\n\n私有资料")
        path.with_suffix(".review.json").write_text("not readable")
        with patch.object(sys,"argv",["studio","review","--script",str(path),"--blind"]),redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(),0)
        self.assertEqual(json.loads(out.getvalue()),{"title":"话题","body":"凭什么？\n\n再看看。"})

    def test_oral_numbers_and_listener_difficulty_after_opening(self):
        intro = ["同比 20%，去年每股 30 元。" * 25,"答应过什么？","你愿意再等吗？"]
        story = intro+["我走了。","九十买，七十卖。","一共亏了多少？","买了多少股？",
                       "他翻出收据。","回到原来的事。","接着呢？","每股涨了两成，账户还剩三万。"]
        row = directing.suggest(story)
        self.assertGreater(row["comparison"][0],3)
        self.assertIn("数字",ranked(story)[4]["signals"])
        self.assertIn("跨句换算",ranked(story)[5]["signals"])
        self.assertIn("数字",ranked(["半仓"])[0]["signals"])
        self.assertNotIn("数字",ranked(["一个人想一下，万一不成呢？"])[0]["signals"])
        picks = [r["paragraph"] for r in row["alternatives"]]
        self.assertTrue(any(i>=10 for i in picks))
        self.assertEqual(len(picks),len(set(picks)))
        self.assertIn("comparison",directing.suggest(["甲","乙"]))

    def test_chapter_question_and_channel_name_are_suggestions_only(self):
        text = ["面朝北北。“谁付钱？”","客户。怎么付？按次。","面朝北北。听懂了吗？"]
        notes = edit_notes(text)
        self.assertEqual([r["scope"] for r in notes["question_cuts"]],["between","within"])
        self.assertEqual([r["paragraph"] for r in suggestions(text)],[1,3])
        self.assertTrue(all(r["spoken"]=="" for r in suggestions(text)))

    def test_only_unchanged_opening_bytes_can_be_reused(self):
        script = self.root/"script.md"
        form = self.root/"form.json"
        words = ["你好。","开门。","买票。","等车。","上车。","下车。"]
        script.write_text("# 买票\n\n"+"\n\n".join(words))
        doc = template(script,words)
        prod = doc["preproduction"]
        for data in prod["direction"]["intent"].values():
            data.update(object="车票",before="未买",after="已买",action="付钱",risk="看不清站名")
        for k in ("voice_profile","style_spec"):
            prod[k]["sha256"] = k
        saved = directing.sources(doc,words,"买票")
        # Opaque bytes stand in for a registered file. No codecs are invoked.
        media = self.root/"old.bin"
        media.write_bytes(b"opaque")
        for k,spec in saved.items():
            prod["trials"][k].update(binding={**spec,"media_sha256":file_hash(media)},
                media={"path":str(media),"sha256":file_hash(media)},passed=True)
        def select(title):
            script.write_text("# "+title+"\n\n"+"\n\n".join(words))
            prod["script_sha256"] = doc["script_sha256"] = file_hash(script)
            write(form,doc)
            with patch("youtube_studio.rsi_workflow.load",return_value=(self.root,None,None)):
                return directing.excerpts(script,form,self.root)["reused"]
        words[-1] = "到站。"
        self.assertEqual(select("买票"),["opening.mp4"])
        self.assertNotIn("opening.mp4",select("车票"))
        doc["paragraphs"][0]["pause_after_seconds"] = .6
        self.assertNotIn("opening.mp4",select("买票"))
        doc["paragraphs"][0].pop("pause_after_seconds")
        prod["style_spec"]["sha256"] = "other"
        self.assertNotIn("opening.mp4",select("买票"))
        self.assertEqual(read(form)["preproduction"]["trials"]["opening"]["binding"]["script_sha256"],
                         saved["opening"]["script_sha256"])


class Voice(unittest.TestCase):
    def test_extend_actual_gap_once_preserving_all_samples(self):
        left = np.array([2500]*1000+[30]*100,dtype="<i2")
        right = np.array([0]*150+[2400]*800,dtype="<i2")
        edits = voice_pauses.boundary_edit(left,right,1000,.55)
        after = voice_pauses.insert(left,1000,edits)
        cut = round(edits[0]["at"]*1000)
        self.assertEqual(len(after)-len(left),300)
        np.testing.assert_array_equal(np.r_[after[:cut],after[cut+300:]],left)
        self.assertEqual(voice_pauses.boundary_edit(after,right,1000,.55),[])
        with self.assertRaises(StudioError):
            voice_pauses.boundary_edit(left[:900],right,1000,.55)

    def test_internal_pauses_do_not_cut_inside_words(self):
        samples = np.array([4000]*900+[0]*200+[3500]*900,dtype="<i2")
        words = [dict(start=0,end=.9,text="选哪个"),dict(start=1.1,end=2,text="我选甲")]
        def plan(cue):
            return voice_pauses.internal_edits(samples,1000,[dict(after=cue,seconds=.7)],words)
        self.assertAlmostEqual(plan("选哪个")[0]["insert_seconds"],.5)
        for cue in ["选","选哪","我选甲"]:
            with self.assertRaises(StudioError):
                plan(cue)
        samples[:] = 3000
        with self.assertRaises(StudioError):
            plan("选哪个")

    def test_tail_padding_invalid_before_production(self):
        units = [{"id":"a","text":"再见。","pause_after_seconds":.7,"shots":[]}]
        with self.assertRaisesRegex(StudioError,"片尾"):
            validate_script({"schema":"opinion-script/v1","title":"样例","units":units})


class Director(unittest.TestCase):
    def test_compare_runs_after_opening_with_clipped_times(self):
        def shot(i,a,b,kind):
            return dict(id=str(i),start=a,end=b,kind=kind,actions=[])
        rows = [shot(1,0,48,"record"),shot(2,48,80,"claim"),shot(3,80,90,"claim"),
                shot(4,90,102,"footage"),shot(5,102,145,"footage")]
        rows[-1]["still"] = True
        report = scene_notes(rows,145)
        pairs = {r["risk"]:r for r in report["opening_comparison"]["pairs"]}
        self.assertEqual(pairs["text"]["range"],[60.,90])
        self.assertEqual(pairs["text"]["opening"]["id"],"1")
        self.assertEqual(pairs["still"]["shots"],["5"])
        self.assertEqual(scene_notes([],80)["opening_comparison"]["status"],"unavailable")


class Screening(Local):
    def observe(self,length,oversize=False):
        calls = []
        def fake(movie,folder,worker,identity,a,b,prompt,fps):
            calls.append((a,b,prompt,fps))
            if fps==1 and oversize:
                return None
            issue = dict(problem="过早",criterion="核实先后",at=18.)
            issues = []
            if fps==1 or (fps==2 and a==0 and b>18):
                issues.append(issue)
            elif fps==2 and 16<a<17:
                issues.append(dict(issue,at=1.6))
            return dict(start=a,end=b,issues=issues,heard="听见",seen="看见",relation="对应",takeaway="不得泄露的前段摘要")
        with patch.object(screening,"window",side_effect=fake):
            result = screening.observe_movie(object(),None,"题目",length,{},self.root)
        return result,calls

    def test_first_pass_no_leak_seam_single_owner_and_shared_recheck(self):
        report,calls = self.observe(40)
        self.assertEqual(calls[0][:2],(0.,40))
        self.assertEqual(calls[0][-1],1)
        self.assertTrue(all("不得泄露" not in c[2] for c in calls))
        self.assertEqual([r["core_start"] for r in report["parts"]],[0,18,36])
        self.assertEqual(report["parts"][1]["start"],16.4)
        self.assertEqual([r["at"] for r in report["leads"]],[18,18])
        self.assertEqual(len(report["detail"]),2)
        self.assertEqual([c[-1] for c in calls],[1,2,2,2,6])
        self.assertEqual(calls[-1][:2],(14,22))

    def test_oversize_and_long_inputs_are_explicit_fallbacks(self):
        for duration,oversize in ((40,True),(1000,False)):
            report,calls = self.observe(duration,oversize)
            self.assertEqual(report["overview"],"segment_recap")
            self.assertNotIn("whole_review",report)
            self.assertIn("ending_review",report)
            self.assertIn("不得泄露",next(c[2] for c in calls if "片段观察" in c[2]))
        self.assertEqual(screening.screening_plan(482.72)["base_requests_before_cache"],28)
        self.assertEqual(screening.screening_plan(1000)["overview"],"segment_recap")

    def test_coverage_and_billing_reconcile_new_and_legacy_receipts(self):
        base = self.root/"screening"
        key,movie = "cut","movie"
        def row(a,b,idx):
            receipt = base/f"request{idx}.json"
            write(receipt,{"output":{"billing_id":str(idx),"modality_meter":"both_reported","usage":{"total_tokens":10}}})
            return dict(start=a,end=b,receipt=receipt.name,sha256=file_hash(receipt))
        def verify(report):
            path = base/"observations.json"
            write(path,report)
            sha = file_hash(path)
            write(base/"register.json",{sha:"screening/observations.json"})
            review = {"screening":{sha:{"path":"screening/observations.json","findings":[]}}}
            meta = {"key":key,"files":{"正片.mp4":movie},"machine":{"duration":27}}
            return screening.verify(self.root,review,meta)
        common = dict(version={"candidate":key,"movie":movie},continuous_viewing=None,leads=[],detail=[])
        report = dict(common,parts=[row(0,18,1),row(18,27,2)],ending_review=row(18,27,3))
        self.assertEqual(verify(report),[])
        self.assertEqual(totals(base,report)["total_tokens"],30)
        report = dict(common,parts=[dict(row(0,19.6,1),core_start=0,core_end=18),
                                    dict(row(16.4,27,2),core_start=18,core_end=27)],
                      whole_review=row(0,27,3))
        self.assertEqual(verify(report),[])
        self.assertEqual(totals(base,{**report,"detail":[row(15,20,4)]*2})["distinct_requests"],4)
        report["parts"][1]["core_start"] = 19
        with self.assertRaises(StudioError):
            verify(report)


class Upload(Local):
    def test_cover_change_backup_and_script_mismatch_are_separate(self):
        live,backup = self.root/"package",self.root/"backup"
        for folder in (live,backup):
            folder.mkdir()
            for name in FILES:
                (folder/name).write_text("test")
        cut = self.root/"round-001"
        script = self.root/"draft.md"
        script.write_text("final")
        files = {k:file_hash(live/k) for k in FILES}
        write(self.root/"current.json",dict(round=cut.name))
        write(self.root/"cut-location.json",dict(pointer=str(self.root/"current.json")))
        write(cut/"candidate.json",dict(round=cut.name,key="candidate",files=files,machine=dict(
            acceptance={"root":str(self.root.resolve())},editorial={"script":str(script),"script_sha256":file_hash(script)})))
        write(cut/"delivery.json",dict(candidate="candidate",verified=files,backup=str(backup),directory=str(live)))
        self.assertTrue(compare_package(live,self.root)["delivery_verified"])
        self.assertFalse(compare_package(live)["delivery_verified"])
        (live/"封面.jpg").write_text("new")
        self.assertEqual(compare_package(live)["status"],"passed")
        report = compare_package(live,self.root)
        self.assertEqual(report["status"],"failed")
        self.assertEqual(report["changes"],{"当前候选":["封面.jpg"],"备份":["封面.jpg"]})
        (backup/"封面.jpg").write_text("new")
        script.write_text("editorial change")
        report = compare_package(live,self.root)
        self.assertFalse(report["changes"]["备份"])
        self.assertIn("script:draft.md",[issue["id"] for issue in report["issues"]])
        self.assertEqual(report["publication"],"not_checked")
        self.assertFalse((cut/"review.json").exists())


class Rework(Local):
    def test_later_classification_and_repeated_defects_stay_on_original_cut(self):
        from youtube_studio.rsi_metrics import edit_metrics, summarize
        folders = [self.root/k for k in ("v1","v2")]
        issue = dict(id="a",time="01:11",criterion="重看答案揭示")
        for i,f in enumerate(folders):
            write(f/"candidate.json",dict(files={"正片.mp4":str(i)},machine={"duration":100}))
        write(folders[0]/"review.json",{"issues":[issue]})
        later = dict(issue,family="提前亮答案",origin_type="production_miss",source="layout",affected_ranges=[[71,74]])
        write(folders[1]/"review.json",{"issues":[later,dict(later,id="b"),dict(later,id="c",origin_type="author_direction")]})
        report = edit_metrics(folders)
        self.assertEqual(report["missing_ranges"],["a"])
        self.assertEqual(report["production_issue_seconds_by_movie"],{"1":3})
        self.assertEqual(report["repeated_families"],{"提前亮答案":["a","b"]})
        self.assertEqual(report["families"]["提前亮答案"][0]["movie"],"0")
        with patch("youtube_studio.rsi_metrics.episode_metrics",side_effect=lambda r:dict(
                rework=report,topic=r,first_pass=None,first_found_in_final_review=None)):
            self.assertEqual(summarize(["x"])["cross_episode_leads"],{})
            self.assertEqual(len(summarize(["x","y"])["cross_episode_leads"]["提前亮答案"]),2)

    def test_cause_label_does_not_suppress_late_matching_shots(self):
        from youtube_studio.visual_actions import affected
        shots = [dict(id=str(i),start=i*10,end=i*10+10,families=["reveal" if i in (0,5) else "other"])
                 for i in range(6)]
        rows = affected(shots,dict(shot_id="0",family="提前亮答案"))
        self.assertEqual([(r["id"],r["reason"]) for r in rows],[("0","原处"),("1","接续"),("5","同类")])


class BlindSound(Local):
    def test_current_mix_blind_packet_and_cache_integrity(self):
        from youtube_studio.speech_session import blind_mix
        movie = self.root/"opaque"
        movie.write_bytes(b"opaque")
        def decode(args):
            self.assertNotIn("-af",args)
            self.assertIn("0:a:0",args)
            Path(args[-1]).write_bytes(b"mock")
        with patch("youtube_studio.rsi_workflow.load",return_value=(self.root,None,None)), \
             patch("youtube_studio.screening.media",return_value=(self.root,movie,file_hash(movie),"title","cut",121)), \
             patch("youtube_studio.assembly.seconds",return_value=121),patch("youtube_studio.core.run",side_effect=decode) as runner:
            result = blind_mix(self.root)
            path = Path(result["listen"])
            self.assertEqual(list(path.parent.iterdir()),[path])
            self.assertEqual(result["decision"],"pending")
            self.assertEqual(blind_mix(self.root),result)
            runner.assert_called_once()
            path.write_bytes(b"wrong")
            with self.assertRaises(StudioError):
                blind_mix(self.root)


class Timing(Local):
    def test_pause_reflows_caption_shot_audio_and_chapter_without_tts(self):
        from youtube_studio.pipeline import Pipeline
        from youtube_studio import pipeline
        from types import SimpleNamespace
        job = Pipeline.__new__(Pipeline)
        job.root = job.build = self.root
        job.mode,job.workflow = "final",None
        job.config = {"style":{"chapter_navigation":True}}
        units,chapters = [],[]
        for uid,text in (("q","怎么选"),("a","我选甲")):
            (self.root/uid).write_text(uid)
            write(self.root/(uid+".json"),{"words":[dict(text=text,start=.1,end=1.9)]})
            units.append(dict(id=uid,text=text,audio=uid,words=uid+".json",
                              shots=[dict(id=uid,kind="claim",events=[dict(action="reveal",cue=text)])],
                              audio_tracks=[dict(cue=text)]))
            chapters.append(dict(id=uid,units=[uid],question=text))
        units[0]["pause_after_seconds"] = .6
        job.doc = {"title":"选择","units":units,"narrative":{"chapters":chapters}}
        lengths = {}
        def stub(name,params,suffix,action):
            self.assertIn(name,["normalize","between-units","master"])
            path = self.root/(name+str(len(lengths)))
            path.write_text(name)
            if name=="normalize":
                lengths[path] = 2
            elif name=="between-units":
                lengths[path] = 2+params["edits"][0]["insert_seconds"]
            else:
                lengths[path] = sum(lengths[p] for p in job.voices)
                lengths[self.root/"voice.master.wav"] = lengths[path]
            return path
        job.task = stub
        samples = np.array([0]*100+[3000]*1800+[0]*100,dtype="<i2")
        with patch.object(voice_pauses,"read_pcm",return_value=(SimpleNamespace(framerate=1000),samples)), \
             patch.object(pipeline,"duration",side_effect=lengths.__getitem__), \
             patch.object(pipeline,"quality_report",return_value={}),patch.object(pipeline,"storyboard_markdown",return_value=""):
            job.voice()
            job.align()
        tl = job.timeline
        self.assertAlmostEqual(tl["duration"],4.4)
        self.assertAlmostEqual(tl["captions"][1]["start"]-tl["captions"][0]["end"],.6)
        self.assertAlmostEqual(tl["chapters"][1]["start"],2.4)
        self.assertAlmostEqual(tl["shots"][1]["start"],2.4)
        self.assertAlmostEqual(tl["shots"][1]["events"][0]["at"],2.5)
        self.assertAlmostEqual(tl["audio_tracks"][1]["at"],2.5)
        self.assertIn("00:00:02,500",(self.root/"captions.srt").read_text())
        self.assertEqual(read(self.root/"voice-performance.json")["listening_review"],"pending")
