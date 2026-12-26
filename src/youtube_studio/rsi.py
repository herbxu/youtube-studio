"""Run source repairs against versioned script and movie observations."""
import os
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path

from .chapters import stamp
from .core import digest, file_hash, read, require, write
from .cut_review import FILES, deliver, hashes, locked, register_cut, review_root, production_workflow
from .portable import narration
from .script_review import assess


def invoke(program, request, payload):
    command = Path(program).expanduser().resolve()
    require(command.is_file() and os.access(command, os.X_OK), "本期制作或修复程序须为可执行文件")
    write(request, payload)
    return subprocess.run([str(command), str(request.resolve())]).returncode


def repair_observations(folder, meta):
    machine=meta["machine"]
    findings=[]
    for i, difference in enumerate(machine.get("direction",{}).get("differences",[]),1):
        findings.append(dict(id=f"direction-{i}",time="粗剪与正片对照",problem=difference,
                             repair_stage="storyboard",source="story / shot_timeline",
                             criterion="对照原件与登记粗剪，修正镜头、动作或实际时间表"))
    for row in machine.get("encoded_visual", {}).get("issues", []):
        findings.append({**row, "source": "visual_contract声明的源参数", "problem": row["code"],
                         "criterion": "同一检查契约下修源、重导并复测全部实帧检查"})
    for row in machine.get("audiovisual",{}).get("issues",[]):
        source=("简介章节源" if row["file"]=="简介.txt" else
                "章节及画面编排源" if row["id"].startswith(("chapter","navigation")) else "旁白与配乐分轨")
        findings.append({**row,"source":source})
    checks=machine.get("inventory",{}).get("checks",{})
    for label,check in checks.items():
        if check["passed"]:
            continue
        obs=check["observation"]
        if label=="字幕文本与时序" and isinstance(obs,dict):
            for cue in obs.get("cues",[]):
                if cue["error"] is None or cue["error"]>.20 or not cue["text_match"] or not cue["valid_time"]:
                    findings.append({"id":f'caption-{cue["id"]}',"time":cue["start"],"source":"实测口播和字幕时间轴",
                                     "problem":cue,"criterion":"文字一致、无重叠；95%≤0.20秒且逐条报数≤0.30秒"})
            if obs.get("cues"):
                continue
        findings.append({"id":label,"time":"本期清单","source":"本期声画清单及对应源文件",
                         "problem":obs,"criterion":label})
    reviewed = read(folder/"review.json")
    director = reviewed.get("director", {})
    for row in reviewed["issues"]:
        if row.get("status")!="fixed":
            if director.get("decision") == "redesign" and row["id"] in director.get("issue_ids", []):
                row = {**row, "scope":"redesign", "direction":director}
            findings.append(row)
    from .visual_actions import affected
    for row in findings:
        if machine.get("scene_index"):
            row["recheck_locations"] = affected(machine["scene_index"], row)
        row["version"]=meta["key"]
        row["movie_sha256"]=meta["files"]["正片.mp4"]
    write(folder/"repair-observations.json",findings)
    return findings


def record_regressions(folder, current):
    """Keep the actual failing and passing movie observations together."""
    av = current["machine"].get("audiovisual", {})
    if av.get("status") != "passed":
        return
    improvements = []
    for other in sorted(folder.parent.glob("round-*")):
        if other >= folder:
            continue
        old = read(other / "candidate.json")
        prior = old["machine"].get("audiovisual", {})
        if prior.get("status") != "failed" or old["files"]["正片.mp4"] == current["files"]["正片.mp4"]:
            continue
        for field in ("navigation_samples", "chapter_audio", "numbers"):
            failures = [sample for sample in prior.get(field, []) if not sample["passed"]]
            samples = av.get(field, [])
            if failures and samples and all(row["passed"] for row in samples):
                improvements.append({"check": field, "failed_round": other.name, "failed_samples": failures,
                                     "passed_round": folder.name, "passed_samples": samples})
    write(folder / "regressions.json", improvements)



def private_repair_path(root, bundle, manifest):
    spec = read(manifest)
    master = manifest.parent / spec["master"] if spec.get("master") else None
    key = digest([hashes(bundle), file_hash(manifest), file_hash(master) if master and master.is_file() else None])
    return root / "cycle" / "repairs" / key


def repair_from_sources(bundle, manifest, machine, target):
    """Rebuild chapter copy and remux an approved master in a separate private bundle."""
    if machine.get("editorial", {}).get("status") != "passed":
        return False
    issues = [row["id"] for row in machine.get("audiovisual", {}).get("issues", [])]
    spec = read(manifest)
    fix_description = "description" in issues
    fix_mix = bool(spec.get("master") and any(key.startswith(("music-", "number-")) or key == "fade" for key in issues))
    if not (fix_description or fix_mix):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        draft = Path(tmp) / "files"
        draft.mkdir()
        for name in FILES:
            shutil.copyfile(bundle / name, draft / name)
        if fix_description:
            path = draft / "简介.txt"
            lines = path.read_text(encoding="utf-8-sig").splitlines()
            timestamp = re.compile(r"^\d+:\d\d\s+.+")
            start = next((i for i,line in enumerate(lines) if timestamp.match(line)),len(lines))
            chapters = [stamp(c["start"]) + " " + c.get("description_label", c["label"]) for c in spec["chapters"]]
            lines[start:] = chapters + [line for line in lines[start:] if not timestamp.match(line)]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if fix_mix:
            master = manifest.parent / spec["master"]
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(bundle / "正片.mp4"),
                            "-i", str(master), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(draft / "正片.mp4")], check=True)
        draft.rename(target)
    return True


def cycle(script, review, bundle, destination, manifest, repair=None, goals=None, build=None, backup_root=None, workflow=None):
    workflow = production_workflow(destination, workflow)
    if workflow:
        from .rsi_workflow import admit as admit_workflow
    root = review_root(destination)
    history = []
    seen = set()
    with locked(root / "cycle"):
        checkpoint = root / "cycle" / "checkpoint.json"
        def checkpoint_at(stage, **details):
            write(checkpoint, {"stage": stage, "script": str(script.resolve()), **details})

        last_script = None
        private = None
        while True:
            editorial = assess(script, narration(script)[1], review)
            if editorial["status"] != "passed":
                issue_key = digest(editorial)
                request = root / "cycle" / f"script-{issue_key}.json"
                pending = {"status": editorial["status"], "stage": "script", "issues": editorial["issues"],
                           "script": str(script.resolve()), "report": editorial["report"]}
                checkpoint_at("script", request=str(request))
                write(request, pending)
                if not repair or issue_key in seen:
                    return {**pending, "history": history}
                seen.add(issue_key)
                if invoke(repair, request, pending):
                    return {**pending, "stop": "脚本修复需要补充材料", "history": history}
                continue
            if workflow:
                admit_workflow(workflow, "voice", script=script, review=review)
            changed = last_script is not None and editorial["script_sha256"] != last_script
            source_manifest = read(manifest) if manifest.is_file() else {}
            stale = source_manifest.get("script_sha256") not in (None, editorial["script_sha256"])
            previous = read(checkpoint) if checkpoint.is_file() else {}
            interrupted_build = (previous.get("stage") == "build" and
                                 previous.get("source") == str(bundle.resolve()))
            if not (bundle / "正片.mp4").is_file() or interrupted_build or ((changed or stale) and build):
                require(build, "缺少完整制作结果，用 --build-with 指定本期制作程序以继续")
                request = root / "cycle" / "build.json"
                checkpoint_at("build", source=str(bundle.resolve()), request=str(request))
                code = invoke(build, request, {"stage": "build", "script": str(script.resolve()),
                              "editorial": editorial, "source": str(bundle.resolve()), "manifest": str(manifest.resolve())})
                require(code == 0, "本期制作尚未生成候选，请查看制作阶段记录")
            last_script = editorial["script_sha256"]
            if not repair and private is None:
                private = private_repair_path(root, bundle, manifest)
                if private.is_dir():
                    bundle = private
            checkpoint_at("register", source=str(bundle.resolve()))
            result = register_cut(bundle, destination, goals, script, review, manifest, workflow)
            folder = Path(result["round"])
            history.append(str(folder))
            before = read(folder / "candidate.json")
            observations=repair_observations(folder,before)
            record_regressions(folder, before)
            checkpoint_at(result["status"], round=str(folder), review=result["review"])
            if result["status"] == "reviewed":
                outcome = deliver(folder, backup_root)
                checkpoint_at(outcome["status"], round=str(folder), pending=outcome.get("pending", []))
                return {**outcome, "history": history}
            if result["status"] == "needs_repair" and not repair and private != bundle:
                if repair_from_sources(bundle, manifest, before["machine"], private):
                    bundle = private
                    continue
            if result["status"] != "needs_repair" or not repair:
                return {**result, "history": history}
            fingerprint = digest([before["files"], result["issues"], before["machine"].get("editorial")])
            if fingerprint in seen:
                return {**result, "history": history, "stop": "同一候选及问题已复验，需新的修复依据"}
            seen.add(fingerprint)
            checkpoint_at("repair", round=str(folder), request=str(folder / "repair-input.json"))
            code = invoke(repair, folder / "repair-input.json",
                          {"stage": "cut", "observations":observations, "issues": result["issues"], "review": result["review"],
                           "checks": before["machine"], "source": str(bundle.resolve()), "script": str(script.resolve())})
            if code:
                return {**result, "history": history, "stop": f"本期修复程序返回 {code}"}
