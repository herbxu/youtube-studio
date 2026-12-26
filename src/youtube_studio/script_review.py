"""Admission record for an exact editorial script, before recording or synthesis."""
from .research_review import new_brief, research_issues
from .core import digest, file_hash, read, require, number

CRITERIA = {
    "decision": "开头给出要做的投资选择，结尾按相同条件作答",
    "evidence": "关键判断紧跟可核对证据，区分对象、期间、单位与来源",
    "alternative": "最有力的另一种解释和材料的边界",
    "as_of": "当时可知信息与事后检验分开",
    "deletion": "删掉这段会损失哪一步推理、证据或选择，能否接回开头",
    "next": "下一步查哪项披露或用什么反例检验，什么结果会改变决定",
}


def review_path(script):
    return script.with_suffix(".review.json")


EDITORIAL = {
    "gain": "观众新知道了什么，引用一个可复述的发现",
    "depth": "哪个原始细节改变了理解，最强反解释能解释到哪里",
    "author": "删掉作者后损失哪项独立判断，原判断为何保留、修改或待定",
    "support": "去掉假设后，哪一条真实证据仍支持结论",
    "truth": "核对事实、转述、经历和推断，更换公司或对象后哪处不成立",
    "attention": "哪里会想看下去，哪里仍可能跳过，为什么",
}


def template(script, paragraphs, *, legacy=False):
    from .pronunciation import suggestions
    from .preproduction import template as preproduction_template
    from .directing import suggest
    from .assembly import beat_template
    brief = new_brief()
    if not legacy:
        brief.pop("next_disclosure")
        brief.update(schema="editorial/2", sources={}, as_of="")
    return {"script_sha256": file_hash(script), "brief": brief,
            "story": [dict(beat_template(1, len(paragraphs)), source_ids=[], rights="")],
            "preproduction": {**preproduction_template(), "direction": suggest(paragraphs), "script_sha256": file_hash(script)},
            "pronunciations": suggestions(paragraphs),
            "criteria": {key: {"question": question, "status": "pending", "quote": "", "evidence": ""}
                         for key, question in (CRITERIA if legacy else EDITORIAL).items()},
            "paragraphs": [{"id": i, "quote": p[:18], "contribution": ""}
                           for i, p in enumerate(paragraphs, 1)]}


def pause_targets(rows, paragraphs):
    targets = {}
    for i, row in enumerate(rows,1):
        if not isinstance(row,dict) or "pause_after_seconds" not in row:
            continue
        require(i<len(paragraphs), "段间停顿不能用于补片尾静音")
        require(row.get("id")==i and isinstance(row.get("quote"),str) and row["quote"].strip()
                and row["quote"] in paragraphs[i-1], "段间停顿与本稿段落不符")
        number(row["pause_after_seconds"],.2,1.5,"pause_after_seconds")
        targets[i] = row["pause_after_seconds"]
    return targets


def assess(script, paragraphs, path=None):
    path = path or review_path(script)
    if not path.is_file():
        return {"status": "needs_review", "issues": ["缺少逐项审稿记录"], "report": str(path.resolve())}
    doc = read(path)
    require(isinstance(doc, dict) and isinstance(doc.get("criteria"), dict)
            and isinstance(doc.get("paragraphs"), list), "审稿表缺少六项检查或段落列表")
    issues = research_issues(doc.get("brief"), paragraphs, flexible="story" in doc)
    current = file_hash(script)
    if doc.get("script_sha256") != current:
        issues.append("脚本已修改，须重审当前版本")
    legacy = not isinstance(doc.get("brief"), dict) or doc["brief"].get("schema") != "editorial/2"
    if not legacy:
        sources = doc["brief"].get("sources")
        if not isinstance(doc.get("story"), list) or not doc["story"]:
            issues.append("列出取材场景")
        else:
            for i, beat in enumerate(doc["story"], 1):
                refs = beat.get("source_ids") if isinstance(beat, dict) else None
                if not (isinstance(refs, list) and refs and isinstance(sources, dict)
                        and all(isinstance(k, str) and k in sources for k in refs)
                        and all(isinstance(beat.get(k), str) and beat[k].strip() for k in ("action","rights"))):
                    issues.append(f"场景 {i} 缺材料位置、画面动作或使用边界")
    for key, label in (CRITERIA if legacy else EDITORIAL).items():
        row = doc.get("criteria", {}).get(key, {})
        require(isinstance(row, dict), f"审稿条目格式错误：{label}")
        quote = row.get("quote")
        if (row.get("status") != "passed" or not isinstance(quote, str) or not quote.strip()
                or not any(quote in p for p in paragraphs) or not isinstance(row.get("evidence"), str) or not row["evidence"].strip()):
            issues.append(label)
    rows = doc.get("paragraphs", [])
    pause_targets(rows, paragraphs)
    if len(rows) != len(paragraphs) or any(
            not isinstance(row, dict) or row.get("id") != i or not isinstance(row.get("quote"), str)
            or not row["quote"].strip() or row["quote"] not in p
            or not isinstance(row.get("contribution"), str) or not row["contribution"].strip()
            for i, (row, p) in enumerate(zip(rows, paragraphs), 1)):
        issues.append("段落删除测试须逐段引用当前口播并说明独有贡献")
    return {"status": "needs_repair" if issues else "passed", "issues": issues,
            "script": str(script.resolve()), "script_sha256": current, "review_digest": digest(doc), "report": str(path.resolve())}


def admit(script, path=None):
    from .portable import narration
    result = assess(script, narration(script)[1], path)
    require(result["status"] == "passed", "配音前脚本验收：" + "；".join(result["issues"]))
    return result


def spoken_body(script):
    """One Markdown boundary for narration, chapter detection and review."""
    import re
    text = re.sub(r"<!--.*?(?:-->|\Z)", "", script.read_text(encoding="utf-8-sig"), flags=re.S)
    lines = []
    fence = None
    for line in text.splitlines():
        if fence:
            if re.fullmatch(r"\s*" + fence[0] + "{" + str(len(fence)) + r",}\s*", line):
                fence = None
            continue
        marker = re.match(r"^\s*(\x60{3,}|~{3,})", line)
        if marker:
            fence = marker[1]
            lines.append("")
        elif re.match(r"^ {0,3}#{1,6}\s+.*(?:不口播|非口播|仅供制作)", line):
            break
        else:
            lines.append(line)
    return "\n".join(lines)


def multi_chapter(script):
    import re
    return len(re.findall(r"^ {0,3}##[ \t]+", spoken_body(script), re.M)) > 1
