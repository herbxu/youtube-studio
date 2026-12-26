"""Offline regression tests. Observations here are fixtures, never production approvals."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from youtube_studio import assembly, audience, directing, screening, shot_direction, visual_actions
from youtube_studio.core import StudioError, digest, file_hash, read, run, write
from youtube_studio.rsi_workflow import initialize
from youtube_studio.script_review import template
from youtube_studio.timing import align


class Production(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        initialize(self.root, "测试", production=True)
        self.script = self.root/"script.md"
        self.review = self.root/"script.review.json"
        self.words = ["开门。","选票。","付款。","上车。","出发。","到站。"]
        self.script.write_text("# 车票\n\n"+"\n\n".join(self.words))
        self.doc = template(self.script,self.words)
        write(self.review,self.doc)

    def reading(self, issues):
        answer = self.root/"reply.json"
        result = assembly.first_impression(self.root,self.script,None,rough=False)
        self.assertEqual(set(result["input"]),{"title","body"})
        write(answer,dict(result["template"],answer="买票",reviewer="reader",kind="model_text",
                          attention="到站",issues=issues))
        return assembly.first_impression(self.root,self.script,answer,rough=False)

    def test_no_overwrite_or_silent_acceptance(self):
        self.reading([dict(locator="开门",problem="不知道谁开门")])
        with self.assertRaises(StudioError):
            self.reading([])
        def check():
            write(self.review,self.doc)
            assembly.check_reading(self.root,self.script,self.review,trials=False)
        with self.assertRaises(StudioError):
            check()
        response = dict(decision="confirm",reason="主体缺失",source="script.md")
        self.doc["preproduction"]["responses"] = {"1": response}
        with self.assertRaisesRegex(StudioError,"退回"):
            check()
        response.update(decision="suggest",reason="下一句能解释")
        check()
        self.script.write_text("# 车票二\n\n到站。")
        with self.assertRaises(StudioError):
            check()

    def test_trials_assembly_and_rewatch(self):
        pre = self.doc["preproduction"]
        for k in ("voice_profile","style_spec"):
            pre[k] = audience.ref(self.script)
        for item in pre["direction"]["intent"].values():
            item.update(before="出门",after="上车",action="付款",object="车票",risk="站名")
        pre.update(decision_supported=True,decision=dict.fromkeys(pre["decision"],"车票"))
        self.doc["story"][0].update(before="出门",after="上车",action="付款",object="车票",
            sound="人声",voice_intent="讲述",visual="opening.mp4")
        write(self.review,self.doc)
        with self.assertRaises(StudioError):
            directing.excerpts(self.script,self.review,self.root)
        self.reading([])
        src = Path(directing.excerpts(self.script,self.review,self.root)["directory"])
        for name,color in (("opening","red"),("comparison","green")):
            run(["ffmpeg","-v","error","-f","lavfi","-i","color=c="+color+":s=160x90:r=24:d=2",
                 "-f","lavfi","-i","anullsrc=r=48000:cl=mono","-t","2","-c:v","libx264",src/(name+".mp4")])
        run(["ffmpeg","-v","error","-i",src/"opening.mp4","-vn",src/"voice.wav"])
        def pilot():
            return Path(directing.pilot(self.script,self.review,src,self.root)["directory"])
        out = pilot()
        for key in pre["trials"]:
            path = out/(key+".answer.json")
            write(path,dict(read(path),reviewer="viewer",kind="human",answer=key,first_confusion="车站",
                            silent_answer="上车",audio_only_answer="买票"))
        pilot()
        doc = read(self.review)
        for trial in doc["preproduction"]["trials"].values():
            self.assertIsNone(trial["passed"])
            trial.update(passed=True,method="fixture")
        write(self.review,doc)
        stage = {"status":"passed","instruction":"","stages":{"structure":{"artifacts":{"script":audience.ref(self.script)}}}}
        index = self.root/"sources.json"
        write(index,{k:doc["brief"][k] for k in ("as_of","sources")})
        stage["stages"]["research"]={"artifacts":{"sources":audience.ref(index)}}
        def approval(script,review):
            return dict(script_sha256=file_hash(script),review_digest=digest(read(review)))
        with patch("youtube_studio.rsi_workflow.assess", return_value=stage), patch(
                "youtube_studio.script_review.admit", side_effect=approval):
            rough = assembly.assemble(self.root,self.script,self.review,src)
            self.assertNotIn("opening_comparison",rough)
            folder = Path(rough["movie"]).parent
            packet = assembly.first_impression(self.root,None,None,rough=True)
            self.assertEqual(set(packet["input"]),{"title","movie"})
            answer = dict(packet["template"],kind="human",reviewer="blind",answer="上车",
                          attention="片头",intervals=[dict(start=0,end=rough["duration"],speed=1,
                                                            sound=True,observation="票")])
            path = self.root/"reply.json"
            write(path,dict(answer,sampled=True))
            with self.assertRaises(StudioError):
                assembly.first_impression(self.root,None,path,rough=True)
            write(path,answer)
            assembly.first_impression(self.root,None,path,rough=True)
            watch = read(folder/"watch.json")
            watch.update(reviewer="blind",kind="human",speed=1,sound=True,first_drag="片头",ending="到站",decision="keep")
            watch["beats"][0].update(observation="上车",decision="keep")
            def collect():
                write(folder/"watch.json",watch)
                form = dict(evidence={},observations={})
                assembly.collect_assembly(self.root,self.script,self.review,form,independent=True)
                return form["observations"]["assembly"]["value"]
            with self.assertRaisesRegex(StudioError,"导演"):
                collect()
            watch.update(reviewer="editor")
            self.assertEqual(collect(),1)
            watch["beats"][0]["decision"]="rewrite"
            with self.assertRaisesRegex(StudioError,"退回"):
                collect()
            watch["beats"][0]["decision"]="keep"
            timeline = read(folder/"timeline.json")
            write(folder/"timeline.json",dict(timeline,direction=[]))
            with self.assertRaisesRegex(StudioError,"导演方案"):
                assembly.assemble(self.root,self.script,self.review,src)
            write(folder/"timeline.json",timeline)
            doc["paragraphs"][3]["pause_after_seconds"]=.7
            write(self.review,doc)
            with self.assertRaisesRegex(StudioError,"粗剪"):
                collect()
            write(out/"voice.answer.json",{})
            with self.assertRaisesRegex(StudioError,"原件"):
                assembly.check_reading(self.root,self.script,self.review)

    def test_screening_cannot_drop_leads(self):
        folder = self.root/"assembly/rough"
        write(self.root/"assembly/current.json",dict(binding="rough"))
        write(folder/"watch.json",dict(binding="rough",movie_sha256="v"))
        dest = folder/"screening/screen.json"
        raw = dest.parent/"raw.json"
        write(raw,{"observation":"文字重叠"})
        part = dict(receipt=raw.name,sha256=file_hash(raw),start=0,end=5)
        report = dict(version=dict(candidate="rough",movie="v"),continuous_viewing=None,
                      leads=[dict(at=3.3,criterion="阅读",problem="重叠")],parts=[part],detail=[],whole_review=part)
        write(dest,report)
        screening.attach_rough(self.root,folder,"rough",report,dest)
        meta = dict(key="rough",files={"正片.mp4":"v"},machine={"duration":5})
        watch = read(folder/"watch.json")
        lead = watch["screening"][file_hash(dest)]["findings"][0]
        def verify():
            return screening.verify(folder,watch,meta,rough=True)
        self.assertTrue(verify())
        lead.update(decision="confirm",reason="遮挡",source="a.html")
        self.assertTrue(verify())
        lead.update(decision="dismiss",reason="已看原片")
        self.assertFalse(verify())
        write(folder/"watch.json",watch)
        screening.attach_rough(self.root,folder,"rough",report,dest)
        self.assertEqual(read(folder/"watch.json"),watch)
        watch["screening"].clear()
        with self.assertRaises(StudioError):
            verify()

    def test_direction_and_product_identity(self):
        asset = dict(credit="演示",still=True,sha256="a",asset="a.png",
                     provenance=dict(subject="AI Mode",usage="操作"))
        units = [dict(text="先看入口"),dict(text="再看结果")]
        base = dict(object="搜索",before="找入口",after="看到结果",action="放大",role="operation",
                    voice_intent="解释",sound="同期")
        crop = [.1,.1,.5,.5]
        take = dict(pick="ui",subject="AI Mode",moves=[dict(cue="入口",rect=crop)])
        first = dict(base,paragraphs=[1,1],takes=[take])
        second = dict(base,paragraphs=[2,2],takes=[dict(pick="ui",subject="AI Mode",match=True)])
        with patch("youtube_studio.shot_direction.select",return_value=asset):
            a = shot_direction.compile_takes(first,units,None,None,1)[0]
            b = shot_direction.compile_takes(second,units,None,None,2,a)[0]
            self.assertEqual(b["frame"],crop)
            with self.assertRaises(StudioError):
                shot_direction.compile_takes(dict(first,takes=[dict(take,subject="AI Overview")]),units,None,None,1)
        plan = shot_direction.direction_plan([dict(first,cut=[a]),dict(second,cut=[b])])
        shots = [dict(a,start=0,end=4,events=[dict(a["events"][0],at=1)]),dict(b,start=4,end=7)]
        rows = visual_actions.index(shots,7)
        self.assertEqual(shot_direction.compare_direction(plan,rows,7),[])
        rows[1]["identity"]["frame"]=[0,0,1,1]
        self.assertTrue(shot_direction.compare_direction(plan,rows,7))
        self.assertTrue(shot_direction.compare_direction(plan,rows[:1],7))

    def test_text_exit_and_late_review_window(self):
        s = dict(id="title",kind="claim",headline_parts=[dict(cue="",text="票价")],exit_cue="上车")
        unit = dict(id="u",text="票价十元上车",shots=[s])
        words = [dict(text=c,start=i*.5,end=(i+1)*.5) for i,c in enumerate(unit["text"])]
        data = align(unit,dict(words=words),4)
        shot = data["shots"][0]
        self.assertEqual(shot["exit_time"],2)
        s["exit_cue"]="价"
        with self.assertRaises(StudioError):
            align(unit,dict(words=words),4)
        rows = visual_actions.index([shot,dict(id="late",kind="claim",start=4,end=90,
                         events=[dict(action="relabel",at=83,duration=.5)])],90)
        windows = visual_actions.playback(self.root,dict(machine=dict(scene_index=rows,duration=90),
                                                     files={"正片.mp4":"video"}))
        self.assertIn("退场",windows)
        self.assertGreater(windows["数字"][0]["end"],83.5)
        self.assertIn("files/正片.mp4",(self.root/"motion.html").read_text())

    def test_poster_reuses_only_matching_viewer_input_and_keeps_original_recall(self):
        from youtube_studio.cut_review import FILES, hashes, cut_status
        from youtube_studio.rsi_contract import DIRECTED, QUESTIONS
        from youtube_studio.episode_checks import review_form
        import shutil

        def candidate(i, title="车票"):
            directory = self.root/f"round-{i:03d}"
            (directory/"files").mkdir(parents=True)
            for name in FILES:
                (directory/"files"/name).write_text(str(i) if name=="封面.jpg" else title if name=="标题.txt" else name)
            machine = dict(production=DIRECTED,direction=dict(binding="cut",differences=[]),
                           acceptance=dict(root=str(self.root)),duration=5,
                           editorial=dict(script=str(self.script),script_sha256=file_hash(self.script),
                               report=str(self.review),review_digest=digest(read(self.review))))
            meta = dict(key=str(i),round=directory.name,files=hashes(directory/"files"),machine=machine)
            write(directory/"candidate.json",meta)
            write(self.root/"current.json",{"round":directory.name})
            write(self.root/"cut-location.json",dict(pointer=str(self.root/"current.json")))
            write(directory/"review.json",dict(candidate=meta["key"],round=directory.name,issues=[],
                  quantified=review_form({}),continuous_viewing=dict(status="pending"),listening=dict(status="pending")))
            audience.prepare_observation(directory,meta)
            return directory
        first = candidate(1)
        path = first/"first-view-input.json"
        reply = read(path)
        reply.update(reviewer="blind",kind="human",continuous_viewing="passed",understood="买票",
                     first_confusion="上车",attention="出发",conclusion="到站",
                     intervals=[dict(start=0,end=5,sound=True,speed=1,observation="车票")])
        write(path,reply)
        with self.assertRaisesRegex(StudioError,"复述"):
            audience.first_view(first,path)
        reply.update(recall=dict(zip(QUESTIONS,["买票","价格","涨价"])))
        write(path,reply)
        audience.first_view(first,path)
        new = candidate(2)
        audience.first_view(new,first/"first-view.json")
        review = read(new/"review.json")
        self.assertEqual(review["first_view"]["reused_from"],audience.ref(first/"first-view.json"))
        self.assertIsNone(review["quantified"]["recall"][QUESTIONS[0]]["correct"])
        self.assertEqual(review["listening"]["status"],"pending")
        review["quantified"]["recall"][QUESTIONS[0]]["answer"]="换答案"
        meta = read(new/"candidate.json")
        self.assertIn("复述须保留同版首看原话",audience.pending_review(review,meta))
        dest = self.root/"upload"
        backup = self.root/"backup"
        for target in (dest,backup):
            shutil.copytree(new/"files",target)
        write(new/"delivery.json",dict(candidate=meta["key"],verified=meta["files"],
              directory=str(dest),backup=str(backup)))
        with patch("youtube_studio.cut_review.review_root",return_value=self.root):
            self.assertEqual(cut_status(dest)["status"],"delivered")
            (backup/"封面.jpg").write_text("changed")
            self.assertEqual(cut_status(dest)["status"],"delivery_changed")
            (backup/"封面.jpg").write_text("2")
            write(self.review,{"approved":True})
            self.assertEqual(cut_status(dest)["status"],"delivery_changed")
        other = candidate(3,"车票已改")
        with self.assertRaises(StudioError):
            audience.first_view(other,first/"first-view.json")
