"""Build an upload directory from Markdown using the existing production pipeline."""
import fcntl
import os
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from .core import StudioError, digest, file_hash, read, require, source, validate_script, write
from .cut_review import review_root, stage, production_workflow
from .local_env import default_config
from .pipeline import Pipeline, REPO
from .planning import input_refs
from .upload_backup import export_cover, write_tags


def narration(path):
    from .script_review import spoken_body
    text = spoken_body(path)
    lines = text.splitlines()
    title = next((line[2:].strip() for line in lines if line.startswith("# ")), path.stem)
    paragraphs = []
    for block in re.split(r"\n\s*\n", text):
        spoken = []
        for line in block.splitlines():
            line = line.strip()
            if not line or line.startswith(("#", ">", "---")):
                continue
            line = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", line).strip()
            if not line:
                continue
            line = re.sub(r"\[([^\]]*)\]\([^)]+\)", r"\1", line)
            line = re.sub(r"^(?:[-*+] |\d+[.)] )", "", line)
            spoken.append(line.replace("**", "").replace('`', ""))
        if spoken:
            paragraphs.append(" ".join(spoken))
    require(title and paragraphs, "Markdown 需要标题和口播正文")
    return title, paragraphs


def review_markdown(script, review=None):
    from .script_review import assess
    require(script.is_file() and script.suffix.lower() == ".md", "请选择 Markdown 脚本")
    title, paragraphs = narration(script)
    from .first_listener import UNIT, UNITS_PER_MINUTE, edit_notes
    count = len(UNIT.findall(" ".join(paragraphs)))
    require(count, "没有可计时的中英文口播内容")
    # Planning estimate for this Mandarin channel. Timing after recording is authoritative.
    units_per_minute = UNITS_PER_MINUTE
    return {"editorial": assess(script, paragraphs, review), "listener":edit_notes(paragraphs), "title": title, "paragraphs": len(paragraphs), "spoken_units": count,
            "units_per_minute": units_per_minute, "estimated_seconds": round(60 * count / units_per_minute)}


def prepare(script, assets, root, readings=(), story=None, paragraph_notes=()):
    title, paragraphs = narration(script)
    config = read(assets/"config.json") if assets and (assets/"config.json").is_file() else default_config(REPO)
    if assets and (assets/"script.json").is_file():
        doc = read(assets/"script.json")
        require(paragraphs == [u["text"] for u in doc["units"]],
                "高级素材包的文案与 Markdown 不符，请同步分镜、录音和时间戳")
        doc["title"] = title
    else:
        units = []
        for index, text in enumerate(paragraphs, 1):
            shot = {"id": f"s-{index}", "kind": "claim", "purpose": "本段论点",
                    "headline": re.split(r"[。！？\n]", text, maxsplit=1)[0][:42] or title[:42]}
            if index == 1:
                shot.update(kind="cover", asset="studio-paper.png", headline=title[:10],
                            provenance={"kind": "studio-template"})
            unit = {"id": f"u-{index}", "text": text, "shots": [shot]}
            for key, suffix in (("audio", "wav"), ("words", "words.json")):
                name = f"{index:03d}.{suffix}"
                if assets and (assets/name).is_file():
                    unit[key] = name
            units.append(unit)
        doc = {"schema": "opinion-script/v1", "title": title, "units": units}
    from .pronunciation import apply_readings
    apply_readings(doc["units"], readings)
    if story is not None:
        from .shot_direction import deploy
        require(assets and story,"正式剪辑需要素材目录和导演方案")
        deploy(doc,story,assets,not (assets/"script.json").is_file())
    from .script_review import pause_targets
    for i, target in pause_targets(paragraph_notes, paragraphs).items():
        unit = doc["units"][i-1]
        require(unit.get("pause_after_seconds",target)==target, "段间停顿与素材包冲突")
        unit["pause_after_seconds"] = target
    validate_script(doc)
    refs = {ref for unit in doc["units"] for ref in input_refs(unit)}
    refs.update(filter(None, [config.get("voice", {}).get("reference_audio"),
                              config.get("style", {}).get("branding", {}).get("asset")]))
    for ref in refs:
        if ref == "studio-paper.png" and not (assets and (assets/ref).exists()):
            src = REPO/"resources/branding/studio-paper.png"
        else:
            require(assets, f"素材包缺少 {ref}")
            src = source(assets, ref)
        require(not Path(ref).is_absolute() and ".." not in Path(ref).parts, f"素材路径须为包内相对路径：{ref}")
        dest = root/ref
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    write(root/"config.json", config)
    write(root/"script.json", doc)
    return title, paragraphs


def produce(script, assets, destination, goals=None, review=None, manifest=None, technical_preview=False, workflow=None):
    from .script_review import admit
    script = script.expanduser().resolve()
    assets = assets.expanduser().resolve() if assets else None
    destination = destination.expanduser().absolute()
    require(script.is_file() and script.suffix.lower() == ".md", "请选择 Markdown 脚本")
    require(not assets or assets.is_dir(), "素材目录不存在")
    require(not destination.exists(), "上传目录已存在，请选新的输出目录")
    workflow = production_workflow(destination, workflow, technical_preview=technical_preview)
    if workflow:
        from .rsi_workflow import admit as admit_workflow
        admit_workflow(workflow, "voice", script=script, review=review)
    cache = Path(os.environ.get("YOUTUBE_STUDIO_CACHE", Path.home()/".cache"/"youtube-studio"))
    root = cache.expanduser().resolve()/"projects"/digest(str(script))
    root.mkdir(parents=True, exist_ok=True)
    with (root/".prepare.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StudioError("同一脚本正在制作") from None
        from .script_review import review_path, multi_chapter
        approved = ({"status":"technical_preview", "script_sha256":file_hash(script), "review_digest":None}
                    if technical_preview else admit(script, review))
        form_path = review or review_path(script)
        form = {} if technical_preview else read(form_path)
        require(technical_preview or digest(form) == approved["review_digest"], "准备期间审稿记录已修改")
        readings = form.get("pronunciations", [])
        story = None
        if workflow and not technical_preview:
            from .rsi_contract import DIRECTED
            from .rsi_workflow import load
            plan = load(workflow)[1]
            if plan.get("production")==DIRECTED:
                from .assembly import story_plan
                active = read(Path(workflow)/"assembly"/"current.json")
                require(assets and assets == Path(active["assets"]), "正式版素材目录与粗剪不同")
                schema = plan["schema"]
                spec = story_plan(script,form_path,assets,schema if schema=="rsi-workflow/2" else None)
                require(digest(spec)==active["binding"],
                        "正式版素材、用途或镜头与已看粗剪不同，先更新粗剪")
                story = form["story"]
        title, paragraphs = prepare(script, assets, root, readings, story, form.get("paragraphs",[]))
        require(file_hash(script) == approved["script_sha256"], "准备期间脚本已修改")
        if technical_preview:
            require(all(u.get("audio") and u.get("words") for u in read(root/"script.json")["units"]),
                    "技术候选需要逐段预录音和既有时间戳")
        else:
            shutil.copyfile(script, root/"admitted.md")
            write(root/"admitted.review.json", form)
        if story:
            posters = [assets/name for name in ("cover.jpg","cover.jpeg","cover.png") if (assets/name).is_file()]
            require(len(posters)<=1 and (posters or any(s["kind"]=="cover"
                    for u in read(root/"script.json")["units"] for s in u["shots"])),
                    "先核对正式封面与入口，避免在批量制作后才发现缺失或冲突")
        pipeline = Pipeline(root, "final", workflow=workflow)
        if assets and (assets/"request-cache").is_dir():
            pipeline.cache.prior_root = assets/"request-cache"
        pipeline.execute("verify")
        out = pipeline.output_dir
        qa = {**read(out/"qa.json"), "editorial": approved}
        from .visual_actions import index
        qa["scene_index"] = index(pipeline.timeline["shots"], qa["duration"])
        require(qa["movie_sha256"] == file_hash(out/"output.mp4"), "成片与 QA 不匹配")
        with TemporaryDirectory(dir=root) as tmp:
            bundle = Path(tmp)/"bundle"
            bundle.mkdir()
            for src, target in [("output.mp4", "正片.mp4"), ("captions.srt", "中文字幕.zh-Hans.srt")]:
                shutil.copyfile(out/src, bundle/target)
            # An explicit package poster also supports older projects without a cover shot.
            posters = [assets/name for name in ("cover.jpg", "cover.jpeg", "cover.png")
                       if assets and (assets/name).is_file()]
            require(len(posters) <= 1, "请在素材包中指定一个独立封面")
            require(posters or any(s["kind"] == "cover" for u in pipeline.doc["units"] for s in u["shots"]),
                    "请在素材包提供独立封面或添加封面分镜")
            export_cover(posters[0] if posters else out/"cover.png", bundle/"封面.jpg")
            for name, default in [("标题", title), ("简介", paragraphs[0])]:
                metadata = assets/(name+".txt") if assets else None
                if metadata and metadata.is_file():
                    shutil.copyfile(metadata, bundle/(name+".txt"))
                else:
                    (bundle/(name+".txt")).write_text(default+"\n", encoding="utf-8")
            tags = assets/"标签.txt" if assets else None
            write_tags(bundle/"标签.txt", tags.read_text(encoding="utf-8-sig") if tags and tags.is_file() else None,
                       (bundle/"标题.txt").read_text(encoding="utf-8-sig"))
            qa["chapter_checks_required"] = multi_chapter(script)
            if manifest:
                from .av_review import inspect_av
                require(read(manifest).get("script_sha256") == approved["script_sha256"], "声画清单的口播版本不符")
                qa["audiovisual"] = inspect_av(bundle, manifest, require_navigation=qa.get("chapter_checks_required", False))
            from .episode_checks import inventory
            qa["inventory"] = inventory(bundle, manifest, script, approved, qa)
            return stage(review_root(destination), bundle, destination, goals, qa, digest([qa["input_signature"], approved["review_digest"], qa.get("audiovisual")]), workflow)
