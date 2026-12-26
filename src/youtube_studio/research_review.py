"""Validate a decision brief and recalculate the numbers used to support it."""
import ast
import operator
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def calculated(formula):
    def value(node):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            return Decimal(ast.get_source_segment(formula, node))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return OPS[type(node.op)](value(node.left), value(node.right))
        raise ValueError("算式仅支持常数和四则运算")
    return value(ast.parse(formula, mode="eval").body)


def new_brief():
    return {"choice": "", "decisive_evidence": "", "closing_question": "", "opening_quote": "",
            "opening_estimate_seconds": None, "feedback": [], "decision_date": None,
            "historical_decision_quote": "", "next_disclosure": {"material":"", "metric":"", "trigger":""},
            "claims": [], "figures": []}


def research_issues(brief, paragraphs, *, flexible=False):
    issues = []
    if not isinstance(brief, dict):
        return ["补齐选题、关键主张与研究核数台账"]
    def present(row, keys):
        return isinstance(row, dict) and all(isinstance(row.get(k), str) and row[k].strip() for k in keys)
    def position(quote):
        return next((i for i,p in enumerate(paragraphs) if isinstance(quote, str) and quote and quote in p), None)
    if not present(brief, ("choice","decisive_evidence","closing_question")):
        issues.append("填写本期问题、决定性证据和结尾回应")
    opening = brief.get("opening_quote")
    seconds = brief.get("opening_estimate_seconds")
    if flexible:
        if position(opening) is None:
            issues.append("缺少当前稿中的开场原句")
    elif position(opening) is None or type(seconds) not in (float, int) or not 0 < seconds <= 30:
        issues.append("录音前须以原句和试读时间确认开篇投资问题在30秒内")
    notes = brief.get("feedback")
    if not isinstance(notes,list) or not all(present(n,("request","check")) for n in notes):
        issues.append("作者意见须逐条关联验收条件")
    if brief.get("schema") != "editorial/2" and not present(brief.get("next_disclosure"), ("material","metric","trigger")):
        issues.append("下一次查什么材料、指标及改口条件须3/3")
    figures = brief.get("figures", [])
    ids = set()
    historical = brief.get("decision_date")
    decision = position(brief.get("historical_decision_quote"))
    if historical:
        try:
            date.fromisoformat(historical)
        except (ValueError, TypeError):
            return issues + ["历史决策日无效"]
    if historical and decision is None:
        issues.append("缺少事后披露之前作出的历史选择原句")
    if not isinstance(figures,list):
        return issues + ["关键数字台账格式错误"]
    for f in figures:
        if not present(f, ("id","object","period","unit","source","kind","value","quote")) or f["id"] in ids:
            issues.append("关键数字缺对象、期间、单位、数值、原句或唯一来源编号")
            continue
        ids.add(f["id"])
        loc = position(f["quote"])
        try:
            number = Decimal(f["value"])
            if not number.is_finite() or loc is None or f["kind"] not in ("披露","算例","推导"):
                raise ValueError
            if f["kind"] == "推导" and calculated(f["formula"]).quantize(
                    Decimal(1).scaleb(number.as_tuple().exponent), rounding=ROUND_HALF_UP) != number:
                raise ValueError
            if f["kind"] == "披露" or f.get("available") or f.get("published_at"):
                available = date.fromisoformat(f.get("published_at") or f["available"])
                if f.get("published_at") and f.get("available") and f["published_at"] != f["available"]:
                    raise ValueError
                if f.get("retrieved_at") and date.fromisoformat(f["retrieved_at"]) < available:
                    raise ValueError
                if historical and decision is not None and loc <= decision and available > date.fromisoformat(historical):
                    raise ValueError
        except (ValueError, SyntaxError, ArithmeticError, TypeError, KeyError):
            issues.append(f'{f["id"]} 数值、复算、口播定位或当时可用日期错误')
    if not figures and not brief.get("no_decision_numbers_reason"):
        issues.append("列出关键数字；纯定性主题需注明为何没有决定性数字")
    if brief.get("schema") == "editorial/2":
        return issues + editorial_issues(brief, paragraphs)
    claims = brief.get("claims")
    if not isinstance(claims,list) or not claims:
        return issues + ["缺少关键主张清单"]
    for claim in claims:
        if not present(claim,("quote","evidence_quote","source")):
            issues.append("主张须附原句、证据原句和出处")
            continue
        a,b = position(claim["quote"]),position(claim["evidence_quote"])
        refs=claim.get("figures",[])
        if a is None or b not in (a,a+1) or not isinstance(refs,list) or any(v not in ids for v in refs):
            issues.append("本段或紧接下一段应给出支持该主张的证据："+claim["quote"])
    return issues


def source_issues(sources, cutoff):
    from .rsi_evidence import has_text
    if not isinstance(sources, dict) or not sources:
        return ["缺少原始材料索引"]
    issues = []
    for key, row in sources.items():
        try:
            valid = (has_text(key) and isinstance(row, dict)
                     and row.get("kind") in ("原件", "管理层", "独立观察", "作者原文", "理论", "算例")
                     and all(has_text(row.get(k)) for k in ("title", "locator", "reference", "limit"))
                     and date.fromisoformat(row["published_at"]) <= date.fromisoformat(cutoff))
        except (TypeError, KeyError, ValueError):
            valid = False
        if not valid:
            issues.append(f"{key} 缺来源分类、原件、定位、边界或公开日超出研究日")
    return issues


def editorial_issues(brief, paragraphs):
    from .rsi_evidence import has_text
    issues = source_issues(brief.get("sources"), brief.get("as_of"))
    if issues:
        return issues
    sources = brief["sources"]
    rows = brief.get("claims")
    if not isinstance(rows, list) or not rows:
        return ["没有可核对的主张"]
    def located(text):
        return has_text(text) and any(text in p for p in paragraphs)
    def references(row):
        ids = row.get("source_ids")
        if not isinstance(ids, list) or not ids or not all(has_text(i) and i in sources for i in ids):
            return set()
        return {sources[i]["kind"] for i in ids}

    allowed = {"事实": {"原件","独立观察"}, "管理层": {"管理层"}, "作者旧判断": {"作者原文"},
               "理论": {"理论"}, "算例": {"算例"}}
    real = {"原件", "独立观察", "作者原文", "理论"}
    figures = {f["id"]: f for f in brief["figures"] if isinstance(f,dict) and has_text(f.get("id"))}
    used, kinds = set(), set()
    for i, row in enumerate(rows, 1):
        if not isinstance(row,dict) or not located(row.get("quote")) or not located(row.get("evidence_quote")):
            issues.append(f"主张 {i} 缺当前稿原句或证据句")
            continue
        kind, refs = row.get("kind"), references(row)
        if not refs or not has_text(kind) or not (
                kind in allowed and refs <= allowed[kind] or
                kind in ("判断","反解释","未知") and refs & real and "算例" not in refs):
            issues.append(f"主张 {i} 证据缺失或越界，管理层说法和算例不能代替事实")
            continue
        kinds.add(kind)
        if kind == "算例" and not located(row.get("disclosure")):
            issues.append("算例须在口播中明示")
        if kind == "作者旧判断" and not has_text(row.get("revisit")):
            issues.append("交代旧判断保留、改变或仍待验证的原因")
        ids = row.get("figures", [])
        if not isinstance(ids,list) or not all(has_text(j) and j in figures for j in ids):
            issues.append(f"主张 {i} 数字引用无效")
            continue
        for j in ids:
            f = figures[j]
            src = sources.get(f.get("source")) if has_text(f.get("source")) else None
            if (not src or f["source"] not in row["source_ids"] or
                    (kind == "算例") != (f.get("kind") == "算例") or
                    f.get("published_at") != src["published_at"]):
                issues.append(f"{j} 数字出处、公开日或算例属性不匹配")
            used.add(j)
        if brief.get("decision_date") and located(brief.get("historical_decision_quote")):
            text = "\n".join(paragraphs)
            if text.index(row["quote"]) <= text.index(brief["historical_decision_quote"]) and any(
                    sources[k]["published_at"] > brief["decision_date"] for k in row["source_ids"]):
                issues.append("历史判断引用了事后材料")
    if used != set(figures):
        issues.append("存在没有对应主张的数字")
    if not kinds & {"事实","作者旧判断","理论"} or "反解释" not in kinds or not kinds & {"判断","未知"}:
        issues.append("删去假设后需有原始依据、反解释和作者判断或尚无答案的问题")
    return issues
