"""Private full-length edit, built only from local media. No production or paid voice calls."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from .core import digest, file_hash, probe, read, require, run, source, write
from .rsi_evidence import has_text, observe


def check_pitch(pitch):
    require(isinstance(pitch, dict), "请在定题记录中比较讲法")
    if pitch.get("selected") == "defer":
        require(False, "选题已暂缓，不进入制作")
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


def story_plan(script, review, assets):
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
    cursor, files, rows = 1, {}, []
    for i, beat in enumerate(story, 1):
        require(isinstance(beat, dict), "场景需为对象")
        span = beat.get("paragraphs")
        require(isinstance(span, list) and len(span) == 2 and all(type(j) is int for j in span)
                and span[0] == cursor <= span[1] <= len(units), f"场景 {i} 须按顺序覆盖第 {cursor} 段起的完整口播")
        require(not {"cut","phrases"}.intersection(beat), "cut 和 phrases 由场景派生")
        if beat.get("takes"):
            require(has_text(beat.get("audio")), "导演剪辑需同段导听音或 @guide")
            shots = compile_takes(beat,units,assets,pool,i)
            for shot in shots:
                files[shot["asset"]] = {"path":str(source(assets,shot["asset"])),"sha256":shot["sha256"]}
                if shot.get("secondary_asset"):
                    other = shot["secondary_asset"]
                    files[other] = {"path":str(source(assets,other)),"sha256":shot["secondary_sha256"]}
            beat = {**beat,"visual":shots[0]["asset"],"cut":shots,
                    "phrases":[[p,normalize(units[p-1].get("spoken_text") or units[p-1]["text"])]
                               for p in range(cursor,span[1]+1)]}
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
    return {"title": title, **({"edit_engine":file_hash(Path(__file__).with_name("shot_direction.py"))}
            if any(b.get("takes") for b in rows) else {}), "script": approved["script_sha256"], "rows": rows, "files": files,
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
        check_trials(script, review)
        from .preproduction import collect
        from .audience import ref
        trial = {"artifacts":{"script_review":ref(review),"script":ref(script)}, "evidence":{}, "observations":{}}
        collect(trial)
        require(all(trial["observations"][k]["value"] == value for k,value in (("decision",1), ("trials",3))),
                "先完成同版主张和三个代表片段的实际验证")
        spec = story_plan(script, review, assets)
        key = digest(spec)
        parent = root/"assembly"
        parent.mkdir(exist_ok=True)
        folder = parent/key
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
                require(story_plan(script, review, assets) == spec, "粗剪期间输入变化")
                rows[-1]["end"] = round(length,3)
                meta = {"title":spec["title"],"binding": key, "movie_sha256": file_hash(movie), "duration": length, "beats": rows}
                direction = [{k: beat[k] for k in ("paragraphs","before","after","object","action","voice_intent","sound")} | {"takes":beat.get("takes",[])}
                             for beat in spec["rows"]]
                write(draft/"timeline.json", {**meta,"direction":direction})
                write(draft/"watch.json", {**meta,"reviewer":"","kind":"","speed":None,"sound":None,
                    "first_drag":"","ending":"","decision":None})
                draft.rename(folder)
        meta = read(folder/"timeline.json")
        require(meta["binding"] == key and file_hash(folder/"rough.mp4") == meta["movie_sha256"], "粗剪缓存改变")
        pointer = {"assets":str(assets.resolve()),"binding":key,"timeline":file_hash(folder/"timeline.json")}
        if (parent/"current.json").exists():
            previous = read(parent/"current.json")
            if previous != pointer:
                write(parent/"history"/(digest(previous)+".json"),previous)
        write(parent/"current.json",pointer)
        from .visual_actions import compare_opening
        beats = [{"id":str(row["index"]), "start":row["start"], "end":row["end"], "still":row["still"],
                  "kind":"rough", "purpose":shot["action"], "object":shot["object"],
                  "actions":[e for t in shot.get("cut",[]) for e in t.get("events",[])]}
                 for row,shot in zip(meta["beats"], spec["rows"])]
        return {"status":"prepared","movie":str(folder/"rough.mp4"),
                "opening_comparison":compare_opening(beats,meta["duration"]),"review":str(folder/"watch.json"),
                "timeline":str(folder/"timeline.json"), "duration":meta["duration"], "still_beats":[b["index"] for b in meta["beats"] if b["still"]],
                "next":"原速有声复看，逐段记保留、改写、删除或重排。静帧段无法验证动画。"}


def collect_assembly(root, script, review, form):
    from .audience import ref
    pointer = root/"assembly"/"current.json"
    require(pointer.is_file(), "先执行 ai-review --action assembly 并完整复看")
    active = read(pointer)
    spec = story_plan(script, review, Path(active["assets"]))
    key = digest(spec)
    require(key == active["binding"], "口播、导演方案或素材已变，重新生成全片粗剪")
    folder = pointer.parent/key
    movie, timeline, watch = (folder/name for name in ("rough.mp4","timeline.json","watch.json"))
    meta, row = read(timeline), read(watch)
    require(file_hash(timeline) == active["timeline"] and file_hash(movie) == meta["movie_sha256"]
            and all(row.get(k) == meta[k] for k in ("binding","movie_sha256","duration"))
            and meta["binding"] == key and len(row["beats"]) == len(meta["beats"]) == len(spec["rows"]),
            "粗剪复看与当前素材不匹配")
    for name, path in (("粗剪", movie), ("粗剪指针",pointer), ("粗剪时间线",timeline), ("粗剪观察",watch)):
        form["evidence"][name] = ref(path)
    form["evidence"].update({"粗剪输入/"+k:v for k,v in spec["files"].items()})
    complete = (row.get("kind") in ("human","model_av") and has_text(row.get("reviewer"))
                and type(row.get("speed")) in (int,float) and row["speed"] == 1 and row.get("sound") is True
                and has_text(row.get("first_drag")) and has_text(row.get("ending"))
                and row.get("decision") in ("keep","revise"))
    revise = []
    for beat, expected in zip(row["beats"], meta["beats"]):
        require(all(beat.get(k) == expected[k] for k in ("index","paragraphs","start","end","still")),
                "复看区间必须与全部粗剪场景逐一对应")
        complete = complete and has_text(beat.get("observation")) and beat.get("decision") in (
            "keep","rewrite","remove","reorder","redesign")
        if beat.get("decision") != "keep":
            revise.append(beat["index"])
    value = int(not revise and row.get("decision") == "keep") if complete else None
    observe(form, "assembly", value, "粗剪观察", "watch.json",
            f"需返修的场景 {revise}。粗剪只判断叙事和声画安排，正式声音与实际成片另验。")
    # Keep each submitted observation even if the editor later revises the file.
    write(folder/"history"/(digest(row)+".json"), row)

