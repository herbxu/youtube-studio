"""Collect viewer observations and custody records for v2 workflow gates."""
from datetime import datetime
from pathlib import Path

from .core import file_hash, read, require
from .cut_review import FILES, inspect_review
from .rsi_contract import PREVIEW_CHECKS, QUESTIONS


def observation_template(metric, questions=QUESTIONS):
    row = {"value": None, "evidence": ["report"], "locator": "", "note": "",
           "method": metric["method"],
           "criterion": {k: metric[k] for k in ("title", "op", "target", "unit")}}
    if metric["id"] == "expected":
        row["responses"] = {q: "" for q in questions}
    if metric["id"] == "rough_cut":
        row["responses"] = {q: {"locator": "", "answer": "", "correct": None} for q in PREVIEW_CHECKS}
    return row


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def response_count(questions, responses, *, timed=False):
    """An unanswered question is pending. An observed wrong answer can fail."""
    if not isinstance(responses, dict):
        return None
    count = 0
    for question in questions:
        row = responses.get(question)
        if not isinstance(row, dict) or not has_text(row.get("answer")) or (timed and not has_text(row.get("locator"))):
            return None
        if type(row.get("correct")) is not bool:
            return None
        count += int(row["correct"])
    return count


def observe(form, key, value, proof, locator, note):
    row = form["observations"].get(key)
    if not isinstance(row, dict):
        row = form["observations"][key] = {}
    row.update(value=value, evidence=[proof], locator=locator, note=note)
    row.setdefault("method", "读取当前候选的原始记录")


def collect_review(form, stages, root, plan_hash, questions=QUESTIONS):
    artifacts = form["artifacts"]
    package_path = Path(artifacts["package"]["path"])
    folder = package_path.parent
    require(package_path.name == "candidate.json" and Path(artifacts["review_log"]["path"]) == folder / "review.json",
            "终审须引用同轮 candidate.json 与 review.json")
    package = read(package_path)
    review = read(artifacts["review_log"]["path"])
    require(package["machine"].get("acceptance") == {"root": str(root), "plan_sha256": plan_hash},
            "候选与本期整体流程绑定不一致")
    require(package["round"] == folder.name and read(folder.parent / "current.json")["round"] == folder.name,
            "请登记当前候选轮次")
    current = folder.parent / "current.json"
    form["evidence"]["当前候选"] = {"path": str(current), "sha256": file_hash(current)}
    require(package["machine"].get("editorial", {}).get("script_sha256") == stages["script"]["artifacts"]["script"]["sha256"],
            "候选口播稿与整体审稿版本不同")
    files = package["files"]
    require(set(files) == set(FILES), "候选应恰好包含六件")
    sources = [("正片.mp4", artifacts["movie"]), ("正片.mp4", stages["export"]["artifacts"]["movie"]),
               ("封面.jpg", artifacts["cover"]), ("封面.jpg", stages["layout"]["artifacts"]["cover"]),
               ("中文字幕.zh-Hans.srt", stages["captions"]["artifacts"]["captions"])]
    for name, ref in sources:
        require(files[name] == ref["sha256"], f"{name}与本期阶段验收版本不同")
    for name in FILES:
        path = folder / "files" / name
        require(path.is_file() and not path.is_symlink() and file_hash(path) == files[name],
                f"候选六件套内容改变：{name}")
        form["evidence"]["候选/" + name] = {"path": str(path), "sha256": files[name]}
    form["evidence"]["审片表"] = artifacts["review_log"]
    if package["machine"].get("production") and (folder/"first-view.json").is_file():
        from .audience import ref
        form["evidence"]["首看原始观察"] = ref(folder/"first-view.json")
    result = inspect_review(folder, include_workflow=False)
    if package["machine"].get("direction"):
        from .screening import evidence
        evidence(folder,review,form)
        origin = review.get("first_view",{}).get("reused_from")
        if origin:
            form["evidence"]["原封面轮次的相同首看输入"] = origin
    recall = review.get("quantified", {}).get("recall", {})
    observe(form, "recall", response_count(questions, recall), "审片表", "quantified.recall", "逐题读取审阅者原话与判读")
    form["observations"]["recall"]["responses"] = recall
    form["observations"]["recall"]["expected"] = stages["brief"]["observations"]["expected"]["responses"]
    missing = result["pending"]
    issues = result["issues"]
    observe(form, "open", len(issues) if issues or not missing else None, "审片表", folder.name,
            "、".join(issues + missing) or "本轮候选实测和审阅已齐备")
    viewed = not any(item in missing + issues for item in ("连续观看", "实际听审", "首看", "首看原始观察"))
    if package["machine"].get("direction"):
        viewed = viewed and not any("听审" in m or "实听看" in m or "首看" in m for m in missing)
    coverage = {"hit": 1, "total": 1} if viewed else None
    observe(form, "viewing", coverage, "审片表", "continuous_viewing / listening", "读取本轮完整有声观看与听审区间")


def collect_delivery(form, review):
    package_path = Path(review["artifacts"]["package"]["path"])
    receipt = form["artifacts"]["delivery_receipt"]
    require(Path(receipt["path"]) == package_path.with_name("delivery.json"), "交付回执属于另一轮")
    package, data = read(package_path), read(receipt["path"])
    expected = package["files"]
    require(data["verified"] == expected, "交付回执与已审六件套不同")
    destination, backup = Path(data["directory"]).resolve(), Path(data["backup"]).resolve()
    require(destination == Path(package["destination"]).resolve() and backup.name == destination.name
            and not backup.is_relative_to(destination.parent) and not destination.is_relative_to(backup),
            "交付位置或备份位置错误")
    date = data.get("backup_date", "")
    require(has_text(date) and len(date) == 8 and datetime.strptime(date, "%Y%m%d").strftime("%Y%m%d") == date
            and backup.parent.name == "面朝北北-最终上传物-" + date, "备份日期与回执不符")
    for label, directory in (("正式包", destination), ("独立备份", backup)):
        require(directory.is_dir() and {p.name for p in directory.iterdir()} == set(FILES),
                f"{label}须恰好六件")
        for name in FILES:
            path = directory / name
            require(path.is_file() and not path.is_symlink() and file_hash(path) == expected[name],
                    f"{label}与已审版不一致：{name}")
            form["evidence"][label + "/" + name] = {"path": str(path), "sha256": expected[name]}
    form["evidence"]["回执"] = receipt
    for key, actual in (("hashes", len(expected)), ("extra", 0), ("date", 1)):
        observe(form, key, actual, "回执", str(backup), "对照候选清单核验两处实际副本和备份日期")


def collect(stage, form, stages, root, plan_hash, questions=QUESTIONS):
    observations = form["observations"]
    if stage == "brief":
        row = observations.setdefault("expected", {})
        if not isinstance(row, dict):
            return
        answers = row.get("responses")
        complete = isinstance(answers, dict) and all(has_text(answers.get(q)) for q in questions)
        row["value"] = len(questions) if complete else None
    elif stage == "layout" and "rough_cut" in observations:
        row = observations.setdefault("rough_cut", {})
        if not isinstance(row, dict):
            return
        row["value"] = response_count(PREVIEW_CHECKS, row.get("responses"), timed=True)
    elif stage == "review":
        collect_review(form, stages, root, plan_hash, questions)
    elif stage == "delivery":
        collect_delivery(form, stages["review"])
