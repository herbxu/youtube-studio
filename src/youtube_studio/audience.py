"""Private first viewing, follow-up and publication evidence for the active cut."""
import math
import re
import shutil
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .core import digest, file_hash, read, require, write
from .rsi_evidence import has_text


def ref(path):
    return {"path": str(path.resolve()), "sha256": file_hash(path)}


def current(folder):
    folder = Path(folder).resolve()
    meta = read(folder/"candidate.json")
    require(meta["round"] == folder.name == read(folder.parent/"current.json")["round"], "仅可登记当前候选")
    return meta


def linked(root):
    link = root/"cut-location.json"
    if not link.is_file():
        return None
    pointer = Path(read(link)["pointer"])
    folder = pointer.parent / read(pointer)["round"]
    meta = current(folder)
    require(meta["machine"]["acceptance"]["root"] == str(root), "本期候选绑定已变化")
    return folder


def attach(root, folder):
    # One pointer to the cut register. All later projections resolve current.json afresh.
    from .cut_review import locked
    with locked(root):
        path = root/"cut-location.json"
        pointer = str(folder.parent.resolve()/"current.json")
        if path.exists():
            require(read(path)["pointer"] == pointer, "本期已绑定另一交付目标")
        else:
            write(path, {"pointer": pointer})
        meta = current(folder)
        for stage, sources in (
                ("export", {"movie": "files/正片.mp4", "export_report": "candidate.json"}),
                ("review", {"movie": "files/正片.mp4", "cover": "files/封面.jpg",
                            "package": "candidate.json", "review_log": "review.json"}),
                ("delivery", {"delivery_receipt": "delivery.json"})):
            form_path = root/"forms"/(stage+".json")
            form = read(form_path)
            if form.get("cut") == meta["key"]:
                continue
            if form.get("cut") or form["reviewer"] or any(r["path"] for r in form["artifacts"].values()):
                write(root/"history"/(digest(form)+".json"), form)
            # New observations must never inherit values from a different candidate.
            from .rsi_evidence import observation_template
            spec = next(s for s in read(root/"plan.json")["contract"]["stages"] if s["id"] == stage)
            refs = {k: {"path": str(folder.resolve()/v), "sha256": ""} for k, v in sources.items()}
            write(form_path, {"cut": meta["key"], "stage": stage, "reviewer": "", "artifacts": refs,
                              "evidence": {"report": refs[{"export":"export_report", "review":"review_log",
                                                          "delivery":"delivery_receipt"}[stage]]},
                              "observations": {m["id"]: observation_template(m) for m in spec["metrics"]},
                              "repairs": {}, "findings": []})


def bind_current(root, form):
    folder = linked(root)
    require(folder, "先登记同版六件套")
    meta = current(folder)
    require(form.get("cut") == meta["key"], "旧候选的观察不能移到本轮")
    if form["stage"] == "export":
        require(form["artifacts"]["movie"]["sha256"] == meta["files"]["正片.mp4"], "导出表与当前影片不同")
        from .rsi_evidence import observe
        qa = meta["machine"]
        # Do not turn stream duration agreement into lip/beat synchronization approval.
        for key, field in (("width","width"), ("height","height"), ("duration","duration"),
                           ("decode","decode_errors"), ("black","black_intervals")):
            value = qa.get(field)
            if key == "black" and isinstance(value, list):
                value = len(value)
            if key not in form["observations"]:
                continue
            observe(form, key, value if qa.get("machine_checks") == "passed" else None,
                    "当前清单", "machine."+field, "同版成片解码与媒体参数")
        sync = form["observations"].get("av_sync", {})
        if num(sync.get("value")) and num(qa.get("drift_seconds")):
            sync["value"] = max(sync["value"], qa["drift_seconds"])
    form["evidence"]["候选轮次"] = ref(folder.parent/"current.json")
    form["evidence"]["绑定目录"] = ref(root/"cut-location.json")
    form["evidence"]["当前清单"] = ref(folder/"candidate.json")


def packet(folder, meta):
    out = folder/"viewer"
    # This is a projection, not another editable review form.
    if not out.exists():
        with TemporaryDirectory(dir=folder) as tmp:
            draft = Path(tmp)/"viewer"
            draft.mkdir()
            for name in ("标题.txt", "正片.mp4"):
                shutil.copyfile(folder/"files"/name, draft/name)
                require(file_hash(draft/name) == meta["files"][name], "首看材料版本不一致")
            draft.rename(out)
    require({f.name for f in out.iterdir()} == {"标题.txt", "正片.mp4"}, "首看目录只能交付标题与正片")
    return str(out)


def num(value):
    return type(value) in (int, float) and math.isfinite(value)


def coverage(row, duration, movie):
    """Keep one reviewer's ordered intervals separate. No pooling stills or other versions."""
    if not isinstance(row, dict) or row.get("sampled") or row.get("mode")=="joint_sampled_av" or row.get("movie_sha256") != movie or row.get("kind") not in {"human", "model_av"}:
        return False
    if not has_text(row.get("reviewer")) or row.get("input") != "title_and_movie":
        return False
    spans = row.get("intervals")
    if not isinstance(spans, list) or not spans:
        return False
    last, previous = 0., -1.
    for s in spans:
        if not isinstance(s, dict):
            return False
        a, b = s.get("start"), s.get("end")
        if not (num(a) and num(b) and 0 <= a < b <= duration + .05 and a <= last + .001
                and a >= previous and b > last and num(s.get("speed")) and s["speed"] == 1
                and s.get("sound") is True and has_text(s.get("observation"))):
            return False
        previous, last = a, b
    return abs(last-duration) <= .05


def first_view(folder, source):
    from .cut_review import locked, issue_list
    folder = Path(folder).resolve()
    with locked(folder.parent):
        meta = current(folder)
        report = read(source)
        movie = meta["files"]["正片.mp4"]
        require("reused_from" not in report, "复用须引用原始首看文件")
        if meta["machine"].get("direction") and report.get("candidate") != meta["key"]:
            # Only an explicit reference to the saved observation may cross a poster-only edit.
            proof = Path(source).resolve()
            require(proof.name=="first-view.json" and proof.parent.parent==folder.parent.resolve()
                    and proof.parent.name.startswith("round-") and proof.parent.name<folder.name, "首看记录须注明候选版本")
            old = read(proof.parent/"candidate.json")
            old_review = read(proof.parent/"review.json")
            require(old.get("key")==report.get("candidate") and old_review.get("first_view")==report
                    and old["machine"].get("direction")==meta["machine"]["direction"]
                    and old["machine"].get("acceptance")==meta["machine"].get("acceptance")
                    and old_review.get("source_check",{}).get("decision")!="revise"
                    and old_review.get("director",{}).get("decision")!="redesign"
                    and old["machine"]["editorial"]==meta["machine"]["editorial"]
                    and {k for k,v in meta["files"].items() if old["files"].get(k)!=v}=={"封面.jpg"}
                    and report.get("continuous_viewing")=="passed" and not report.get("issues")
                    and not any(r.get("file","正片.mp4")!="封面.jpg" for r in old_review["issues"]),
                    "只能引用同一正片、同一标题且未退回的原始首看")
            report = dict(report,candidate=meta["key"],reused_from=ref(proof))
        require(not report.get("sampled") and report.get("mode") != "joint_sampled_av", "采样不能登记连续首看")
        require(coverage(report, meta["machine"]["duration"], movie), "需同一审阅者按顺序、原速、有声覆盖正片。抽帧与缺段不能代替")
        require(all(has_text(report.get(k)) for k in ("understood", "first_confusion", "attention", "conclusion")),
                "缺首次理解、困惑位置、注意力变化或最后判断")
        for name in ("标题.txt", "正片.mp4"):
            require(file_hash(folder/"viewer"/name) == meta["files"][name] ==
                    file_hash(folder/"files"/name), "首看材料改变")
        review = read(folder/"review.json")
        require(review["candidate"] == meta["key"] and "first_view" not in review, "不能用复审覆盖首次观察")
        if meta["machine"].get("direction"):
            from .rsi_contract import QUESTIONS
            raw = report.get("recall")
            require(isinstance(raw,dict) and set(raw)==set(meta["machine"].get("inventory", {}).get("questions", QUESTIONS)) and all(has_text(v) for v in raw.values()),
                    "保存自由复述后，逐题原样记录回答，没听懂也照录")
            require(not any(k in report for k in ("decision","correct","director","source_check","passed")),
                    "首看不预填导演、核源或判读")
            review["quantified"]["recall"] = {q:{"answer":raw[q],"correct":None} for q in meta["machine"].get("inventory", {}).get("questions", QUESTIONS)}
        issues = report.get("issues", [])
        require(isinstance(issues, list) and all(isinstance(issue, dict) and issue.get("status", "open") == "open"
                                               for issue in issues), "首看不能核销问题")
        known = {item["id"]: item for item in issue_list(review)}
        for item in issues:
            previous = known.get(item.get("id"))
            if previous:
                require(all(previous.get(field, "正片.mp4") == item.get(field, "正片.mp4")
                            for field in ("time", "problem", "criterion", "file")), "同一问题编号的内容有变化，请区分新问题")
                previous.update(status="open", retest="")
            else:
                review["issues"].append({**item, "found_in": "first_view", "status": "open", "retest": ""})
        issue_list(review)
        proof = folder/"first-view.json"
        require(not proof.exists() or read(proof) == report, "首看原始记录已保存")
        write(proof, report)
        review["first_view"] = report
        review["source_check"] = {"first_view_sha256": digest(report), "reviewer": "", "facts": "",
                                  "picture_match": "", "decision": ""}
        from .rsi_contract import DIRECTED
        if meta["machine"].get("production") == DIRECTED:
            from .visual_actions import scene_notes
            machine = meta["machine"]
            write(folder/"scene-notes.json", scene_notes(machine.get("scene_index", []), machine["duration"]))
            review["director"] = {"reviewer":"", "decision":None, "issue_ids":[],
                "intervals":[{"start":None,"end":None,"observation":""}],
                "style_and_evidence":"", "voice_and_music":"", "ending":"", "suggestions":[]}
            if machine.get("direction"):
                from .visual_actions import playback
                windows = playback(folder,meta)
                review["director"].update(motion={k:"" for k in windows}, handoff="",
                                          opening_vs_body="", protected_choices="")
        # Reuse an explicit continuous-viewing verdict only. Coverage by itself is not a pass.
        verdict = report.get("continuous_viewing")
        if verdict in ("passed", "failed") and review.get("continuous_viewing", {}).get("status") == "pending":
            review["continuous_viewing"] = {"status": verdict, "reviewer": report["reviewer"],
                "kind": report["kind"], "movie_sha256":movie, "observation": report["conclusion"], "speed": 1,
                "start": report["intervals"][0]["start"], "end": report["intervals"][-1]["end"],
                "first_view_sha256": digest(report)}
        # This observation does not count as an author listening decision or actual viewer recall.
        write(folder/"review.json", review)
        from .cut_review import observed_issues
        observed_issues(folder)
        return {"status": "observed", "candidate": meta["key"], "review": str(folder/"review.json"),
                **({"motion":str(folder/"motion.html")} if meta["machine"].get("direction") else {}),
                "next": "现在对照口播稿和原件，在同轮记录 source_check，并按实际结果登记问题与复验。"}


def pending_review(review, meta):
    first = review.get("first_view", {})
    movie = meta["files"]["正片.mp4"]
    if not coverage(first, meta["machine"]["duration"], movie) or first.get("candidate") != meta["key"]:
        return ["首看"]
    check = review.get("source_check", {})
    pending = []
    if not (check.get("first_view_sha256") == digest(first) and
            all(has_text(check.get(k)) for k in ("reviewer", "facts", "picture_match", "decision"))):
        pending.append("首看后原件与当秒画面核对")
    from .rsi_contract import DIRECTED
    if meta["machine"].get("production") == DIRECTED:
        director = review.get("director", {})
        director = director if isinstance(director, dict) else {}
        spans = director.get("intervals", [])
        cursor = 0.
        valid = isinstance(spans, list) and bool(spans)
        if valid:
            for span in spans:
                if not isinstance(span,dict):
                    valid = False
                    break
                a,b = span.get("start"),span.get("end")
                if not (num(a) and num(b) and 0 <= a < b and abs(a-cursor) <= .001
                        and b > cursor and has_text(span.get("observation"))):
                    valid = False
                    break
                cursor = b
        if (not valid or abs(cursor-meta["machine"]["duration"]) > .05 or
                not all(has_text(director.get(k)) for k in ("reviewer","style_and_evidence","voice_and_music","ending"))
                or director.get("decision") not in ("keep","redesign")):
            pending.append("首看后导演复核全片，含中后段、声画与结尾")
        if meta["machine"].get("direction"):
            from .visual_actions import event_windows
            if not has_text(director.get("reviewer")) or director.get("reviewer","").strip() == first.get("reviewer","").strip():
                pending.append("首看与导演复核分别记录")
            if not all(has_text(director.get(k)) for k in ("handoff","opening_vs_body","protected_choices")):
                pending.append("对照粗剪与正片、开头与中后段，核查已认可内容")
            from .rsi_contract import QUESTIONS
            recall = review.get("quantified",{}).get("recall",{})
            if any(not has_text(first.get("recall",{}).get(q)) or
                   first["recall"][q]!=recall.get(q,{}).get("answer") for q in meta["machine"].get("inventory", {}).get("questions", QUESTIONS)):
                pending.append("复述须保留同版首看原话")
            if first.get("reused_from"):
                origin = first["reused_from"]
                p = Path(origin["path"])
                if not p.is_file() or ref(p)!=origin or dict(read(p),candidate=meta["key"],reused_from=origin)!=first:
                    pending.append("封面改版前的首看原件")
            if check.get("decision") != "keep":
                pending.append("核源确认或退回修源")
            categories = event_windows(meta["machine"].get("scene_index",[]),meta["machine"]["duration"])
            for category in categories:
                if not has_text(director.get("motion",{}).get(category)):
                    pending.append("实片动态复看："+category)
            for kind in ("continuous_viewing","listening"):
                row = review.get(kind,{})
                if not has_text(row.get("reviewer")) or row.get("movie_sha256")!=movie or row.get("sampled"):
                    pending.append("需本版实听看记录 "+kind)
            if review.get("listening",{}).get("kind")!="human":
                pending.append("真人听审范围")
        issue_ids = director.get("issue_ids", [])
        unresolved = {r["id"] for r in review["issues"] if r.get("status") != "fixed"}
        if director.get("decision") == "redesign" and not (
                isinstance(issue_ids, list) and issue_ids
                and all(isinstance(i, str) and i in unresolved for i in issue_ids)):
            pending.append("导演退回需关联具体问题与源文件")
    for row in review["issues"]:
        if row.get("status") == "fixed" and row.get("file","正片.mp4") == "正片.mp4":
            if not all(has_text(row.get(k)) for k in ("retest", "adjacent", "same_cause")):
                pending.append(f'{row["id"]} 原处、相邻转折和同类位置')
    return pending


def publication(folder, source):
    from .cut_review import locked, hashes
    with locked(folder.parent):
        meta = current(folder)
        receipt = read(folder/"delivery.json")
        require(receipt["candidate"] == meta["key"] and receipt["verified"] == meta["files"]
                and hashes(Path(receipt["directory"])) == meta["files"], "交付版本变化")
        row = read(source)
        require(row["movie_sha256"] == meta["files"]["正片.mp4"] and
                re.fullmatch(r"[\w-]{11}", row["video_id"], re.ASCII), "缺平台视频 ID 或影片版本不同")
        require(has_text(row.get("title")), "需记录平台显示的实际标题")
        require(row["visibility"] in ("scheduled", "public", "private", "unlisted"), "缺平台可见性")
        for k in ("observed_at", "scheduled_at") if row["visibility"] == "scheduled" else ("observed_at",):
            require(datetime.fromisoformat(row[k].replace("Z", "+00:00")).utcoffset() is not None, "时间必须带时区")
        for k, choices, filename in (("thumbnail", ("custom", "auto", "unknown"), "封面.jpg"),
                                     ("captions", ("uploaded", "embedded_only", "unknown"), "中文字幕.zh-Hans.srt")):
            require(row[k] in choices, "封面或字幕状态无效")
            if row[k] == choices[0]:
                require(row[k+"_sha256"] == meta["files"][filename], "平台素材与审定版本不同")
        proof = source.parent/row["evidence"]
        require(proof.is_file() and proof.stat().st_size and proof.resolve() != source.resolve(),
                "请提供实际平台回执或截屏")
        stats = row.get("analytics")
        if stats is not None:
            require(row["visibility"] == "public", "定时待发布不作为公开反馈")
            require(all(has_text(stats.get(k)) for k in ("window", "traffic_source")), "分析需注明统计窗口与流量来源")
            for k in ("impressions", "ctr_pct", "retention_30s_pct"):
                value = stats.get(k)
                require(value is None or num(value) and value >= 0 and (k != "ctr_pct" or value <= 100), "无数据填 null")
        dest = folder/"publication.json"
        history = read(dest) if dest.exists() else []
        fingerprint = file_hash(proof)
        archive = folder/"platform"/(fingerprint+proof.suffix)
        archive.parent.mkdir(exist_ok=True)
        if not archive.exists():
            shutil.copyfile(proof, archive)
        require(file_hash(archive) == fingerprint, "平台证据复制变化")
        title = (folder/"files"/"标题.txt").read_text(encoding="utf-8-sig").strip()
        item = {**row, "evidence": ref(archive), "candidate": meta["key"],
                "title_matches": row["title"].strip() == title}
        if history:
            last = history[-1]
            require(last["video_id"] == row["video_id"] and
                    datetime.fromisoformat(row["observed_at"].replace("Z", "+00:00")) >=
                    datetime.fromisoformat(last["observed_at"].replace("Z", "+00:00")), "回执视频或时间顺序冲突")
        updated = history+[item] if not history or item != history[-1] else history
        report = audience_report(meta, updated)
        if updated != history:
            write(dest, updated)
        if report["observations"]:
            write(folder/"audience-report.json", report)
        return {"status": "recorded", "publication": item, "local_only": True,
                "analysis":str(folder/"audience-report.json") if report["observations"] else None}


def project(folder):
    meta = current(folder)
    state = {"round": folder.name, "key": meta["key"], "movie_sha256": meta["files"]["正片.mp4"],
             "directory": str(folder), "delivered": (folder/"delivery.json").is_file()}
    state["publication"] = "unrecorded"
    publication_path = folder/"publication.json"
    if publication_path.is_file():
        try:
            row = read(publication_path)[-1]
            proof = row["evidence"]
            intact = Path(proof["path"]).is_file() and file_hash(proof["path"]) == proof["sha256"]
            state["publication"] = {**row, "evidence_intact": intact,
                                    "designed_cover_confirmed": intact and row["thumbnail"] == "custom"}
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            state["publication"] = {"status": "unavailable", "reason": str(exc),
                                    "evidence_intact": False, "designed_cover_confirmed": False}
    return state


def prepare_observation(folder, meta):
    location = packet(folder, meta)
    draft = folder/"first-view-input.json"
    if not draft.exists():
        from .rsi_contract import QUESTIONS
        fields = {"recall":dict.fromkeys(meta["machine"].get("inventory", {}).get("questions", QUESTIONS),"")} if meta["machine"].get("direction") else {}
        write(draft, {**fields, "candidate": meta["key"], "movie_sha256": meta["files"]["正片.mp4"],
                      "kind": "", "reviewer": "", "input": "title_and_movie",
                      "intervals": [{"start": None, "end": None, "speed": None, "sound": None, "observation": ""}],
                      "continuous_viewing": None, "understood": "", "first_confusion": "", "attention": "", "conclusion": "", "issues": []})
    return {"media": location, "response": str(draft)}


def populate_refs(root, form):
    folder = linked(root)
    require(folder, "请登记候选")
    for refs in (form["artifacts"], form["evidence"]):
        for k, r in refs.items():
            path = Path(r["path"])
            if path.is_absolute() and not r.get("sha256") and path.is_file() and path.resolve().is_relative_to(folder):
                refs[k] = ref(path)

def audience_report(meta, history):
    """Use adjacent observed points only. Replays can put retention above 100%."""
    qa = meta["machine"]
    shots = qa.get("scene_index", [])
    captions = (qa.get("inventory",{}).get("checks",{}).get("字幕文本与时序",{})
                .get("observation",{}).get("cues",[]))
    reports, experiments = [], {}
    for entry in history:
        stats = entry.get("analytics")
        if not stats or entry.get("candidate") != meta["key"]:
            continue
        points = stats.get("retention", [])
        require(isinstance(points, list), "retention 需按播放时间提供实测点")
        previous = None
        changes = []
        for point in points:
            require(isinstance(point, dict) and num(point.get("time")) and num(point.get("pct"))
                    and 0 <= point["time"] <= qa["duration"]+.05 and point["pct"] >= 0,
                    "留存点缺播放秒数或有效百分数，未测区间不补零")
            if previous:
                a,b = previous["time"], point["time"]
                require(a < b, "留存点须按秒递增且不能重复")
                def overlap(item):
                    return item["start"] < b and item["end"] > a
                changes.append({"start":a,"end":b,"delta_pp":round(point["pct"]-previous["pct"],3),
                    "shots":[s["id"] for s in shots if overlap(s)],
                    "cues":[c["text"] for c in captions if overlap(c)]})
            previous = point
        report = {"window":stats["window"], "traffic_source":stats["traffic_source"],
                  "observed_at":entry["observed_at"], "title":entry["title"], "evidence":entry["evidence"],
                  "intervals":changes, "comments":stats.get("questions", []),
                  "next_hypothesis":stats.get("next_hypothesis"),
                  **{k:stats.get(k) for k in ("impressions","ctr_pct","retention_30s_pct")}}
        reports.append(report)
        trial = stats.get("experiment")
        if trial:
            require(isinstance(trial,dict) and trial.get("variable") in ("title","thumbnail")
                    and all(has_text(trial.get(k)) for k in ("id","variant","constant","hypothesis")),
                    "包装实验需编号、变量、版本、控制条件与假设")
            group = [trial["id"],trial["variable"],trial["constant"],trial["hypothesis"],
                     stats["window"],stats["traffic_source"]]
            slot = experiments.setdefault(digest(group),{"conditions":group,"variants":{}})
            slot["variants"][trial["variant"]] = {k:v for k,v in report.items() if k not in ("intervals","comments")}
    return {"candidate":meta["key"],"observations":reports,
            "comparisons":[r for r in experiments.values() if len(r["variants"])>1],
            "interpretation":"只列同一候选和同口径观察。高峰也可能源于没听懂，变化不能单独证明原因。"}

