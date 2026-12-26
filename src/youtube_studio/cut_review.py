"""Private candidate rounds and promotion of the exact reviewed six files."""
import fcntl
import math
import os
import shutil
from contextlib import contextmanager
from pathlib import Path
from datetime import date
from tempfile import TemporaryDirectory

from .core import StudioError, digest, file_hash, probe, read, require, write
from .upload_backup import REQUIRED_INPUTS

FILES = (*REQUIRED_INPUTS, "封面.jpg", "标签.txt")
BASE_GOALS = ["标题和开头的问题在结尾得到回答，关键证据与口播一致",
              "连续观看时画面、字幕和声音共同说明当句，重点变化能看懂",
              "电脑播放器 1280×720 和全屏 1920×1080 实看封面及正片，短片名单行、证据可读、字幕和角标互不遮挡"]


@contextmanager
def locked(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".review.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def hashes(bundle):
    require(all((bundle / name).is_file() and not (bundle / name).is_symlink()
                and (bundle / name).stat().st_size for name in FILES), "候选缺少六件套文件或文件为空")
    return {name: file_hash(bundle / name) for name in FILES}


def issue_list(review):
    rows = review.get("issues")
    require(isinstance(rows, list), "issues 应为问题列表")
    ids = set()
    for row in rows:
        require(isinstance(row, dict) and all(isinstance(row.get(k), str) and row[k].strip()
                for k in ("id", "time", "problem", "criterion")), "每条问题需要 id、时间、现象与验收条件")
        require(row.get("file", "正片.mp4") in FILES, "file 应为受影响的交付文件名")
        require(row.get("origin_type") in (None, "author_direction", "production_miss", "review_suggestion"),
                "区分作者改方向、制作遗漏和优化建议")
        require(not row.get("family") or isinstance(row["family"], str), "同类问题应使用字符串")
        require(row["id"] not in ids, "问题 id 重复")
        ids.add(row["id"])
    return rows


def observed_issues(folder):
    review = read(folder / "review.json")
    base = read(folder / "candidate.json")
    require(review.get("candidate") == base["key"] and review.get("round") == base["round"], "审阅属于另一版")
    observed = read(folder / "findings.json") if (folder / "findings.json").is_file() else {}
    for row in issue_list(review):
        if row["id"] in observed:
            # Preserve the original problem while allowing source investigation after a blind pass.
            for k in ("origin_type", "family", "shot_id", "affected_ranges", "source","repair_stage"):
                if row.get(k) and not observed[row["id"]].get(k):
                    observed[row["id"]][k] = row[k]
        if row["id"] not in observed:
            finding = {k: row[k] for k in ("id", "time", "problem", "criterion")}
            for field in ("origin_type", "family", "shot_id", "found_in", "affected_ranges", "repair_stage"):
                if field in row:
                    finding[field] = row[field]
            if row.get("source"):
                finding["source"] = row["source"]
            finding["file"] = row.get("file", "正片.mp4")
            finding["origin"] = base["files"]
            observed[row["id"]] = finding
    if base["machine"].get("scene_index"):
        from .visual_actions import rechecks
        write(folder/"recheck-locations.json", rechecks(base["machine"]["scene_index"], observed.values()))
    write(folder / "findings.json", observed)
    return observed


def review_root(destination):
    cache = Path(os.environ.get("YOUTUBE_STUDIO_CACHE", Path.home() / ".cache/youtube-studio"))
    return cache.expanduser().resolve() / "cuts" / digest(str(destination.expanduser().resolve()))


def cut_status(destination):
    """Read the last saved checkpoints without rerunning QA or changing review records."""
    root = review_root(destination)
    state = {"destination": str(destination.expanduser().resolve()), "publication": "unrecorded"}
    checkpoint = root / "cycle" / "checkpoint.json"
    if checkpoint.is_file():
        state["cycle"] = read(checkpoint)
    if not (root / "current.json").is_file():
        return {**state, "status": "no_registered_candidate"}
    folder = root / read(root / "current.json")["round"]
    meta, review = read(folder / "candidate.json"), read(folder / "review.json")
    if (folder/"publication.json").is_file():
        from .audience import project
        state.update(publication=project(folder)["publication"])
    state["checks"] = review_status(meta,review)
    state.update(round=str(folder), candidate=meta["key"], movie_sha256=meta["files"]["正片.mp4"],
                 review=str(folder / "review.json"), issues=review["issues"],
                 continuous_viewing=review["continuous_viewing"], listening=review["listening"])
    if (folder / "delivery.json").is_file():
        from .bundle_check import compare_package
        record = read(folder/"delivery.json")
        workflow = meta["machine"].get("acceptance",{}).get("root")
        if workflow:
            try:
                check = compare_package(destination, workflow)
            except (StudioError, OSError, ValueError, KeyError) as error:
                check = {"delivery_verified":False,"error":str(error)}
            state["verification"] = check
            if not check["delivery_verified"] or check.get("candidate") != meta["key"]:
                return {**state,"status":"delivery_changed","receipt":record}
        else:
            state["verification"] = {"delivery_verified":False,"scope":"legacy_receipt"}
            if any(not Path(target).is_dir() or set(p.name for p in Path(target).iterdir())!=set(FILES)
                   or any(not (Path(target)/k).is_file() or (Path(target)/k).is_symlink() or
                          file_hash(Path(target)/k)!=v for k,v in meta["files"].items())
                   for target in (destination,record["backup"])):
                return {**state,"status":"delivery_changed","receipt":record}
        return {**state, "status": "delivered", "receipt": record}
    if (folder / "delivery-intent.json").is_file():
        return {**state, "status": "delivery_in_progress", "intent": read(folder / "delivery-intent.json")}
    return {**state, "status": "registered"}


def production_workflow(destination, workflow, *, technical_preview=False):
    """Resolve admission before a formal production starts or registers a cut."""
    root = review_root(destination)
    current = root / "current.json"
    if current.is_file():
        candidate = read(root / read(current)["round"] / "candidate.json")
        binding = candidate["machine"].get("acceptance")
        if binding:
            require(not workflow or Path(workflow).resolve() == Path(binding["root"]),
                    "同一交付目标已绑定其他验收流程")
            from .rsi_workflow import load
            location, plan, _ = load(binding["root"])
            require(digest(plan) == binding["plan_sha256"], "已绑定的整体验收目标变化")
            return location
        if candidate["machine"].get("editorial", {}).get("status") != "technical_preview":
            return workflow  # Existing, previously unbound production.
    require(workflow or technical_preview, "新正式制作须先 ai-review --action init 并指定 --workflow；配音前脚本和观众目标均须验收")
    return workflow


def stage(root, bundle, destination, goals, qa, signature, workflow=None):
    if workflow:
        from .rsi_workflow import load as load_workflow
        location, plan, _ = load_workflow(workflow)
        if plan.get("production"):
            from .rsi_workflow import admit
            from .audience import linked
            active_cut = linked(location)
            require(not active_cut or active_cut.parent == root.resolve(), "工作流已有其他交付目标")
            admit(location, "voice")
            qa = {**qa, "production": plan["production"]}
            from .rsi_contract import CREATIVE_VERSION, questions_for
            if plan["contract"]["version"] == CREATIVE_VERSION:
                qa["inventory"] = {**qa.get("inventory", {}), "questions": list(questions_for(plan))}
            from .rsi_contract import DIRECTED
            if plan["production"] == DIRECTED and plan["schema"]=="rsi-workflow/1" and not qa.get("scene_index"):
                from .visual_actions import index
                inventory = qa.get("inventory", {})
                shots = inventory.get("checks", {}).get("分镜贡献", {}).get("observation", [])
                if shots and "完整按序分镜表" not in inventory.get("pending", []):
                    qa["scene_index"] = index([{**s, "kind": s.get("kind","unknown"),
                        "end": s.get("end", shots[i+1]["start"] if i+1<len(shots) else qa["duration"])}
                        for i,s in enumerate(shots)], qa["duration"])
            if plan["schema"] == "rsi-workflow/2":
                from .shot_direction import compare_direction
                active = read(location/"assembly/current.json")
                timeline = location/"assembly"/active["binding"]/"timeline.json"
                require(file_hash(timeline) == active["timeline"], "已验收的粗剪时序表改变")
                direction = read(timeline)["direction"]
                from .visual_actions import event_windows
                event_windows(qa.get("scene_index",[]),qa["duration"])
                qa["direction"] = {"binding":active["binding"], "scenes":direction,
                                   "differences":compare_direction(direction,qa.get("scene_index",[]),qa["duration"])}
        qa = {**qa, "acceptance": {"root": str(location), "plan_sha256": digest(plan)}}
    files = hashes(bundle)
    require(qa["movie_sha256"] == files["正片.mp4"], "成片在机器检查后改变")
    destination = Path(destination).expanduser().absolute()
    with locked(root):
        active = root / "current.json"
        previous = root / read(active)["round"] if active.is_file() else None
        prior = read(previous / "candidate.json") if previous else {}
        prior_acceptance = prior.get("machine", {}).get("acceptance")
        if prior_acceptance:
            require(qa.get("acceptance", prior_acceptance) == prior_acceptance,
                    "同一交付目标不能换验收契约，请为新目标新建流程与交付位置")
            qa = {**qa, "acceptance": prior_acceptance}
        goals = list(dict.fromkeys([*BASE_GOALS, *(goals or prior.get("goals", []))]))
        require(all(isinstance(g, str) and g.strip() for g in goals), "本期目标不能为空")
        key = digest([files, goals, signature, qa])
        if previous and prior["key"] == key:
            folder = previous
            require(hashes(folder / "files") == files, "私有候选已改变，请恢复后重试")
        else:
            known = observed_issues(previous) if previous else {}
            numbers = (int(p.name[6:]) for p in root.glob("round-*") if p.name[6:].isdigit())
            folder = root / f"round-{max(numbers, default=0) + 1:03d}"
            with TemporaryDirectory(dir=root) as tmp:
                draft = Path(tmp) / "round"
                (draft / "files").mkdir(parents=True)
                for name in FILES:
                    shutil.copyfile(bundle / name, draft / "files" / name)
                require(hashes(draft / "files") == files, "复制期间候选输入发生变化")
                write(draft / "candidate.json", {"key": key, "files": files, "goals": goals,
                      "round": folder.name, "destination": str(destination), "machine": qa})
                write(draft / "findings.json", known)
                from .episode_checks import review_form
                write(draft / "review.json", {"candidate": key, "round": folder.name,
                      "goals": {g: {"status": "pending", "observation": ""} for g in goals},
                      "continuous_viewing": {"status": "pending"}, "listening": {"status": "pending"},
                      "quantified": review_form(qa.get("inventory", {})),
                      "issues": [{**{k: v for k, v in row.items() if k != "origin"}, "status": "open", "retest": ""}
                                 for row in known.values()]})
                draft.rename(folder)
            write(active, {"round": folder.name})
        if qa.get("production"):
            from .audience import attach, prepare_observation
            attach(location, folder)
            prepare_observation(folder, read(folder/"candidate.json"))
        result = inspect_review(folder)
        if prior:
            changed = [name for name in FILES if prior["files"].get(name)!=files[name]]
            result["changed_files"] = changed
            if changed==["封面.jpg"] and qa.get("direction"):
                result["recheck"] = "只更换了封面。复核可读性与标题承诺，按同版指纹引用原始首看材料，单独登记本轮判断。"
        if not (folder/"first-check.json").exists():
            from .episode_checks import first_check
            write(folder/"first-check.json",first_check(folder))
        return result


def passed(record):
    return (isinstance(record, dict) and record.get("status") == "passed"
            and isinstance(record.get("observation"), str) and bool(record["observation"].strip()))


def inspect_review(folder, *, include_workflow=True):
    candidate = read(folder / "candidate.json")
    review = read(folder / "review.json")
    require(review.get("candidate") == candidate["key"] and review.get("round") == candidate["round"], "审阅属于另一版")
    known = observed_issues(folder)
    issues = {r["id"]: r for r in issue_list(review)}
    remaining = []
    if candidate["machine"]["machine_checks"] != "passed":
        remaining.append(candidate["machine"].get("error", "机器检查未通过"))
    for key, row in known.items():
        submitted = issues.get(key, {})
        affected = row.get("file", "正片.mp4")
        changed = row["origin"][affected] != candidate["files"][affected]
        retest = submitted.get("retest")
        matches = all(submitted.get(k) == row[k] for k in ("time", "problem", "criterion"))
        if not (changed and matches and submitted.get("status") == "fixed" and isinstance(retest, str) and retest.strip()):
            remaining.append(f'{key} {row["time"]} {row["problem"]}')
    pending = []
    direction = candidate["machine"].get("direction")
    if direction:
        remaining.extend(direction["differences"])
        for finding in issues.values():
            if finding.get("repair_stage") not in ("brief","research","script","voice",
                    "storyboard","assets","layout","mix","captions","export","delivery"):
                pending.append(f'{finding["id"]} 需指定退回环节 repair_stage')
        if review.get("source_check",{}).get("decision")=="revise":
            remaining.append("原件与成片复核退回，请修正事实或镜头")
        if review.get("first_view",{}).get("continuous_viewing") == "failed":
            remaining.append("首看未通过，原始观察不能由后续勾选覆盖")
    from .rsi_contract import DIRECTED
    if candidate["machine"].get("production") == DIRECTED:
        director = review.get("director", {})
        if director.get("decision") == "redesign":
            remaining.append("导演退回整段重构，请先修源再登记新版")
    if candidate["machine"].get("production"):
        from .audience import pending_review
        pending.extend(pending_review(review, candidate))
        if review.get("screening") or (folder/"screening"/"register.json").exists():
            from .screening import verify
            pending.extend(verify(folder,review,candidate))
        proof = folder/"first-view.json"
        if not proof.is_file() or read(proof) != review.get("first_view"):
            pending.append("首看原始观察")
    acceptance = candidate["machine"].get("acceptance")
    if acceptance and include_workflow:
        from .rsi_workflow import admit as admit_workflow
        try:
            approved = admit_workflow(acceptance["root"], "release", files=candidate["files"])
            require(approved["plan_sha256"] == acceptance["plan_sha256"], "整体验收目标变化，需重新登记候选")
        except (StudioError, OSError, ValueError, KeyError) as exc:
            pending.append(f"AI 审片验收：{exc}")
    contract = candidate["machine"].get("inventory", {})
    if contract.get("schema") != 2:
        pending.append("需登记九阶段量化证据")
    else:
        from .episode_checks import manual_status
        pending.extend(contract["pending"])
        remaining.extend(name for name,m in contract["checks"].items() if not m["passed"])
        todo, failures = manual_status(contract, review.get("quantified", {}))
        pending.extend(todo)
        remaining.extend(failures)
        for finding in issues.values():
            if not finding.get("source"):
                pending.append(f'{finding["id"]} 缺修复源文件')
    av = candidate["machine"].get("audiovisual", {})
    if av.get("status") == "failed":
        remaining.extend(f'{r["time"]} {r["problem"]}' for r in av["issues"])
    elif candidate["machine"].get("chapter_checks_required") and av.get("status") != "passed":
        pending.append("逐章实片导航及旁白、配乐分轨复验")
    visual = candidate["machine"].get("encoded_visual")
    if visual:
        require(visual.get("movie_sha256") == candidate["files"]["正片.mp4"], "独立实帧检查属于另一版")
        require(visual.get("status") in ("passed", "failed") and isinstance(visual.get("issues"), list),
                "独立实帧检查缺有效状态或问题清单")
        require(visual["status"] != "passed" or not visual["issues"], "实帧报告状态与问题清单矛盾")
        if visual["status"] != "passed":
            remaining.extend([f'{r["id"]} {r["time"]}' for r in visual["issues"]] or ["独立实帧检查失败"])
    if candidate["machine"].get("editorial", {}).get("status") == "needs_repair":
        remaining.append(candidate["machine"]["editorial"]["error"])
    elif candidate["machine"].get("editorial", {}).get("status") != "passed":
        pending.append("当前口播稿的六项实质审稿")
    evidence = review.get("goals")
    require(isinstance(evidence, dict), "goals 应按目标记录观察结果")
    for goal in candidate["goals"]:
        record = evidence.get(goal)
        if isinstance(record, dict) and record.get("status") == "failed":
            remaining.append(goal)
        elif not passed(record):
            pending.append(goal)
    for field, label in (("continuous_viewing", "连续观看"), ("listening", "实际听审")):
        record = review.get(field)
        if isinstance(record, dict) and record.get("status") == "failed":
            remaining.append(label)
            continue
        if not passed(record) or (field == "continuous_viewing" and record.get("speed") != 1):
            pending.append(label)
            continue
        end = record.get("end")
        if not (record.get("start") == 0 and type(end) in (int, float) and math.isfinite(end)
                and abs(end - candidate["machine"]["duration"]) <= .05):
            pending.append(label)
    status = "reviewed"
    if remaining:
        status = "needs_repair"
    elif pending:
        status = "needs_review"
    viewing = {}
    if candidate["machine"].get("production") and "首看" in pending:
        viewing = {"first_view": {"media": str(folder/"viewer"), "response": str(folder/"first-view-input.json")}}
    return {**viewing, "status": status,
            "checks": review_status(candidate,review),
            "return_to": [{"id":r["id"],"stage":r.get("repair_stage"),"source":r.get("source")}
                          for r in issues.values() if r.get("status")!="fixed"], "round": str(folder), "movie": str(folder / "files" / "正片.mp4"),
            "review": str(folder / "review.json"), "issues": remaining, "pending": pending}


def deliver(folder, backup_root=None):
    folder = Path(folder).expanduser().resolve()
    require((folder / "candidate.json").is_file(), "请选择本次返回的审阅轮次目录")
    with locked(folder.parent):
        require(read(folder.parent / "current.json")["round"] == folder.name, "已有新版，请复验当前轮次")
        candidate = read(folder / "candidate.json")
        require(hashes(folder / "files") == candidate["files"], "审阅中的候选文件已修改")
        approval = candidate["machine"].get("editorial", {})
        if approval.get("status") == "passed" and approval.get("script"):
            from .script_review import admit
            latest = admit(Path(approval["script"]), Path(approval["report"]))
            require(latest["review_digest"] == approval["review_digest"], "脚本验收记录已修改，请重新登记")
        result = inspect_review(folder)
        if result["status"] != "reviewed":
            return result
        meta = read(folder / "candidate.json")
        dest = Path(meta["destination"]).expanduser().absolute()
        receipt = folder / "delivery-intent.json"
        configured = backup_root or os.environ.get("YOUTUBE_STUDIO_BACKUP_ROOT")
        if receipt.is_file():
            saved = read(receipt)
            require(saved["files"] == meta["files"], "交付意向版本不符")
            backup = Path(saved["backup"])
            backup_date = saved.get("backup_date") or backup.parent.name.removeprefix("面朝北北-最终上传物-")
        else:
            if not configured:
                return {**result, "status":"needs_backup", "pending":["指定独立备份根目录 --backup-root"]}
            backup_date = date.today().strftime("%Y%m%d")
            backup = Path(configured).expanduser().resolve() / ("面朝北北-最终上传物-" + backup_date) / dest.name
            require(not dest.exists(), f"交付位置已存在：{dest}")
            require(not backup.is_relative_to(dest.parent.resolve()) and not dest.resolve().is_relative_to(backup),
                    "备份须独立于本期上传目录")
            require(not backup.exists(), f"本期备份已存在：{backup}")
            write(receipt, {"backup":str(backup),"backup_date":backup_date,"files":meta["files"]})
        for target in (backup, dest):
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=target.parent) as tmp:
                    copy = Path(tmp)/"bundle"
                    copy.mkdir()
                    for name in FILES:
                        shutil.copyfile(folder/"files"/name, copy/name)
                    require(hashes(copy)==meta["files"],"六件套复制期间发生变化")
                    copy.rename(target)
            require(set(p.name for p in target.iterdir())==set(FILES) and hashes(target)==meta["files"],
                    f"交付文件与验收版本不符：{target}")
        workflow = meta["machine"].get("acceptance",{}).get("root")
        if workflow and meta["machine"].get("direction"):
            from .bundle_check import compare_package
            check = compare_package(dest, workflow, backup)
            require(check["candidate"] == meta["key"] and
                    all(i["id"]=="receipt:delivery.json" for i in check["issues"]),
                    "交付期间版本变化，请核对定稿、登记目标和备份")
        review = read(folder / "review.json")
        write(folder / "delivery.json", {"directory": str(dest), "backup": str(backup), "backup_date": backup_date,
              "verified": meta["files"], "candidate": meta["key"], "movie_sha256": meta["files"]["正片.mp4"],
              "continuous_viewing": review["continuous_viewing"], "listening": review["listening"],
              "publication": "unrecorded"})
        return {**result, "status":"delivered", "directory":str(dest),"backup":str(backup),"verified":len(FILES)}



def register_cut(source, destination, goals, script=None, review=None, manifest=None, workflow=None):
    """Apply the same review gate to a cut from an episode-specific renderer."""
    from .pipeline import inspect_movie
    workflow = production_workflow(destination, workflow)
    if workflow:
        from .rsi_workflow import admit
        admit(workflow, "voice", script=script, review=review)
    source = source.expanduser().resolve()
    from .bundle_check import preflight
    package = preflight(source)
    require(package["status"] == "passed", "六件套预检失败：" + "; ".join(r["id"] for r in package["issues"]))
    movie = source / "正片.mp4"
    before = file_hash(movie)
    try:
        qa = {**inspect_movie(movie), "machine_checks": "passed"}
    except StudioError as exc:
        qa = {"duration": float(probe(movie)["format"]["duration"]), "machine_checks": "failed", "error": str(exc)}
    qa["movie_sha256"] = before
    from .script_review import admit
    qa["editorial"] = admit(script, review) if script else {"status": "needs_review"}
    if script:
        from .script_review import multi_chapter
        qa["chapter_checks_required"] = multi_chapter(script)
    if manifest:
        if script and read(manifest).get("script_sha256") != qa["editorial"]["script_sha256"]:
            qa["editorial"] = {"status":"needs_repair", "error":"候选使用的口播版本与已审稿不同"}
        from .av_review import inspect_av
        qa["audiovisual"] = inspect_av(source, manifest, require_navigation=qa.get("chapter_checks_required", False))
        require(qa["audiovisual"]["movie_sha256"] == before, "复验期间正片已修改")
        if read(manifest).get("shot_timeline"):
            from .visual_actions import index
            timeline = read(manifest.parent/read(manifest)["shot_timeline"])
            require(timeline.get("movie_sha256") == before, "分镜时间表与当前视频不同")
            qa["scene_index"] = index(timeline["shots"], qa["duration"])
        contract = read(manifest).get("visual_contract")
        if contract:
            from .visual_audit import inspect as inspect_visual
            spec_path = manifest.parent / contract
            spec = read(spec_path)
            output = review_root(destination) / "visual" / digest([before, file_hash(spec_path), file_hash(source / "中文字幕.zh-Hans.srt")])
            qa["encoded_visual"] = inspect_visual(movie, source / "中文字幕.zh-Hans.srt", spec, output)
    from .episode_checks import inventory
    qa["inventory"] = inventory(source, manifest, script, qa["editorial"], qa)
    return stage(review_root(destination), source, destination, goals, qa, digest(["external-cut", qa]), workflow)


def review_status(meta, review):
    """Project evidence, independently of the release gate and publication receipt."""
    machine = meta["machine"]
    observations = review.get("screening",{})
    leads = [r for report in observations.values() for r in report.get("findings",[])]
    return {"machine":machine.get("machine_checks","pending"),
            "editorial":machine.get("editorial",{}).get("status","pending"),
            "model_reports":len(observations), "model_leads":len(leads),
            "unresolved_leads":sum(not r.get("decision") or not r.get("reason") for r in leads),
            "first_view":"recorded" if review.get("first_view") else "pending",
            "director":review.get("director",{}).get("decision") or "pending",
            "direction_differences":machine.get("direction",{}).get("differences"),
            "continuous_viewing":review.get("continuous_viewing",{}).get("status","pending"),
            "listening":review.get("listening",{}).get("status","pending"),
            "listening_kind":review.get("listening",{}).get("kind")}
