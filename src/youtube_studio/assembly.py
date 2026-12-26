"""Private full-length edit, built only from local media. No production or paid voice calls."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from .core import digest, file_hash, probe, read, require, run, source, write
from .rsi_evidence import has_text, observe


def check_pitch(pitch, *, research=False):
    require(isinstance(pitch, dict), "请在定题记录中比较讲法")
    if pitch.get("selected") == "defer":
        require(False, "选题已暂缓，不进入制作")
    if research:
        require(pitch.get("decision") == "proceed" and all(has_text(pitch.get(k)) for k in ("lead","gain")),
                "暂缓、换题、放弃或未决不能开稿。继续需填写原件位置和观众能新知道什么")
    angles = pitch.get("angles")
    require(isinstance(angles, list) and len(angles) >= 2 and
            all(isinstance(row, dict) and all(has_text(row.get(k)) for k in
                ("title", "conflict", "evidence")) for row in angles), "同一主题先比较两种标题、矛盾和关键证据")
    require(len({row["conflict"].strip() for row in angles}) > 1 and
            type(pitch.get("selected")) is int and 1 <= pitch["selected"] <= len(angles)
            and all(has_text(pitch.get(k)) for k in ("reason", "author_input")),
            "填写选中编号（从1开始）、取舍理由和来自作者的判断或待证问题")


def beat_template(first, last):
    return {"paragraphs": [first, last], "before": "", "after": "", "object": "",
            "action": "", "role":"context", "takes":[], "voice_intent": "", "sound": "", "visual": "", "audio": ""}


def story_plan(script, review, assets, contract=None):
    from .portable import narration
    from .pronunciation import apply_readings
    from .script_review import admit
    approved = admit(script, review)
    doc = read(review)
    require(approved["review_digest"] == digest(doc), "审稿记录已变化")
    title, paragraphs = narration(script)
    units = [{"text": p} for p in paragraphs]
    apply_readings(units, doc.get("pronunciations", []))
    story = doc.get("story")
    require(isinstance(story, list) and story, "审稿表 story 缺少连续场景")
    from .casting import catalog
    from .shot_direction import compile_takes
    from .core import normalize
    pool = catalog(assets) if any(b.get("takes") for b in story) else {}
    custom = assets/"script.json"
    authored = read(custom)["units"] if contract and custom.is_file() and any(not b.get("takes") for b in story) else None
    if authored is not None:
        require([u["text"] for u in authored] == paragraphs, "定制镜头与口播不匹配")
    cursor, files, rows = 1, {}, []
    for i, beat in enumerate(story, 1):
        require(isinstance(beat, dict), "场景需为对象")
        span = beat.get("paragraphs")
        require(isinstance(span, list) and len(span) == 2 and all(type(j) is int for j in span)
                and span[0] == cursor <= span[1] <= len(units), f"场景 {i} 须按顺序覆盖第 {cursor} 段起的完整口播")
        require(not {"cut","phrases","authored"}.intersection(beat), "cut 和 phrases 由场景派生")
        if beat.get("takes"):
            require(has_text(beat.get("audio")), "导演剪辑需同段导听音或 @guide")
            previous = rows[-1]["cut"][-1] if rows and rows[-1].get("cut") else None
            if contract:
                for take in beat["takes"]:
                    if take.get("role",beat.get("role")) in ("record","operation"):
                        require(has_text(take.get("subject")), f"第 {i} 场先写明要证明的产品或原件 subject")
            shots = compile_takes(beat,units,assets,pool,i,previous)
            for shot in shots:
                files[shot["asset"]] = {"path":str(source(assets,shot["asset"])),"sha256":shot["sha256"]}
                if shot.get("secondary_asset"):
                    other = shot["secondary_asset"]
                    files[other] = {"path":str(source(assets,other)),"sha256":shot["secondary_sha256"]}
            beat = {**beat,"visual":shots[0]["asset"],"cut":shots,
                    "phrases":[[p,normalize(units[p-1].get("spoken_text") or units[p-1]["text"])]
                               for p in range(cursor,span[1]+1)]}
        elif authored is not None:
            from .planning import input_refs
            custom_shots = [s for unit in authored[cursor-1:span[1]] for s in unit["shots"]]
            require(custom_shots, f"第 {i} 场定制分镜为空")
            for name in input_refs({"shots":custom_shots}):
                path = source(assets,name)
                files[name] = {"path":str(path),"sha256":file_hash(path)}
            beat = {**beat, "authored":custom_shots}
        require(all(has_text(beat.get(k)) for k in ("before","after","object","action","voice_intent","sound","visual"))
                and beat["before"].strip() != beat["after"].strip(),
                f"场景 {i} 缺认识变化、证据对象、动作、讲述意图、声音处理或素材")
        for field in ("visual", "audio"):
            name = beat.get(field)
            if field == "audio" and name == "@guide":
                continue
            if name and name not in files:
                require(isinstance(name, str) and not Path(name).is_absolute(), "粗剪素材用私有素材根目录下的相对路径")
                path = source(assets, name)
                files[name] = {"path": str(path), "sha256": file_hash(path)}
        rows.append({**beat, "text": " ".join(u.get("spoken_text",u["text"]) for u in units[cursor-1:span[1]])})
        cursor = span[1]+1
    require(cursor == len(units)+1, "全片粗剪须覆盖到口播最后一段")
    production = doc["preproduction"]
    from .script_review import pause_targets
    options = {}
    if contract:
        options.update(contract=contract, pauses=pause_targets(doc.get("paragraphs",[]),paragraphs))
    if any(b.get("takes") for b in rows):
        options["edit_engine"] = file_hash(Path(__file__).with_name("shot_direction.py"))
    return {"title": title, **options, "script": approved["script_sha256"], "rows": rows, "files": files,
            "intent": digest(production["decision"]), "direction": digest(production["direction"]),
            "trial_inputs": {k:r["media"]["sha256"] for k,r in production["trials"].items()},
            "profiles": [production[k]["sha256"] for k in ("style_spec", "voice_profile")]}


def seconds(path, kind):
    info = probe(path)
    track = next((s for s in info["streams"] if s["codec_type"] == kind
                  and not s.get("disposition", {}).get("attached_pic")), None)
    require(track is not None, f"{path.name} 缺少 {kind} 轨道")
    length = float(track.get("duration") or info["format"]["duration"])
    require(math.isfinite(length) and length > 0, f"{path.name} 轨道时长无效")
    return length


def render_beat(row, files, temp, idx):
    picture = Path(files[row["visual"]]["path"])
    still = picture.suffix.lower() in (".jpg", ".jpeg", ".webp", ".png")
    sound = row.get("audio")
    if sound == "@guide":
        # Explicitly requested temporary macOS narration, never entered into the TTS cache.
        sound_path = temp/f"guide-{idx}.aiff"
        text = temp/f"guide-{idx}.txt"
        text.write_text(row["text"], encoding="utf-8")
        run(["say", "-v", "Tingting", "-f", text, "-o", sound_path])
    else:
        sound_path = Path(files[sound]["path"]) if sound else picture
    length = seconds(sound_path, "audio")
    if row.get("cut"):
        from .shot_direction import rough_video
        picture = rough_video(row, files, temp, idx, length)
        still = False
    require(still or seconds(picture, "video") + .10 >= length, f"场景 {idx} 动画或实拍短于导听录音，先调整剪辑")
    dest = temp/f"part-{idx}.mkv"
    cmd = ["ffmpeg", "-nostdin", "-v", "error"]
    if still:
        cmd += ["-loop", "1", "-framerate", "24"]
    cmd += ["-i", picture, "-i", sound_path, "-map", "0:v:0", "-map", "1:a:0",
            "-vf", "scale=960:540:force_original_aspect_ratio=decrease,pad=960:540:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,format=yuv420p,setpts=PTS-STARTPTS",
            "-af", "aresample=48000,asetpts=PTS-STARTPTS", "-ar", "48000", "-ac", "1",
            "-t", str(length), "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-c:a", "pcm_s16le", dest]
    run(cmd)
    static = row.get("cut") and len(row["cut"])==1 and row["cut"][0]["still"] and not row["cut"][0]["events"]
    return dest, float(probe(dest)["format"]["duration"]), bool(still or static)


def assemble(workflow, script, review, assets):
    from .rsi_workflow import load, assess
    from .rsi_contract import DIRECTED
    from .cut_review import locked
    from .directing import check_trials
    root, plan, _ = load(workflow)
    require(plan.get("production") == DIRECTED, "全片粗剪用于新版工作流")
    with locked(root):
        status = assess(root, through="structure")
        require(status["status"] == "passed", status["instruction"])
        require(status["stages"]["structure"]["artifacts"]["script"]["sha256"] == file_hash(script), "粗剪与结构稿不同版")
        from .rsi_contract import CREATIVE_VERSION
        if plan["contract"]["version"] == CREATIVE_VERSION:
            from .rsi_workflow import check_research
            check_research(status, script, review)
        if plan["schema"] == "rsi-workflow/2":
            require(script.resolve() == Path(status["stages"]["structure"]["artifacts"]["script"]["path"]).resolve(),
                    "粗剪必须读取登记的当前稿，不使用另外一份同名稿")
            check_reading(root, script, review)
        check_trials(script, review)
        from .preproduction import collect
        from .audience import ref
        trial = {"artifacts":{"script_review":ref(review),"script":ref(script)}, "evidence":{}, "observations":{}}
        collect(trial)
        require(all(trial["observations"][k]["value"] == value for k,value in (("decision",1), ("trials",3))),
                "先完成同版主张和三个代表片段的实际验证")
        contract = plan["schema"] if plan["schema"] == "rsi-workflow/2" else None
        spec = story_plan(script, review, assets, contract)
        key = digest(spec)
        parent = root/"assembly"
        parent.mkdir(exist_ok=True)
        folder = parent/key
        from .shot_direction import direction_plan
        direction = direction_plan(spec["rows"])
        if not folder.exists():
            with TemporaryDirectory(dir=parent) as tmp:
                tmp = Path(tmp)
                draft = tmp/"edit"
                draft.mkdir()
                elapsed, parts, rows = 0., [], []
                for idx, row in enumerate(spec["rows"], 1):
                    path, length, still = render_beat(row, spec["files"], tmp, idx)
                    parts.append("file '"+path.name+"'")
                    rows.append({"index": idx, "paragraphs": row["paragraphs"], "start": round(elapsed, 3),
                                 "end": round(elapsed+length, 3), "still": still, "observation": "", "decision": None})
                    elapsed += length
                listing = tmp/"parts.txt"
                listing.write_text("\n".join(parts)+"\n")
                movie = draft/"rough.mp4"
                run(["ffmpeg","-nostdin","-v","error","-f","concat","-safe","1","-i",listing,
                     "-map","0:v:0","-map","0:a:0","-c:v","copy","-c:a","aac","-movflags","+faststart",movie])
                length = seconds(movie,"video")
                require(abs(seconds(movie,"audio")-length) < .15 and abs(length-elapsed) < .2,
                        "粗剪拼接存在时间偏差")
                require(story_plan(script, review, assets, contract) == spec, "粗剪期间输入变化")
                rows[-1]["end"] = round(length,3)
                meta = {"title":spec["title"],"binding": key, "movie_sha256": file_hash(movie), "duration": length, "beats": rows}
                write(draft/"timeline.json", {**meta,"direction":direction})
                if plan["schema"] == "rsi-workflow/2":
                    meta.update(screening={}, responses={})
                write(draft/"watch.json", {**meta,"reviewer":"","kind":"","speed":None,"sound":None,
                    "first_drag":"","ending":"","decision":None})
                draft.rename(folder)
        meta = read(folder/"timeline.json")
        require(meta["binding"] == key and file_hash(folder/"rough.mp4") == meta["movie_sha256"], "粗剪缓存改变")
        if contract:
            require(meta.get("direction")==direction and meta["title"]==spec["title"], "粗剪缓存的导演方案或标题已改变")
        pointer = {"assets":str(assets.resolve()),"binding":key,"timeline":file_hash(folder/"timeline.json")}
        if (parent/"current.json").exists():
            previous = read(parent/"current.json")
            if contract and previous["binding"]==key:
                require(previous["timeline"]==pointer["timeline"], "当前粗剪时间表变化，请核对原件")
            if previous != pointer:
                write(parent/"history"/(digest(previous)+".json"),previous)
        write(parent/"current.json",pointer)
        from .visual_actions import compare_opening
        beats = [{"id":str(row["index"]), "start":row["start"], "end":row["end"], "still":row["still"],
                  "kind":"rough", "purpose":shot["action"], "object":shot["object"],
                  "actions":[e for t in shot.get("cut",[]) for e in t.get("events",[])]}
                 for row,shot in zip(meta["beats"], spec["rows"])]
        if plan["schema"] == "rsi-workflow/2" and not (folder/"first-view.json").exists():
            return {"status":"prepared","movie":str(folder/"rough.mp4"),"title":meta["title"],
                    "duration":meta["duration"],"next":"先独立首看，用 rough-view 保存原话，再看导演提示。"}
        return {"status":"prepared","movie":str(folder/"rough.mp4"),
                "opening_comparison":compare_opening(beats,meta["duration"]),"review":str(folder/"watch.json"),
                "timeline":str(folder/"timeline.json"), "duration":meta["duration"], "still_beats":[b["index"] for b in meta["beats"] if b["still"]],
                "next":"原速有声复看，逐段记保留、改写、删除或重排。静帧段无法验证动画。"}


def collect_assembly(root, script, review, form, *, independent=False):
    from .audience import ref
    pointer = root/"assembly"/"current.json"
    require(pointer.is_file(), "先执行 ai-review --action assembly 并完整复看")
    active = read(pointer)
    spec = story_plan(script, review, Path(active["assets"]), "rsi-workflow/2" if independent else None)
    key = digest(spec)
    require(key == active["binding"], "口播、导演方案或素材已变，重新生成全片粗剪")
    folder = pointer.parent/key
    movie, timeline, watch = (folder/name for name in ("rough.mp4","timeline.json","watch.json"))
    meta, row = read(timeline), read(watch)
    require(file_hash(timeline) == active["timeline"] and file_hash(movie) == meta["movie_sha256"]
            and all(row.get(k) == meta[k] for k in ("binding","movie_sha256","duration"))
            and meta["binding"] == key and len(row["beats"]) == len(meta["beats"]) == len(spec["rows"]),
            "粗剪复看与当前素材不匹配")
    if independent:
        from .shot_direction import direction_plan
        require(meta["direction"]==direction_plan(spec["rows"]) and meta["title"]==spec["title"],
                "粗剪方案与当前稿不同")
    for name, path in (("粗剪", movie), ("粗剪指针",pointer), ("粗剪时间线",timeline), ("粗剪观察",watch)):
        form["evidence"][name] = ref(path)
    form["evidence"].update({"粗剪输入/"+k:v for k,v in spec["files"].items()})
    complete = (row.get("kind") in ("human","model_av") and has_text(row.get("reviewer"))
                and type(row.get("speed")) in (int,float) and row["speed"] == 1 and row.get("sound") is True
                and has_text(row.get("first_drag")) and has_text(row.get("ending"))
                and row.get("decision") in ("keep","revise"))
    if independent:
        check_reading(root, script, review, form)
        check_watch(folder, meta, row, form)
    revise = []
    for beat, expected in zip(row["beats"], meta["beats"]):
        require(all(beat.get(k) == expected[k] for k in ("index","paragraphs","start","end","still")),
                "复看区间必须与全部粗剪场景逐一对应")
        complete = complete and has_text(beat.get("observation")) and beat.get("decision") in (
            "keep","rewrite","remove","reorder","redesign")
        if beat.get("decision") != "keep":
            revise.append(beat["index"])
    if independent:
        require(row["decision"] != "keep" or not revise, "退回的场景不能整片保留")
    value = int(not revise and row.get("decision") == "keep") if complete else None
    observe(form, "assembly", value, "粗剪观察", "watch.json",
            f"需返修的场景 {revise}。粗剪只判断叙事和声画安排，正式声音与实际成片另验。")
    # Keep each submitted observation even if the editor later revises the file.
    write(folder/"history"/(digest(row)+".json"), row)


def first_impression(workflow, script, source_path, *, rough):
    """Capture original answers before exposing director notes. No approval is recorded here."""
    from .cut_review import locked
    from .rsi_workflow import load
    from .portable import narration
    from .audience import coverage
    root, plan, _ = load(workflow)
    require(plan["schema"] == "rsi-workflow/2", "首读与粗剪原话使用新版工作流")
    with locked(root):
        if rough:
            active = read(root/"assembly/current.json")
            folder = root/"assembly"/active["binding"]
            meta = read(folder/"timeline.json")
            require(file_hash(folder/"timeline.json") == active["timeline"] and
                    meta["movie_sha256"] == file_hash(folder/"rough.mp4"), "粗剪已变化")
            path = folder/"first-view.json"
            blank = dict(movie_sha256=meta["movie_sha256"], input="title_and_movie",
                         intervals=[dict(start=None, end=None, sound=None, speed=None, observation="")])
            material = dict(title=meta["title"], movie=str(folder/"rough.mp4"))
        else:
            require(script and script.is_file(), "首读需要 --script")
            title, body = narration(script)
            material = dict(title=title, body="\n\n".join(body))
            path = root/"readings"/(file_hash(script)+".json")
            blank = dict(input_sha256=digest(material))
        blank.update(reviewer="", kind="", answer="", attention="", issues=[])
        if not source_path:
            return {"input": material, "template": blank,
                    "prompt":"凭记忆讲给朋友听。最记得什么？哪里想继续、跳过或没听懂？不要替作者补充。"}
        raw = read(source_path)
        require(isinstance(raw, dict) and all(has_text(raw.get(k)) for k in ("reviewer","answer","attention"))
                and raw.get("kind") in (("human","model_av") if rough else ("human","model_text")),
                "需独立审阅者、复述原话和注意力变化")
        require(not any(k in raw for k in ("passed","decision","responses","director","correct")), "首次观察不负责放行")
        if rough:
            require(coverage(raw, meta["duration"], meta["movie_sha256"]) and not raw.get("sampled"),
                    "需要同版完整有声观看，采样结果单独保留")
            watch = read(folder/"watch.json")
            require(path.exists() or (not watch.get("decision") and all(not b.get("decision") for b in watch["beats"])),
                    "请先独立首看，再填写导演决定")
        else:
            require(raw.get("input_sha256") == blank["input_sha256"], "首读对应的正文或标题已变")
        issues = raw.get("issues")
        require(isinstance(issues, list) and all(isinstance(i, dict) and has_text(i.get("problem"))
                and has_text(i.get("locator")) for i in issues), "疑点逐项记录 locator 和 problem")
        require(not path.exists() or read(path) == raw, "原始回答已登记，不能覆盖")
        if not path.exists():
            write(path, raw)
            write(path.with_suffix(".sha256.json"), file_hash(path))
        require(read(path.with_suffix(".sha256.json")) == file_hash(path), "原始回答已改变")
        return {"status":"observed","record":str(path),"issues":list(range(1,len(issues)+1)),
                "response_in":str(folder/"watch.json") if rough else "审稿表 preproduction.responses"}


def check_impression(path, responses, form, name):
    from .audience import ref
    seal = path.with_suffix(".sha256.json")
    require(path.is_file() and seal.is_file() and file_hash(path) == read(seal), f"先登记同版{name}原话")
    data = read(path)
    if form is not None:
        form["evidence"][name] = ref(path)
        form["evidence"][name+"指纹"] = ref(seal)
    require(isinstance(responses,dict) and set(responses)=={str(i+1) for i in range(len(data["issues"]))},
            f"{name}疑点须按原始编号逐项处理")
    for i, item in responses.items():
        require(isinstance(item,dict) and has_text(item.get("reason")) and
                item.get("decision") in ("dismiss","suggest","confirm"), f"{name}疑点 {i} 需复核并说明理由")
        if item["decision"] == "confirm":
            require(has_text(item.get("source")), "确认问题应定位源文件")
            require(False, f"{name}疑点 {i} 已确认，退回 {item['source']}，修源并复看新版")
    return data


def check_reading(root, script, review, form=None, *, trials=True):
    from .portable import narration
    from .audience import ref
    doc = read(review)
    pre = doc["preproduction"]
    path = root/"readings"/(file_hash(script)+".json")
    raw = check_impression(path, pre.get("responses",{}), form, "首读")
    title, body = narration(script)
    require(raw["input_sha256"] == digest(dict(title=title,body="\n\n".join(body))), "首读正文不一致")
    if not trials:
        return
    require(set(pre.get("trials",{})) == {"opening","comparison","voice"}, "需要三份试剪记录")
    # A numerical pass or an editor's paraphrase is not an original listening record.
    for key, trial in pre["trials"].items():
        src = trial.get("original", {})
        require(isinstance(src,dict) and has_text(src.get("path")), f"{key} 缺实际试剪观察原件")
        p = (review.parent/src["path"]).resolve()
        require(p != review.resolve() and p.is_file() and file_hash(p)==src.get("sha256"), f"{key} 试剪原件变化")
        observation = read(p)
        require(observation.get("media_sha256")==trial["media"]["sha256"] and
                observation.get("kind")==trial["kind"] and observation.get("reviewer")==trial["reviewer"] and
                has_text(observation.get("answer")) and observation["answer"] in trial.get("observation","")
                and all(has_text(observation.get(k)) and observation[k]==trial.get(k)
                        for k in (("first_confusion",) if key=="voice" else
                                  ("first_confusion","audio_only_answer","silent_answer"))),
                f"{key} 试剪观察须引用对应媒体的实际回答")
        if form is not None:
            form["evidence"]["原始试听/"+key] = ref(p)


def check_watch(folder, meta, row, form):
    from .audience import coverage
    from .screening import verify
    raw = check_impression(folder/"first-view.json", row.get("responses",{}), form, "粗剪首看")
    require(coverage(raw,meta["duration"],meta["movie_sha256"]), "粗剪原始首看不完整")
    require(has_text(row.get("reviewer")) and row["reviewer"].strip() != raw["reviewer"].strip(), "导演不代填独立首看")
    register = folder/"screening/register.json"
    if register.exists() or row.get("screening"):
        candidate = dict(key=meta["binding"], files={"正片.mp4":meta["movie_sha256"]},
                         machine={"duration":meta["duration"]})
        pending = verify(folder, row, candidate, rough=True)
        require(not pending, "、".join(pending))
        from .screening import evidence
        evidence(folder,row,form)
