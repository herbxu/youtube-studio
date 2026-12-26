"""Read early editorial/trial evidence from the existing script review file.

These are provenance checks, not an automated assertion of audience understanding.
Media and profile refs enter the existing ledger so changes invalidate acceptance.
"""
import math
from pathlib import Path

from .core import file_hash, read


def template():
    return {
        "script_sha256": "",
        "decision": {key: "" for key in (
            "promise", "claim", "decisive_evidence", "boundary", "alternative",
            "ending_change", "readthrough_observation")},
        "decision_supported": None, "responses": {},
        "trials": {key: {
            "media": {"path": "", "sha256": ""}, "start": None, "end": None,
            "reviewer": "", "kind": "", "method": "", "observation": "",
            "first_confusion": "", "passed": None, "original": {"path":"", "sha256":""},
            **({"audio_only_answer": "", "silent_answer": ""} if key != "voice" else {}),
        } for key in ("opening", "comparison", "voice")},
        "voice_profile": {"path": "", "sha256": ""},
        "style_spec": {"path": "", "sha256": ""},
    }


def collect(form):
    from .rsi_evidence import observe, has_text
    ref = form["artifacts"]["script_review"]
    # Historical free-form evidence cannot silently pass the new early checks.
    try:
        data = read(ref["path"]).get("preproduction", {})
    except (ValueError, AttributeError):
        data = {}
    form["evidence"]["审稿原记录"] = ref
    if not isinstance(data, dict):
        data = {}
    current = data.get("script_sha256") == form["artifacts"]["script"]["sha256"]
    decision = data.get("decision", {})
    complete = isinstance(decision, dict) and all(has_text(decision.get(k)) for k in template()["decision"])
    supported = data.get("decision_supported")
    observe(form, "decision", int(supported) if current and complete and type(supported) is bool else None,
            "审稿原记录", "preproduction.decision", "核对同版主张与证据范围；程序不代替阅读原件")

    def attach(key, source):
        if not isinstance(source, dict) or not has_text(source.get("path")):
            return False
        path = Path(source["path"]).expanduser()
        if not path.is_absolute():
            path = Path(ref["path"]).parent / path
        path = path.resolve()
        if not path.is_file() or not path.stat().st_size or file_hash(path) != source.get("sha256"):
            return False
        form["evidence"][key] = {"path": str(path), "sha256": source["sha256"]}
        return True

    ready = current
    for key in ("voice_profile", "style_spec"):
        ready = attach(key, data.get(key)) and ready
    hits = 0
    trials = data.get("trials", {})
    for key in ("opening", "comparison", "voice"):
        row = trials.get(key, {}) if isinstance(trials, dict) else {}
        if not isinstance(row, dict):
            ready = False
            continue
        media_ok = attach("试剪/" + key, row.get("media"))
        start, end = row.get("start"), row.get("end")
        timed = all(type(n) in (int, float) and math.isfinite(n) for n in (start, end))
        timed = timed and 0 <= start < end
        observed = all(has_text(row.get(k)) for k in ("reviewer", "method", "observation", "first_confusion"))
        kind = row.get("kind") in ("human", "model_av")
        # Voice identity/naturalness requires actual listening; model AV may review
        # comprehension/visuals but cannot impersonate the author's voice judgment.
        if key == "voice":
            kind = row.get("kind") == "human"
        ready = ready and media_ok and timed and observed and kind and type(row.get("passed")) is bool
        hits += int(row.get("passed") is True)
    observe(form, "trials", hits if ready else None, "审稿原记录", "preproduction.trials",
            "开场、最难比较、代表声音；缺实听/媒体/版本保持待验，模型观察不等于真人反馈")
    form["observations"]["trials"]["responses"] = trials


def checkpoints(stages):
    """A derived compact view; no second writable completion state."""
    groups = (("方向与证据", ("brief", "research", "structure", "script")),
              ("完整作品", ("voice", "storyboard", "assets", "layout", "mix", "captions", "export", "review")),
              ("交付一致", ("delivery",)), ("效果复盘", ("learning",)))
    return [{"title": title, "status": "passed" if all(stages[k]["status"] == "passed" for k in keys) else "needs_work",
             "next": next((k for k in keys if stages[k]["status"] != "passed"), None)} for title, keys in groups
            if all(k in stages for k in keys)]
