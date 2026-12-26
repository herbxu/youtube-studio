"""Cheap, structured six-file preflight before decoding or starting a renderer."""
from pathlib import Path

from .core import file_hash
from .cut_review import FILES


def preflight(folder):
    folder = Path(folder)
    issues, files = [], {}
    for name in FILES:
        f = folder / name
        if not f.is_file() or f.is_symlink() or not f.stat().st_size:
            issues.append(dict(id="package:"+name, file=name, problem="缺失、为空或符号链接", repair="恢复同版源产物；不要生成占位文件"))
        else:
            files[name] = dict(sha256=file_hash(f), bytes=f.stat().st_size)
    extras = sorted(p.name for p in folder.iterdir() if p.name not in FILES) if folder.is_dir() else []
    for name in extras:
        issues.append(dict(id="package-extra:"+name, file=name, problem="上传包多余文件", repair="在包外留档，不自动删除"))
    return dict(status="failed" if issues else "passed", files=files, issues=issues)


def compare_package(folder, workflow=None, backup=None, script=None):
    """Read-only comparison. Matching bytes grant neither approval nor publication."""
    from .audience import linked, current
    from .core import digest, read, require, StudioError

    folder = Path(folder).expanduser().resolve()
    result = preflight(folder)
    actual = {name:row["sha256"] for name,row in result["files"].items()}
    result.update(scope="inventory", changes={}, publication="not_checked")
    require(workflow or not script, "核对定稿需提供 --workflow")

    def issue(key, name, problem, repair):
        result["issues"].append(dict(id=key+":"+name,file=name,problem=problem,repair=repair))

    def compare(label, expected, observed):
        changed = [k for k in FILES if expected.get(k)!=observed.get(k)]
        result["changes"][label] = changed
        for name in changed:
            if name=="正片.mp4":
                action = "定位新剪辑，重核声画、字幕和章节时码"
            elif name=="封面.jpg":
                action = "只核对改版封面与片名承诺，保留原件并重新绑定上传包"
            else:
                action = "核对本文件与当前正片的内容和版本"
            issue(label,name,label+"与上传包版本不一致",action)

    if workflow:
        root = Path(workflow).expanduser().resolve()
        cut = linked(root)
        require(cut,"本期尚未登记候选，不能确认上传包版本")
        meta = current(cut)
        result.update(scope="candidate",candidate=meta["key"],round=meta["round"])
        compare("当前候选",meta["files"],actual)
        editorial = meta["machine"].get("editorial",{})
        sources = {Path(s).expanduser().resolve() for s in (script,editorial.get("script")) if s}
        if not editorial.get("script"):
            issue("script","script","缺少候选定稿记录","登记实际录音所用稿")
        for source in sorted(sources):
            if not source.is_file() or file_hash(source)!=editorial.get("script_sha256"):
                issue("script",source.name,"脚本与候选登记时的定稿不一致或版本缺失","找回实际录音所用稿，核对正文后再登记，不覆盖原稿")
        if editorial.get("review_digest") or meta["machine"].get("direction"):
            report = Path(editorial.get("report") or "")
            try:
                valid = report.is_file() and digest(read(report))==editorial.get("review_digest")
            except (StudioError, ValueError, OSError):
                valid = False
            if not valid:
                issue("review",report.name,"本轮审稿记录变化或缺失","找回登记记录或重审受影响的段落")
        receipt = cut/"delivery.json"
        if receipt.is_file():
            record = read(receipt)
            require(record["candidate"]==meta["key"] and record["verified"]==meta["files"],"交付回执属于另一版")
            result["scope"] = "delivery"
            if Path(record["directory"]).resolve()!=folder:
                issue("receipt","directory","当前目录与交付回执不符","核对实际交付位置及独立备份")
            recorded = Path(record["backup"]).resolve()
            if backup:
                require(Path(backup).expanduser().resolve()==recorded,"指定的备份与本轮交付回执不符")
            backup = recorded
        else:
            issue("receipt","delivery.json","当前候选尚无交付回执","先完成本轮复核与交付")
    if backup:
        target = Path(backup).expanduser().resolve()
        require(target!=folder and not target.is_relative_to(folder) and not folder.is_relative_to(target),
                "请提供独立的同一期六件套备份目录")
        result["backup"] = str(target)
        other = preflight(target)
        compare("备份",{k:v["sha256"] for k,v in other["files"].items()},actual)
        for row in other["issues"]:
            issue("backup",row["file"],"备份"+row["problem"],row["repair"])
        if not workflow:
            result["scope"] = "backup"
    result["status"] = "failed" if result["issues"] else "passed"
    result["delivery_verified"] = result["scope"]=="delivery" and not result["issues"]
    result["recheck"] = list(dict.fromkeys(i["repair"] for i in result["issues"]))
    return result
