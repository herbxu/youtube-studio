"""Bind a provider request to one admitted production or one explicit voice sample."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .core import Blocked, digest, read, require

_active = ContextVar("active_voice_request", default=None)


def check_request(text):
    if not text or _active.get() != digest(text):
        raise Blocked("未绑定试音或正式配音。单句走试听入口，批量请通过已绑定工作流的 Pipeline 或 batch。")


@contextmanager
def _request(unit):
    token = _active.set(digest(unit.get("spoken_text", unit["text"])))
    try:
        yield
    finally:
        _active.reset(token)


def sample(config, unit, out):
    from .aliyun_voice import speech
    with _request(unit):
        return speech(config, unit, out)


def batch(workflow, units, config):
    """One authorization for the exact ordered units. Custom renderers use the returned callable."""
    from .rsi_workflow import admit, load
    from .script_review import admit as editorial
    from .portable import narration
    from .pronunciation import apply_readings
    from .providers import speech
    if not workflow:
        raise Blocked("批量合成需指定 --workflow。局部试听可用有限样音，离线预览可用预录音。")
    admit(workflow, "voice")
    _, plan, ledger = load(workflow)
    event = next(e for e in reversed(ledger["events"]) if e["stage"] == "script")
    refs = event["form"]["artifacts"]
    script, report = (Path(refs[k]["path"]) for k in ("script", "script_review"))
    editorial(script, report)
    review = read(report)
    expected = [{"text": p} for p in narration(script)[1]]
    apply_readings(expected, review.get("pronunciations", []))
    require([u["text"] for u in units] == [u["text"] for u in expected], "配音正文与审稿段落不同")
    for u, exp in zip(units, expected):
        require(u.get("spoken_text", u["text"]) == exp.get("spoken_text", exp["text"]),
                "配音输入偏离已审读法，请在审稿记录中同步")
    if plan.get("production"):
        profile = read(event["form"]["evidence"]["voice_profile"]["path"])
        settings = config.get("settings", {})
        if config.get("provider") == "aliyun":
            require(profile.get("settings", profile) == settings, "实际合成设置与已试音配置不同")
        else:
            require(profile == config, "实际配音配置与已试音配置不同")
    # Freeze the exact request payload before delegating work to cache/worker threads.
    from copy import deepcopy
    frozen = deepcopy(config)
    allowed = {digest(u) for u in units if not u.get("audio")}

    def synthesize(unit, output, mode="final"):
        require(digest(unit) in allowed, "该段不属于本轮批量合成")
        with _request(unit):
            return speech(frozen, unit, output, mode)
    return synthesize


def provider_config(config):
    if config.get("provider") != "aliyun":
        return config
    from .aliyun_voice import endpoint
    from .storage import adapter_revision
    return {**config, "base_url": endpoint(config),
            "adapter_hash": adapter_revision(Path(__file__).with_name("aliyun_voice.py"))}


def cached_voice(cache, config, unit, render):
    from . import VERSION, providers
    from .storage import adapter_revision
    params = {"version": VERSION, "text": unit.get("spoken_text", unit["text"]),
              "delivery": unit.get("delivery","解释"), "config": config,
              "provider_code": adapter_revision(Path(providers.__file__))}
    compatible = ()
    if config.get("provider") == "aliyun" and not config.get("settings", {}).get("use_unit_delivery"):
        # The local delivery label never enters this request. Retain the legacy key for recovery.
        compatible = (params,)
        params = {**params, "delivery": "解释"}
    return cache.task("speech", params, ".wav", render, paid=config.get("provider") != "say",
                      compatible=compatible)


def selected_voice(script, report, workflow, assets=None):
    """Explicit billable action. Only the selected original units enter the shared cache."""
    import os
    import shutil
    from . import providers
    from .core import Cache, file_hash
    from .directing import excerpts
    from .local_env import default_config, load_local_env
    from .pipeline import REPO
    from .portable import narration
    from .pronunciation import apply_readings
    from .rsi_workflow import before_trial
    from .storage import runtime
    load_local_env()
    script = script.resolve()
    before_trial(workflow, script, report)
    prepared = excerpts(script, report, workflow)
    folder = Path(prepared["directory"])
    review = read(report)
    paragraphs = narration(script)[1]
    units = [{"text": text} for text in paragraphs]
    if assets and (assets/"script.json").is_file():
        units = read(assets/"script.json")["units"]
        require([u["text"] for u in units] == paragraphs, "试音必须使用同版正文")
    apply_readings(units, review.get("pronunciations", []))
    selected = sorted({u["paragraph"] for name in prepared["missing"]
                       for u in read(folder/(Path(name).stem+".json"))["units"]})
    if not selected:
        return {"status": "prepared", "paragraphs": [], "directory": str(folder),
                "cache_hits": 0, "listening": "pending"}
    require(len(selected) < len(units), "选段覆盖整稿，请收窄试音范围或使用已有录音")
    conf = read(assets/"config.json") if assets and (assets/"config.json").exists() else default_config(REPO)
    config = provider_config(conf["voice"])
    require(config.get("provider") == "aliyun", "本选段试音入口使用频道阿里音色，其他音源可导入")
    ref = review["preproduction"]["voice_profile"]
    profile = report.parent/ref["path"]
    saved = read(profile)
    require(file_hash(profile) == ref["sha256"] and
            saved.get("settings",saved) == config["settings"], "试音配置不一致")
    base = Path(os.environ.get("YOUTUBE_STUDIO_CACHE", Path.home()/".cache"/"youtube-studio"))
    cache = Cache(runtime(base.expanduser().resolve()/"projects"/digest(str(script)))/".cache")
    if assets and (assets/"request-cache").is_dir():
        cache.prior_root = assets/"request-cache"
    track = folder/"audio"
    track.mkdir(exist_ok=True)
    for i in selected:
        unit = units[i-1]
        name = f"{i:03d}.wav"
        if unit.get("audio") or (assets and (assets/name).is_file()):
            from .core import source
            raw = source(assets, unit.get("audio") or name)
        else:
            with _request(unit):
                raw = cached_voice(cache, config, unit,
                                   lambda out: providers.speech(config, unit, out, "preview"))
        dest = track/name
        if dest.exists():
            require(file_hash(raw) == file_hash(dest), "试音目录已有不同录音，请检查设置")
        else:
            shutil.copyfile(raw, dest)
    return {"status": "prepared", "paragraphs": selected, "audio": str(track),
            "cache_hits": cache.hits, "listening": "pending"}

def audition(workflow, source_path):
    """Compare supplied contextual takes or mixes offline. Never select an authoritative track."""
    import secrets
    from tempfile import TemporaryDirectory
    from .core import file_hash, run, source, write
    from .rsi_workflow import load
    from .cut_review import locked
    from .assembly import seconds
    root, _, _ = load(workflow)
    src = source_path.resolve()
    spec = read(src)
    require(spec.get("variable") in ("voice","pacing","music") and
            all(isinstance(spec.get(k),str) and spec[k].strip() for k in ("context","question")),
            "指定同段上下文、唯一比较变量及听辨问题")
    files = [source(src.parent, spec[k]) for k in ("a","b")]
    fingerprints = [file_hash(f) for f in files]
    require(fingerprints[0] != fingerprints[1], "两版声音相同")
    key = digest([spec, fingerprints])
    parent = root/"auditions"
    dest = parent/key
    with locked(root):
        if not dest.exists():
            parent.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=parent) as tmp:
                draft = Path(tmp)/"pair"
                viewer = draft/"listen"
                viewer.mkdir(parents=True)
                order = [0,1] if secrets.randbelow(2) else [1,0]
                mapping = {}
                for label,i in zip(("X","Y"),order):
                    path = files[i]
                    output = viewer/(label+".wav")
                    run(["ffmpeg","-nostdin","-v","error","-i",path,"-vn","-af",
                         "loudnorm=I=-18:TP=-1:LRA=11","-ar","48000","-ac","2",output])
                    require(file_hash(path)==fingerprints[i] and abs(seconds(output,"audio")-seconds(path,"audio"))<.2,
                            "试听源变化或音轨不完整")
                    mapping[label] = {"source":str(path),"sha256":fingerprints[i],"preview_sha256":file_hash(output)}
                write(draft/"sources.json", mapping)
                write(viewer/"listen.json", {"question":spec["question"],"context":spec["context"],
                    "variable":spec["variable"],"listener":"","kind":"","observations":{"X":"","Y":""},"choice":None})
                draft.rename(dest)
        for label,row in read(dest/"sources.json").items():
            require(file_hash(dest/"listen"/(label+".wav"))==row["preview_sha256"], "试听副本已变")
    return {"status":"prepared","listen":str(dest/"listen"),"decision":"pending",
            "next":"只听 X/Y，记录实际差异，可保留原版。试听副本不得用作母带或替代审听。"}



def blind_mix(workflow):
    """Decode the current soundtrack without narration notes, subtitles, or loudness changes."""
    from tempfile import TemporaryDirectory
    from .assembly import seconds
    from .core import file_hash, run, write
    from .cut_review import locked
    from .rsi_workflow import load
    from .screening import media
    root, _, _ = load(workflow)
    with locked(root):
        _, movie, sha, _, candidate, length = media(root,False)
        parent = root/"auditions"
        folder = parent/digest(["blind-mix/1",candidate,sha])
        if not folder.exists():
            parent.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=parent) as tmp:
                draft = Path(tmp)/"mix"
                audio = draft/"listen"/"mix.wav"
                audio.parent.mkdir(parents=True)
                run(["ffmpeg","-nostdin","-v","error","-xerror","-i",movie,
                     "-map","0:a:0","-vn","-map_metadata","-1","-map_chapters","-1","-c:a","pcm_s24le",audio])
                duration = seconds(audio,"audio")
                require(abs(duration-length)<.15 and abs(duration-seconds(movie,"audio"))<.15,
                        "解码后的整轨与原片时长不符")
                require(media(root,False)[4]==candidate and file_hash(movie)==sha,"提取期间正片已变化")
                write(draft/"sources.json",{"candidate":candidate,"movie_sha256":sha,
                      "mix_sha256":file_hash(audio),"seconds":duration})
                draft.rename(folder)
        evidence = read(folder/"sources.json")
        audio = folder/"listen"/"mix.wav"
        require(evidence["candidate"]==candidate and evidence["movie_sha256"]==sha
                and file_hash(audio)==evidence["mix_sha256"] and abs(evidence["seconds"]-length)<.15,
                "盲听副本与本轮不符")
    return {"status":"prepared","listen":str(audio),"seconds":evidence["seconds"],"decision":"pending",
            "next":"只听整轨。先记录实听内容和首次困惑、分神、数字跟不上或停顿突兀的秒点，再对照原稿、干声和配乐归因。"}
