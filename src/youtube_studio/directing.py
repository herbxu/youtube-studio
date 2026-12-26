"""Select continuous excerpts from the canonical script and prepare offline listening cuts."""
import math
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from .core import digest, file_hash, probe, read, require, run, write
from .rsi_evidence import has_text
from .script_review import pause_targets


def suggest(paragraphs):
    from .first_listener import shortlist
    choices = shortlist(paragraphs)
    n = len(paragraphs)
    pivot = choices[0]["paragraph"]
    opening = [1, min(3, n)]
    comparison = [max(1, pivot-1), min(n, pivot+1)]
    if comparison == opening and pivot > 1:
        comparison = [pivot, min(n, pivot+1)]
    return {"opening": opening, "comparison": comparison, "scoped_media":1,
            "voice": sorted({1, pivot, n}),
            "alternatives": choices,
            "intent": {k: {"object": "", "before": "", "action": "", "after": "", "risk": ""}
                       for k in ("opening", "comparison")}}


def windows(direction, n):
    picks = {}
    for k in ("opening", "comparison"):
        span = direction.get(k)
        require(isinstance(span, list) and len(span) == 2 and
                all(type(i) is int and 1 <= i <= n for i in span) and span[0] <= span[1],
                f"{k} 需要当前稿连续段落的首尾编号")
        picks[k] = list(range(span[0], span[1]+1))
        row = direction.get("intent", {}).get(k, {})
        require(all(has_text(row.get(f)) for f in ("object", "before", "action", "after", "risk"))
                and row["before"].strip() != row["after"].strip(), f"{k} 补充对象、前后状态、可见动作和误读风险")
    require(picks["opening"][0] == 1 and picks["opening"] != picks["comparison"],
            "开场从首段开始，不能以同一段预告代替最难比较")
    voice = direction.get("voice")
    require(isinstance(voice, list) and all(type(i) is int and 1 <= i <= n for i in voice)
            and {1, n} <= set(voice) and set(voice).intersection(picks["comparison"]),
            "代表声音须覆盖首尾和比较段")
    return {**picks, "voice": sorted(set(voice))}


def sources(review, paragraphs, title=None):
    data = review["preproduction"]
    from .pronunciation import apply_readings
    result = windows(data["direction"], len(paragraphs))
    units = [{"text": p} for p in paragraphs]
    apply_readings(units, review.get("pronunciations", []))
    specs = {k: {"paragraphs": ids, "text_sha256": digest([paragraphs[i-1] for i in ids]),
                "intent_sha256": digest(data["direction"]["intent"].get(k)),
                "readings_sha256": digest([units[i-1].get("spoken_text", paragraphs[i-1]) for i in ids]),
                "script_sha256": review["script_sha256"],
                "settings": [data["voice_profile"]["sha256"]] + (
                    [] if k == "voice" else [data["style_spec"]["sha256"]])}
            for k, ids in result.items()}
    if data["direction"].get("scoped_media")==1:
        require(has_text(title), "复用片头前须核对标题")
        pauses = pause_targets(review.get("paragraphs",[]), paragraphs)
        for k, spec in specs.items():
            spec["scope_sha256"] = digest([title, [pauses.get(i) for i in result[k]]])
    return specs


def media_duration(path, video=True):
    info = probe(path)
    streams = {s["codec_type"] for s in info["streams"] if not s.get("disposition", {}).get("attached_pic")}
    seconds = float(info["format"]["duration"])
    require("audio" in streams and (not video or "video" in streams)
            and math.isfinite(seconds) and seconds > 0, f"代表片段缺音轨、画面或有效时长 {path}")
    return seconds


def pilot(script, review_path, src, workflow):
    """Import only selected rough excerpts. Never call a provider or write a pass."""
    from .portable import narration
    from .cut_review import locked
    from .rsi_workflow import load
    root, plan, _ = load(workflow)
    if plan and plan["schema"] == "rsi-workflow/2":
        from .assembly import check_reading
        check_reading(root, script, review_path, trials=False)
    src = src.resolve()
    with locked(root):
        prior = file_hash(review_path)
        review = read(review_path)
        data = review["preproduction"]
        require(review["script_sha256"] == data["script_sha256"] == file_hash(script), "试剪计划与口播稿不一致")
        title, paragraphs = narration(script)
        selection = sources(review, paragraphs, title)
        for key in ("voice_profile", "style_spec"):
            ref = data[key]
            require(has_text(ref["path"]) and file_hash(review_path.parent/ref["path"]) == ref["sha256"],
                    f"{key} 缺文件或已变化")
        require(src == root / "excerpts" / digest(selection), "请使用当前稿 excerpts 给出的目录")
        for k in selection:
            require(read(src/(k+".json"))["source"] == selection[k], "试剪选择已变化")
        files = {k: src / (k + ".mp4" if k != "voice" else "voice.wav") for k in selection}
        hashes = {k: file_hash(p) for k, p in files.items()}
        require(hashes["opening"] != hashes["comparison"], "不能重复使用同一份试剪")
        out = root / "trials" / digest([selection, hashes])
        if not out.exists():
            out.parent.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=out.parent) as temp:
                draft = Path(temp)/"cuts"
                draft.mkdir()
                for k, p in files.items():
                    dest = draft/p.name
                    shutil.copyfile(p, dest)
                    require(file_hash(dest) == hashes[k], "试剪导入期间源文件变化")
                    media_duration(dest, k != "voice")
                    if k != "voice":
                        run(["ffmpeg", "-v", "error", "-i", dest, "-map", "0:v:0", "-c:v", "copy",
                             "-an", draft/(k+"-silent.mp4"), "-map", "0:a:0", "-vn", "-c:a", "pcm_s16le",
                             draft/(k+"-listen.wav")])
                draft.rename(out)
        history = root/"trials"/"review-history"
        for k, p in files.items():
            dest = out/p.name
            require(file_hash(dest) == hashes[k], "试剪缓存内容已变化")
            row = data["trials"][k]
            binding = {**selection[k], "media_sha256": hashes[k]}
            if row.get("binding") != binding:
                from .preproduction import template
                if row.get("binding") or row.get("observation"):
                    write(history/(digest(row)+".json"), row)
                data["trials"][k] = {**template()["trials"][k], "binding": binding, "start": 0,
                                     "end": media_duration(dest, k != "voice"),
                                     "media": {"path": str(dest), "sha256": hashes[k]}}
            if plan and plan["schema"] == "rsi-workflow/2":
                answer = out/(k+".answer.json")
                fields = ["reviewer","kind","first_confusion"]
                if k != "voice":
                    fields += ["audio_only_answer","silent_answer"]
                if not answer.exists():
                    write(answer,dict(media_sha256=hashes[k],answer="",**dict.fromkeys(fields,"")))
                raw = read(answer)
                if has_text(raw.get("answer")):
                    require(raw.get("media_sha256")==hashes[k] and all(has_text(raw.get(f)) for f in fields)
                            and not {"passed","decision"}.intersection(raw), f"{k} 请补齐该次独立观察，不预填决定")
                    trial = data["trials"][k]
                    proof = {"path":str(answer),"sha256":file_hash(answer)}
                    require(not trial.get("original",{}).get("sha256") or trial["original"]==proof,
                            f"{k} 原始观察已登记，不能覆盖")
                    if trial.get("original")!=proof:
                        trial.update({f:raw[f] for f in fields},observation=raw["answer"],original=proof,passed=None)
        require(prior == file_hash(review_path), "审稿记录已更新，停止覆盖")
        write(review_path, review)
        return {"status": "prepared", "directory": str(out), "review": str(review_path),
                "next": ("先在输出目录的 *.answer.json 保存关屏、静音、合看和实听原话。再运行同一命令导入，在审稿表判读。"
                         if plan and plan["schema"]=="rsi-workflow/2" else "在原审稿表记录实际观察。")}


def check_trials(script, report):
    from .portable import narration
    review = read(report)
    data = review["preproduction"]
    require(review["script_sha256"] == data["script_sha256"] == file_hash(script), "试剪引用了旧稿")
    title, paragraphs = narration(script)
    selection = sources(review, paragraphs, title)
    for k, spec in selection.items():
        row = data["trials"][k]
        ref = row["media"]
        path = report.parent/ref["path"]
        require(row.get("binding") == {**spec, "media_sha256": ref["sha256"]} and
                path.is_file() and file_hash(path) == ref["sha256"], f"{k} 试剪输入不一致，先重新绑定实际片段")
        require(row["start"] == 0 and type(row["end"]) in (int, float)
                and abs(row["end"] - media_duration(path, k != "voice")) < .05,
                f"{k} 须覆盖导入的连续片段")
        if k != "voice":
            require(all(has_text(row.get(f)) for f in ("audio_only_answer", "silent_answer")),
                    f"{k} 缺关屏复述或静音观察")
    require(data["trials"]["opening"]["media"]["sha256"] != data["trials"]["comparison"]["media"]["sha256"],
            "开场和最难比较重复")


def check_shots(doc):
    body = [s for u in doc["units"] for s in u["shots"] if s["kind"] not in ("cover", "outro")]
    require(body and any(s["kind"] not in ("claim", "flow", "comparison") for s in body),
            "正式画面只有文字卡，请补充实物、证据或经营动作。占位卡仅作草稿")
    for shot in body:
        if shot["kind"] in ("flow", "comparison"):
            require(shot.get("label_cues"), f'{shot["id"]} 逐项使用口播锚点，避免批量齐出')
        require(has_text(shot.get("purpose")) and shot["purpose"] != "本段论点",
                f'{shot["id"]} 缺少镜头的具体解释用途')


def excerpts(script, review_path, workflow):
    """Private, script-bound editing inputs. No charge or full-film render."""
    from .portable import narration
    from .rsi_workflow import load
    from .pronunciation import apply_readings
    from .cut_review import locked
    root, plan, _ = load(workflow)
    if plan and plan["schema"] == "rsi-workflow/2":
        from .assembly import check_reading
        check_reading(root, script, review_path, trials=False)
    review = read(review_path)
    require(review["preproduction"]["script_sha256"] == review["script_sha256"] == file_hash(script),
            "请先更新审稿记录与试剪选择")
    title, paragraphs = narration(script)
    units = [{"text": text} for text in paragraphs]
    apply_readings(units, review.get("pronunciations", []))
    specs = sources(review, paragraphs, title)
    require(all(has_text(key) for key in specs["opening"]["settings"]), "先绑定本期声音与风格的文件指纹")
    directory = root / "excerpts" / digest(specs)
    reused, needed = [], []
    with locked(root):
        pauses = pause_targets(review.get("paragraphs",[]), paragraphs)
        for k, spec in specs.items():
            items = [{"paragraph": i, **units[i-1], **({"pause_after_seconds":pauses[i]} if i in pauses else {})}
                     for i in spec["paragraphs"]]
            write(directory/(k+".json"), {"units": items, "source": spec})
            row = review["preproduction"]["trials"][k]
            ref = row.get("media", {})
            old = review_path.parent/ref.get("path", "")
            dest = directory/(k+".wav" if k == "voice" else k+".mp4")
            # A body edit does not change the opening take. Rebind and re-review in pilot().
            binding = row.get("binding") or {}
            unchanged = binding == {**spec, "media_sha256": ref.get("sha256")}
            if k == "opening" and "scope_sha256" in spec and has_text(binding.get("script_sha256")):
                unchanged = binding == {**spec, "script_sha256":binding["script_sha256"],
                                        "media_sha256":ref.get("sha256")}
            if (unchanged and
                    old.is_file() and file_hash(old) == ref.get("sha256")):
                if not dest.exists():
                    with TemporaryDirectory(dir=directory) as tmp:
                        restored = Path(tmp)/dest.name
                        shutil.copyfile(old, restored)
                        require(file_hash(restored) == ref["sha256"], "试剪复用时文件已变")
                        restored.rename(dest)
                if file_hash(dest) == ref["sha256"]:
                    reused.append(dest.name)
            if not dest.is_file():
                needed.append(dest.name)
    return {"status": "prepared", "directory": str(directory), "reused": reused, "missing": needed,
            "next": "补齐 missing 的试剪文件后做 trials，已复用的片段无需重做。" if needed else "核对现有片段后做 trials。"}
