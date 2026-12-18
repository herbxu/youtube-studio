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
        return next((i for i,p in enumerate(paragraphs) if quote and quote in p), None)
    if not present(brief, ("choice","decisive_evidence","closing_question")):
        issues.append("本期选择、决定性证据和收尾问题各需一项")
    opening = brief.get("opening_quote")
    seconds = brief.get("opening_estimate_seconds")
    if flexible:
        if position(opening) is None:
            issues.append("缺少当前稿中的投资问题原句")
    elif position(opening) is None or type(seconds) not in (float, int) or not 0 < seconds <= 30:
        issues.append("录音前须以原句和试读时间确认开篇投资问题在30秒内")
    notes = brief.get("feedback")
    if not isinstance(notes,list) or not all(present(n,("request","check")) for n in notes):
        issues.append("作者意见须逐条关联验收条件")
    if not present(brief.get("next_disclosure"), ("material","metric","trigger")):
        issues.append("下一次查什么材料、指标及改口条件须3/3")
    figures = brief.get("figures", [])
    ids = set()
    historical = brief.get("decision_date")
    decision = position(brief.get("historical_decision_quote"))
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
