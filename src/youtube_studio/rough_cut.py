"""Source-side rough cut observations for the next topic's pilot."""
import json
import math
import re
import subprocess
from pathlib import Path

from .core import read, require
from .pipeline import REPO


def template():
    return {"composition": "", "history_root": "", "tracks": [], "shots": [],
            "excerpts": {key: {"start": None, "end": None, "candidate_sha256": "", "reviewer": "",
                               "audio_only_answer": "", "silent_answer": "", "first_unclear_at": None}
                         for key in ("opening", "hardest_comparison")}}


def music_history(root, tracks):
    require(root.is_dir(), "找不到已交付各期简介的根目录")
    credits = []
    for path in sorted(root.glob("*/简介.txt"), reverse=True):
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        mentions = [line.strip() for line in lines if re.search(
            r"配乐|音乐|器乐|soundtrack|music|[.](?:mp3|wav|ogg)\b", line, re.I)]
        titles = [name for name in tracks if any(name.casefold() in line.casefold() for line in lines)]
        credits.append({"episode": path.parent.name, "source": str(path), "credit_lines": mentions,
                        "matching_titles": titles})
    return credits


def report(path):
    path = path.expanduser().resolve()
    plan = read(path)
    result = {"scope": "试剪源时间表与编排页面；终审另取候选实帧和实听记录", "holds": [], "missing": []}
    tracks = plan.get("tracks", [])
    require(isinstance(tracks, list) and all(isinstance(t, str) and t.strip() for t in tracks), "tracks 应填写曲名")
    for field in ("history_root", "tracks", "shots", "composition"):
        if not plan.get(field):
            result["missing"].append(field)
    if plan.get("history_root"):
        result["history"] = music_history(path.parent / plan["history_root"], tracks)
        if not result["history"]:
            result["missing"].append("历史简介")
    for shot in plan.get("shots", []):
        label = shot["id"]
        for field in ("proof", "reveal", "settled", "leave", "read_text"):
            if shot.get(field) is None or field == "proof" and not shot[field]:
                result["missing"].append(f"{label}.{field}")
        if any(shot.get(k) is None for k in ("reveal", "settled", "leave", "read_text")):
            continue
        reveal, settled, leave = (shot[k] for k in ("reveal", "settled", "leave"))
        require(all(type(t) in (int, float) and math.isfinite(t) and t >= 0 for t in (reveal, settled, leave))
                and isinstance(shot["read_text"], str), f"{label} 需填写有效秒数和必读原文")
        start = max(reveal, settled)
        seconds = leave - start
        required = max(2, sum(not c.isspace() for c in shot["read_text"]) / 6)
        result["holds"].append({"shot": label, "proof": shot.get("proof"), "read_text": shot["read_text"], "from": start, "until": leave, "seconds": round(seconds, 3),
                                "required": round(required, 3), "short": seconds < required})
    result["excerpts"] = plan.get("excerpts", {})
    for key in ("opening", "hardest_comparison"):
        excerpt = plan.get("excerpts", {}).get(key, {})
        for field in ("start", "end", "candidate_sha256", "reviewer", "audio_only_answer", "silent_answer"):
            if excerpt.get(field) in (None, ""):
                result["missing"].append(f"{key}.{field}")
    if plan.get("composition") and plan.get("shots"):
        measurements = subprocess.run(["node", str(REPO / "resources" / "rough-layout.cjs"), str(path)],
                                      capture_output=True, text=True)
        require(measurements.returncode == 0, measurements.stderr.strip() or "排版预检失败")
        result["layout"] = json.loads(measurements.stdout)
    result["status"] = "observations_only"
    return result
