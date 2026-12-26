"""Evidence-bound stage gates and a versioned repair/learning ledger.

This validates measurements and their provenance. It does not claim to listen,
watch, or judge facts merely because an observer submitted a number.
"""
import math
from datetime import datetime, timezone
from pathlib import Path

from .core import StudioError, digest, file_hash, read, require, write
from .cut_review import locked
from .rsi_contract import GATES, SCOPES, VERSION, V1_DIGEST, V2_DIGEST, contract
from .rsi_contract import (DIRECTED, CREATIVE_VERSION, LEGACY_CREATIVE, production_contract,
                           previous_contract, questions_for, APPROACHES)
from .rsi_evidence import observation_template, collect


def now():
    return datetime.now(timezone.utc).isoformat()


def initialize(root, topic, *, production=False, approach="投资思考"):
    root = Path(root).expanduser().resolve()
    require(isinstance(topic, str) and topic.strip(), "需要明确选题/流程试验名称")
    with locked(root):
        require(not (root / "plan.json").exists(), "已有验收流程，未覆盖")
        plan = dict(schema="rsi-workflow/1", topic=topic, contract=contract(),
                    duration={"range": [570, 630], "reason": "常规约十分钟；首次记录前按本期论证调整，不靠变速凑长"},
                    scopes={k: {"active": True, "reason": "默认纳入；不适用时在首次记录前说明原因"} for k in SCOPES})
        if production:
            require(approach in APPROACHES, "请选择本期研究方向")
            plan.update(approach=approach, schema="rsi-workflow/2", production=DIRECTED, contract=production_contract())
            plan["duration"]["reason"] = "默认估时参考，按内容和听感决定篇幅"
        else:
            from .rough_cut import template as rough_template
            write(root / "rough-cut-plan.json", rough_template())
        write(root / "plan.json", plan)
        write(root / "ledger.json", {"plan": None, "events": [], "rules": []})
        for s in plan["contract"]["stages"]:
            write(root / "forms" / (s["id"] + ".json"), {
                **({"pitch": {"decision": "pending", "lead": "", "gain": "", "angles": [{"title": "", "conflict": "", "evidence": ""} for _ in range(2)],
                              "selected": None, "reason": "", "author_input": ""}}
                   if production and s["id"] == "brief" else {}),
                "stage": s["id"], "reviewer": "", "artifacts": {
                    name: {"path": "", "sha256": ""} for name in s["artifacts"]},
                "evidence": {"report": {"path": "", "sha256": ""}},
                "observations": {m["id"]: observation_template(m, questions_for(plan)) for m in s["metrics"]},
                "repairs": {}, "findings": [],
            })
    return {"status": "initialized", "workflow": str(root), "stages": len(plan["contract"]["stages"]),
            "next": ("先在 forms/brief.json 的 pitch 比较同题讲法。先用 first-read 保存当前稿首读，按 story 试剪，assembly 后先做 rough-view。"
                     if production else "核对plan适用范围，按forms登记本阶段源文件和实际观察")}


def load(root):
    root = Path(root).expanduser().resolve()
    plan, ledger = read(root / "plan.json"), read(root / "ledger.json")
    expected = ((plan.get("contract") == previous_contract() or
                 plan.get("contract") == production_contract() and plan.get("approach") in APPROACHES) if plan.get("production") == DIRECTED else
                plan.get("contract") == contract() or digest(plan.get("contract")) in (V1_DIGEST, V2_DIGEST))
    require((plan.get("schema") == "rsi-workflow/1" or
             (plan.get("schema") == "rsi-workflow/2" and plan.get("production") == DIRECTED)) and expected,
            "验收契约不同；保留历史流程，为新标准新建流程，不覆盖旧结论")
    require(isinstance(plan.get("topic"), str) and plan["topic"].strip(), "缺少选题")
    if plan["contract"]["version"] == VERSION:
        duration = plan.get("duration", {})
        bounds = duration.get("range")
        require(isinstance(bounds, list) and len(bounds) == 2 and all(finite(n) for n in bounds)
                and 0 < bounds[0] <= bounds[1] and isinstance(duration.get("reason"), str)
                and duration["reason"].strip(), "本期时长须有有效范围及论证理由")
    require(set(plan.get("scopes", {})) == set(SCOPES), "适用范围字段不完整")
    for key, scope in plan["scopes"].items():
        require(isinstance(scope, dict) and type(scope.get("active")) is bool
                and isinstance(scope.get("reason"), str) and scope["reason"].strip(), f"{key}需适用性及理由")
        require(scope["active"] or not scope["reason"].startswith("默认纳入"), f"{key}不适用需具体依据")
    require(ledger.get("plan") in (None, digest(plan)), "目标或标准在记录后改变；请新建流程，重新验收")
    previous = None
    for index, event in enumerate(ledger["events"], 1):
        require(event.get("sequence") == index and event.get("previous") == previous
                and event.get("id") == digest({k: v for k, v in event.items() if k != "id"}),
                "验收历史被修改或顺序断裂")
        previous = event["id"]
    return root, plan, ledger


def effective_scopes(plan, ledger):
    had_findings = any(any(f.get("kind", "error") != "optimization" for f in e["form"].get("findings", [])) or any(m["status"] == "failed" for m in e["measurements"].values())
                       for e in ledger["events"])
    return {**plan["scopes"], "repairs": {"active": had_findings,
            "reason": "历史记录存在问题，必须复验" if had_findings else "截至本轮历史无已发现问题；新增问题后自动启用复验"}}


def refs_current(refs, checksums):
    for ref in refs.values():
        path = Path(ref["path"])
        try:
            if not path.is_file():
                return False
            if path not in checksums:
                checksums[path] = file_hash(path)
        except OSError:
            return False
        if checksums[path] != ref["sha256"]:
            return False
    return True


def snapshot(refs, base):
    require(isinstance(refs, dict) and refs, "至少一项文件证据")
    result = {}
    for name, ref in refs.items():
        require(isinstance(ref, dict) and isinstance(ref.get("path"), str) and ref["path"].strip(), f"{name}缺文件路径")
        path = Path(ref["path"]).expanduser()
        path = (base / path).resolve() if not path.is_absolute() else path.resolve()
        require(path.is_file() and path.stat().st_size > 0, f"证据文件缺失或为空：{path}")
        require(file_hash(path) == ref.get("sha256"), f"证据指纹不符，重新测量：{name}")
        result[name] = {"path": str(path), "sha256": ref["sha256"]}
    return result


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def measure(spec, observation, evidence, scopes):
    if spec["scope"] and not scopes[spec["scope"]]["active"]:
        return {"status": "not_applicable", "reason": scopes[spec["scope"]]["reason"]}
    if not isinstance(observation, dict) or observation.get("value") is None:
        return {"status": "pending", "reason": "缺实测值"}
    for field in ("locator", "note", "method"):
        if not isinstance(observation.get(field), str) or not observation[field].strip():
            return {"status": "pending", "reason": f"缺{field}，须定位原句/秒点与实际观察"}
    proof = observation.get("evidence")
    if not isinstance(proof, list) or not proof or any(not isinstance(k, str) or k not in evidence for k in proof):
        return {"status": "pending", "reason": "缺可追查文件证据"}
    value, op, target = observation["value"], spec["op"], spec["target"]
    if op.startswith("ratio"):
        if not (isinstance(value, dict) and finite(value.get("hit")) and finite(value.get("total"))
                and 0 <= value["hit"] <= value["total"] and value["total"] > 0):
            return {"status": "pending", "reason": "比例须有0≤hit≤total且total>0，不能用空分母通过"}
        actual = value["hit"] / value["total"]
    else:
        if not finite(value) or (spec["unit"] not in ("LUFS", "dBTP") and value < 0):
            return {"status": "pending", "reason": "实测值须为有效数值，计数不能为负"}
        if spec["unit"] in ("处", "个", "行", "组", "份", "件", "项", "项/3项", "项/4项", "项/6项", "问/3问", "件/6件") and int(value) != value:
            return {"status": "pending", "reason": "计数须为整数"}
        actual = value
    checks = {"eq": lambda: actual == target, "min": lambda: actual >= target,
              "max": lambda: actual <= target, "range": lambda: target[0] <= actual <= target[1],
              "ratio_min": lambda: actual >= target, "ratio_max": lambda: actual <= target}
    return {"status": "passed" if checks[op]() else "failed", "value": value,
            "actual": actual, "target": target, "op": op, "unit": spec["unit"]}


def closure(old, event, key):
    """A failed observation cannot disappear when a new form omits its issue."""
    fix = event["form"].get("repairs", {}).get(key, {})
    if not all(isinstance(fix.get(k), str) and fix[k].strip() for k in ("cause", "change", "retest", "source")):
        return False
    role = fix["source"]
    before, after = old["form"]["artifacts"].get(role), event["form"]["artifacts"].get(role)
    proof = event["form"]["evidence"].get(fix["retest"])
    old_proofs = {r["sha256"] for r in old["form"]["evidence"].values()}
    if key.startswith("finding:"):
        finding = next(f for f in old["form"]["findings"] if f["id"] == key.removeprefix("finding:"))
        if role != finding["source"]:
            return False
    if key == "metric:assembly":
        prior = old["form"]["evidence"]
        current = event["form"]["evidence"]
        return (role in ("script", "script_review", "粗剪") and fix["retest"] == "粗剪观察"
                and all(current.get(k, {}).get("sha256") and
                        current[k]["sha256"] != prior.get(k, {}).get("sha256")
                        for k in ("粗剪", "粗剪观察")))
    if key == "metric:rough_cut" and role not in ("opening_preview", "comparison_preview"):
        return False
    if key == "metric:trials":
        failed_trials = ["试剪/" + k for k, v in old["form"]["observations"]["trials"]["responses"].items()
                         if v.get("passed") is False]
        if not failed_trials or not all(
                event["form"]["evidence"].get(k, {}).get("sha256") and
                event["form"]["evidence"][k]["sha256"] != old["form"]["evidence"][k]["sha256"]
                for k in failed_trials):
            return False
    if key == "metric:recall" and "responses" in old["form"]["observations"].get("recall", {}) and role != "movie":
        return False
    return bool(before and after and before["sha256"] != after["sha256"]
                and proof and proof["sha256"] not in old_proofs)


def findings_for(events):
    """Replay all observations, so removing a finding from a later form cannot erase it."""
    active = {}
    for event in events:
        for key, old in list(active.items()):
            metric_id = key.removeprefix("metric:")
            passes = event["measurements"].get(metric_id, {}).get("status") == "passed" if key.startswith("metric:") else True
            if passes and closure(old, event, key):
                del active[key]
        for key, result in event["measurements"].items():
            if result["status"] == "failed":
                active.setdefault("metric:" + key, event)
        for row in event["form"].get("findings", []):
            if row.get("kind", "error") != "optimization":
                active.setdefault("finding:" + row["id"], event)
    return active


def assess(root, gate="release", *, through=None):
    root, plan, ledger = load(root)
    require(gate in GATES, "未知验收闸门")
    result = {}
    checksums = {}
    for s in plan["contract"]["stages"]:
        events = [e for e in ledger["events"] if e["stage"] == s["id"]]
        latest = events[-1] if events else None
        row = {"title": s["title"], "status": "pending", "repair": s["repair"],
               "record": latest["id"] if latest else None, "measurements": {}, "issues": []}
        if latest:
            row["suggestions"] = [f for f in latest["form"].get("findings", []) if f.get("kind") == "optimization"]
            row["measurements"] = latest["measurements"]
            row["issues"] = list(findings_for(events))
            row["observations"] = latest["form"]["observations"]
            row["artifacts"] = latest["form"]["artifacts"]
            row["findings"] = [{"id": key, "record": old["id"],
                                "details": (old["measurements"].get(key.removeprefix("metric:"))
                                            if key.startswith("metric:") else
                                            next(f for f in old["form"]["findings"] if f["id"] == key.removeprefix("finding:")))}
                               for key, old in findings_for(events).items()]
            states = [m["status"] for m in row["measurements"].values()]
            row["status"] = "failed" if "failed" in states or row["issues"] else "pending" if "pending" in states else "passed"
            if not refs_current({**latest["form"]["artifacts"], **{"evidence:"+k:v for k,v in latest["form"]["evidence"].items()}}, checksums):
                row["status"] = "stale"
                row["reason"] = "源文件或证据已变化/丢失，需重新测量"
            if s["id"] == "delivery" and plan["contract"]["version"] != "rsi-acceptance/1" and row["status"] == "passed":
                from .cut_review import FILES
                receipt = read(latest["form"]["artifacts"]["delivery_receipt"]["path"])
                for key in ("directory", "backup"):
                    directory = Path(receipt[key])
                    if not directory.is_dir() or {p.name for p in directory.iterdir()} != set(FILES):
                        row.update(status="stale", reason="交付目录清单变化，需重新核验六件套")
            if latest["dependencies"] != {d: result[d]["record"] for d in s["dependencies"]}:
                row["status"] = "stale"
                row["reason"] = "上游验收版本变化，需复验连带影响"
        blockers = [d for d in s["dependencies"] if result[d]["status"] != "passed"]
        if blockers:
            row["status"] = "blocked"
            row["blocked_by"] = blockers
        result[s["id"]] = row
        if s["id"] == through:
            break
    ordered = list(result)
    required = ordered if through else ordered[:ordered.index(GATES[gate]) + 1]
    next_stage = next((s for s in required if result[s]["status"] != "passed"), None)
    action = None
    if next_stage:
        row = result[next_stage]
        action = {"stage": next_stage, "form": str(root / "forms" / (next_stage + ".json")),
                  "repair": row["repair"], "reason": row.get("reason", row["status"]),
                  "missing_or_failed": [k for k, m in row["measurements"].items() if m["status"] in ("pending", "failed")]}
    from .preproduction import checkpoints
    from .audience import linked, project
    cut = None
    if plan.get("production") and "export" in result:
        try:
            active = linked(root)
            cut = project(active) if active else None
        except (OSError, ValueError, KeyError, IndexError, TypeError, StudioError) as exc:
            # This is only a projection. Actual export and release still require the
            # current pointer and the bound candidate, including their fingerprints.
            cut = {"status": "unavailable", "reason": str(exc)}
    return {"current_cut": cut, "action": action, "checkpoints": checkpoints(result), "contract_version": plan["contract"]["version"], "status": "passed" if next_stage is None else "needs_work", "topic": plan["topic"],
            "workflow": str(root), "gate": gate, "next": next_stage, "stages": result,
            "instruction": ("闸门已通过；交付后另核对备份及复盘" if next_stage is None else
                            f'{next_stage}：{result[next_stage]["status"]}；返回{result[next_stage]["repair"]}'),
            "plan_sha256": digest(plan)}


def record_ready(root, directory, gate):
    """Consume the ready prefix only. Do not invoke an observer, repairer or provider."""
    root = Path(root).expanduser().resolve()
    require(Path(directory).resolve() == root/"forms", "批量登记只读取本工作流 forms")
    recorded = []
    while True:
        report = assess(root, gate, through=GATES.get(gate))
        stage = report["next"]
        if not stage or stage in recorded:
            return {**report, "recorded_stages": recorded}
        path = root/"forms"/(stage+".json")
        if not path.is_file():
            return {**report, "recorded_stages": recorded, "stop": f"缺少 {stage} 记录"}
        form = read(path)
        require(form.get("stage") == stage, "表名与记录阶段不同")
        if not str(form.get("reviewer") or "").strip():
            return {**report, "recorded_stages": recorded, "stop": f"{stage} 尚未审阅"}
        try:
            outcome = record(root, path, gate=gate, expected_stage=stage)
        except (StudioError, ValueError, KeyError, TypeError, OSError) as exc:
            return {**report, "recorded_stages": recorded, "stop": str(exc)}
        if not outcome["recorded"]:
            return {**outcome, "recorded_stages": recorded}
        recorded.append(stage)


def check_research(report, script, review):
    ref = report["stages"]["structure"]["artifacts"]["script"]
    require(Path(ref["path"]).resolve() == script.resolve() and ref["sha256"] == file_hash(script),
            "请使用登记的当前结构稿")
    brief = read(review).get("brief") or {}
    require(isinstance(brief, dict) and brief.get("schema") == "editorial/2", "旧审稿表不能用于新版制作")
    index = read(report["stages"]["research"]["artifacts"]["sources"]["path"])
    require(all(index[k] == brief.get(k) for k in ("as_of", "sources")), "研究来源已变，重核研究阶段")


def before_trial(workflow, script, review):
    from .script_review import admit
    root, plan, _ = load(workflow)
    if plan["contract"]["version"] == CREATIVE_VERSION:
        status = assess(root, through="structure")
        require(status["status"] == "passed", "试音前请先通过定题、研究与结构检查")
        check_research(status, script, review)
    return admit(script, review)


def record(root, form_path, *, gate=None, expected_stage=None):
    root, form_path = Path(root).expanduser().resolve(), Path(form_path).expanduser().resolve()
    with locked(root):
        root, plan, ledger = load(root)
        form = read(form_path)
        specs = {s["id"]: s for s in plan["contract"]["stages"]}
        require(form.get("stage") in specs, "未知阶段")
        s = specs[form["stage"]]
        if expected_stage:
            require(s["id"] == expected_stage, "阶段表在提交期间变化")
        report = assess(root, through=s["id"])
        if expected_stage:
            require(report["next"] == expected_stage, "上游记录变化，请从当前未完成阶段接续")
        def updated():
            return assess(root, gate, through=GATES[gate]) if gate else assess(root)
        require(all(report["stages"][d]["status"] == "passed" for d in s["dependencies"]), "上游尚未通过，先修复或补证据")
        require(isinstance(form.get("reviewer"), str) and form["reviewer"].strip(), "需登记实际测量/审阅者")
        required = set(s["artifacts"])
        single = False
        if plan.get("production") and s["id"] == "captions":
            from .script_review import multi_chapter
            script = Path(report["stages"]["script"]["artifacts"]["script"]["path"])
            single = not multi_chapter(script) and not plan["scopes"]["chapters"]["active"]
            if single:
                required.discard("chapter_map")
                if not form["artifacts"].get("chapter_map", {}).get("path"):
                    form["artifacts"].pop("chapter_map", None)
        require(required <= set(form.get("artifacts", {})), "缺阶段必需源文件/产物")
        if plan.get("production") and s["id"] == "script":
            # The immutable review travels with the script. Do not maintain a separate pass count.
            review_ref = form["artifacts"]["script_review"]
            if not review_ref.get("path") and form["artifacts"]["script"].get("path"):
                from .script_review import review_path
                script_path = (form_path.parent / form["artifacts"]["script"]["path"]).resolve()
                path = review_path(script_path)
                if path.is_file():
                    form["artifacts"]["script_review"] = {"path": str(path), "sha256": file_hash(path)}
        directed_cut = plan.get("production") and s["id"] in ("export", "review", "delivery")
        if directed_cut:
            from .audience import populate_refs, bind_current
            populate_refs(root, form)
        form["artifacts"] = snapshot(form["artifacts"], form_path.parent)
        form["evidence"] = snapshot(form.get("evidence"), form_path.parent)
        if directed_cut:
            bind_current(root, form)
        managed = root / "forms"
        require(all(not Path(r["path"]).is_relative_to(managed) and Path(r["path"]) not in (root/"plan.json", root/"ledger.json", form_path)
                    for r in [*form["artifacts"].values(), *form["evidence"].values()]), "提交表及状态文件不能充当自身的测量证据")
        observations = form.setdefault("observations", {})
        require(isinstance(observations, dict) and set(observations) <= {m["id"] for m in s["metrics"]}, "存在未知指标")
        require(isinstance(form.get("repairs", {}), dict)
                and all(isinstance(k, str) and isinstance(v, dict) for k,v in form.get("repairs", {}).items()),
                "repairs须按问题ID登记对象")
        if "efficiency" in form:
            require(s["id"] == "learning" and isinstance(form["efficiency"], dict), "效率记录只在learning维护")
            for key, value in form["efficiency"].items():
                require(key in ("production_minutes", "review_minutes", "author_minutes", "late_rewrites",
                                "late_rerecordings", "rerenders", "false_alarms", "regressions", "style_drifts",
                                "duplicate_paid_requests") and (value is None or finite(value) and value >= 0),
                        "效率字段须为非负实测数或null；未知不填零")
        findings = form.get("findings", [])
        require(isinstance(findings, list), "findings应为问题列表")
        ids = set()
        for f in findings:
            require(isinstance(f, dict) and all(isinstance(f.get(k), str) and f[k].strip()
                    for k in ("id", "locator", "problem", "source", "criterion")), "问题须有ID、秒点/段落、现象、源文件及复验条件")
            require(f["id"] not in ids and f["source"] in form["artifacts"], "问题ID重复或源文件未登记")
            require(f.get("kind", "error") in ("error", "comprehension", "optimization"), "未知问题类别")
            require(f.get("origin") in (None, "author_direction", "production_miss", "review_suggestion"), "未知问题来源")
            if f.get("kind") == "optimization":
                require(all(isinstance(f.get(k), str) and f[k].strip() for k in
                            ("hypothesis", "benefit", "tradeoff", "comparison")), "可选优化须说明假设、收益、代价及对照方法")
            ids.add(f["id"])
        scopes = effective_scopes(plan, ledger)
        if plan.get("production") and s["id"] == "captions" and not single:
            scopes["chapters"] = {"active": True, "reason": "本期口播含多章或已选章节导航"}
        if any(f.get("kind", "error") != "optimization" for f in findings):
            scopes["repairs"] = {"active": True, "reason": "本轮新发现问题，须复验"}
        if plan["contract"]["version"] != "rsi-acceptance/1":
            collect(s["id"], form, report["stages"], root, digest(plan), questions_for(plan))
        if plan.get("production") == DIRECTED and s["id"] == "brief":
            from .assembly import check_pitch
            check_pitch(form.get("pitch"), research=plan["contract"]["version"] == CREATIVE_VERSION)
        if plan["contract"]["version"] == CREATIVE_VERSION:
            if s["id"] == "research":
                from .research_review import source_issues
                index = read(form["artifacts"]["sources"]["path"])
                require(isinstance(index, dict), "研究材料需用来源索引")
                issues = source_issues(index.get("sources"), index.get("as_of"))
                require(not issues, "；".join(issues))
                require(any(r["kind"] not in ("管理层","算例") for r in index["sources"].values()),
                        "请补原始证据，或换题、暂缓")
            if s["id"] == "script":
                from .script_review import admit as check_script, EDITORIAL
                from .rsi_evidence import observe
                script, review = (Path(form["artifacts"][k]["path"]) for k in ("script", "script_review"))
                check_research(report, script, review)
                check_script(script, review)
                form["evidence"]["审稿原记录"] = form["artifacts"]["script_review"]
                observe(form, "six_checks", len(EDITORIAL), "审稿原记录", "criteria", "逐项引用同版原句和判读")
        if plan["contract"]["version"] in (VERSION, CREATIVE_VERSION, LEGACY_CREATIVE) and s["id"] == "script":
            from .preproduction import collect as collect_preproduction
            collect_preproduction(form)
            if plan.get("production") and form["observations"]["trials"].get("value") == 3:
                from .directing import check_trials
                from .script_review import admit as check_script
                script, report_path = (Path(form["artifacts"][k]["path"]) for k in ("script", "script_review"))
                require(script.is_file() and file_hash(script) == report["stages"]["structure"]["artifacts"]["script"]["sha256"],
                        "试剪与结构审稿引用了不同稿件")
                check_script(script, report_path)
                check_trials(script, report_path)
                if plan.get("production") == DIRECTED:
                    from .assembly import collect_assembly
                    if plan["schema"] == "rsi-workflow/2":
                        canonical = Path(report["stages"]["structure"]["artifacts"]["script"]["path"])
                        require(script.resolve() == canonical.resolve(), "请使用结构稿绑定的唯一当前口播稿")
                    collect_assembly(root, script, report_path, form, independent=plan["schema"] == "rsi-workflow/2")
            elif plan.get("production") == DIRECTED:
                form["observations"]["assembly"] = {}
        metrics_specs = s["metrics"]
        if plan["contract"]["version"] == VERSION:
            metrics_specs = [{**m, "target": plan["duration"]["range"]} if
                             m["id"] in ("estimated_duration", "duration") else m for m in metrics_specs]
        measurements = {m["id"]: measure(m, observations.get(m["id"]), form["evidence"], scopes) for m in metrics_specs}
        payload = dict(stage=s["id"], form=form, measurements=measurements,
                       dependencies={d: report["stages"][d]["record"] for d in s["dependencies"]})
        prior = next((e for e in reversed(ledger["events"]) if e["stage"] == s["id"]), None)
        if prior and all(prior[k] == v for k, v in payload.items()):
            return {**updated(), "recorded": False, "stop": "相同输入与观察，不增加空转轮次"}
        event = {**payload, "sequence": len(ledger["events"]) + 1, "at": now(),
                 "previous": ledger["events"][-1]["id"] if ledger["events"] else None}
        event["id"] = digest(event)
        ledger["plan"] = digest(plan)
        ledger["events"].append(event)
        write(root / "ledger.json", ledger)
        return {**updated(), "recorded": True}


def admit(root, gate, script=None, files=None, *, review=None):
    report = assess(root, gate, through=GATES.get(gate))
    require(report["status"] == "passed", f'整体验收未通过：{report["instruction"]}')
    root, plan, ledger = load(root)
    latest = {e["stage"]: e for e in ledger["events"]}
    if script:
        require(latest["script"]["form"]["artifacts"]["script"]["sha256"] == file_hash(script), "流程审查的脚本不是当前脚本")
        if plan.get("production") == DIRECTED:
            from .script_review import review_path
            actual = Path(review) if review else review_path(Path(script))
            require(file_hash(actual) == latest["script"]["form"]["artifacts"]["script_review"]["sha256"],
                    "提交的导演方案与全片粗剪所用审稿记录不同")
            if plan["schema"] == "rsi-workflow/2":
                bound = latest["script"]["form"]["artifacts"]
                require(Path(script).resolve() == Path(bound["script"]["path"]).resolve() and
                        actual.resolve() == Path(bound["script_review"]["path"]).resolve(), "制作须使用当前稿及已登记的审稿入口")
    if plan.get("production") and gate != "voice":
        from .audience import current, linked
        folder = linked(root)
        require(folder and current(folder)["key"] == latest["review"]["form"].get("cut"),
                "终审未绑定当前候选")
    if files:
        from .cut_review import FILES
        package = read(latest["review"]["form"]["artifacts"]["package"]["path"])
        require(set(files) == set(FILES) and package.get("files") == files, "终审流程未绑定当前六件套")
        require(latest["review"]["form"]["artifacts"]["movie"]["sha256"] == files["正片.mp4"], "终审影片与候选不同")
    return {"root": str(root), "plan_sha256": digest(plan), "gate": gate}


def rule_check(root, path):
    """Three saved observations, one fixed criterion, different holdout topic.

    Historical artifacts need not retain their original paths: the sealed event
    stores the exact observation and hashes; live checks still require current files.
    """
    root, path = Path(root).expanduser().resolve(), Path(path).expanduser().resolve()
    proposal = read(path)
    require(all(isinstance(proposal.get(k), str) and proposal[k].strip()
                for k in ("id", "hypothesis", "stage", "metric", "method_version")), "规则需ID、改进假设、阶段、指标及检查方法版本")
    _, current_plan, _ = load(root)
    known = {s["id"]: {m["id"] for m in s["metrics"]} for s in current_plan["contract"]["stages"]}
    require(proposal["stage"] in known and proposal["metric"] in known[proposal["stage"]], "规则引用未知阶段或指标")
    cases = {}
    for name in ("old", "fixed", "independent"):
        case = proposal.get(name, {})
        location = Path(case.get("workflow", "")).expanduser()
        if not location.is_absolute():
            location = path.parent / location
        _, plan, ledger = load(location)
        event = next((e for e in ledger["events"] if e["id"] == case.get("record")), None)
        require(event is not None and event["stage"] == proposal["stage"], f"{name}缺对应阶段历史记录")
        spec = next((m for s in plan["contract"]["stages"] if s["id"] == proposal["stage"]
                     for m in s["metrics"] if m["id"] == proposal["metric"]), None)
        require(spec is not None, f"{name}的验收版本没有该指标")
        obs = event["form"]["observations"].get(proposal["metric"], {})
        require(obs.get("method_version") == proposal["method_version"], "三例须使用相同版本的检查方法")
        measurement = event["measurements"][proposal["metric"]]
        effective_spec = {**spec, "target": measurement.get("target", spec["target"])}
        cases[name] = {"topic": plan["topic"], "status": measurement["status"], "spec": digest(effective_spec),
                       "artifacts": {k:v["sha256"] for k,v in event["form"]["artifacts"].items()},
                       "record": event["id"], "workflow": str(location.resolve())}
    old, fixed, independent = (cases[n] for n in ("old", "fixed", "independent"))
    valid = (old["topic"] == fixed["topic"] != independent["topic"]
             and len({c["spec"] for c in cases.values()}) == 1
             and len({digest(c["artifacts"]) for c in cases.values()}) == 3
             and [c["status"] for c in cases.values()] == ["failed", "passed", "passed"])
    decision = {"id": proposal["id"], "hypothesis": proposal["hypothesis"],
                "method_version": proposal["method_version"], "status": "validated" if valid else "candidate",
                "cases": cases, "at": now(), "note": "验证记录供规则推广审查；不自动降低标准或改写AGENTS.md"}
    with locked(root):
        _, _, ledger = load(root)
        ledger["rules"].append(decision)
        write(root / "ledger.json", ledger)
    return decision


def metrics(root):
    _, plan, ledger = load(root)
    scopes = effective_scopes(plan, ledger)
    first = {}
    for event in ledger["events"]:
        first.setdefault(event["stage"], event)
    initial = {}
    for event in ledger["events"]:
        for name, measurement in event["measurements"].items():
            if measurement["status"] in ("passed", "failed"):
                initial.setdefault((event["stage"], name), measurement["status"])
    applicable = {(s["id"], m["id"]) for s in plan["contract"]["stages"] for m in s["metrics"]
                  if not m["scope"] or scopes[m["scope"]]["active"]}
    applicable.update(initial)
    passed = sum(status == "passed" for status in initial.values())
    problems = {}
    for event in ledger["events"]:
        for finding in event["form"].get("findings", []):
            key = (event["stage"], finding["id"])
            problems.setdefault(key, {"id": finding["id"], "first_stage": event["stage"],
                                     "kind": finding.get("kind", "error"),
                                     "origin": finding.get("origin"), "root_cause": finding.get("root_cause")})
    efficiency = next((e["form"].get("efficiency") for e in reversed(ledger["events"])
                       if e["stage"] == "learning"), None)
    from .audience import linked, project
    current_cut = linked(Path(root).expanduser().resolve()) if plan.get("production") else None
    cuts = {}
    if current_cut:
        from .rsi_metrics import edit_metrics
        folders = sorted(current_cut.parent.glob("round-*"))
        cuts = {"current_cut": project(current_cut),
                "rework": edit_metrics(folders[:folders.index(current_cut)+1])}
    from .first_listener import comparison_report
    current = next((e["form"]["artifacts"]["script"] for e in reversed(ledger["events"])
                    if e["stage"] in ("structure", "script")), None)
    current_script = (file_hash(Path(current["path"])) if Path(current["path"]).is_file() else "missing") if current else None
    return {**cuts, "comparison": comparison_report(Path(root).resolve(), current_script), "topic": plan["topic"], "first_pass": {"passed": passed, "total": len(applicable),
            "measured_total": len(initial), "failed": len(initial) - passed,
            "pending": len(applicable - initial.keys())},
            "first_discoveries": list(problems.values()), "efficiency": efficiency,
            "recorded_stages": len(first), "rounds_by_stage": {
                s["id"]: sum(e["stage"] == s["id"] for e in ledger["events"]) for s in plan["contract"]["stages"]},
            "rule_decisions": ledger["rules"]}


def drive(root, inspector, repair=None, gate="release", max_rounds=20):
    """Advance only with fresh evidence from explicitly supplied local handlers.

    The inspector writes a stage form to request['output']; the repair handler
    fixes source files. Neither process can grant acceptance by returning zero.
    """
    from .rsi import invoke
    root = Path(root).expanduser().resolve()
    require(type(max_rounds) is int and max_rounds > 0, "轮次预算须为正整数")
    require(inspector is not None, "需明确提供检查程序，不用占位观察自动放行")
    with locked(root / "driver"):
        for attempt in range(max_rounds):
            report = assess(root, gate)
            if report["status"] == "passed":
                return report
            stage_id = report["next"]
            current = report["stages"][stage_id]
            request = root / "driver/request.json"
            output = root / "driver/observation.json"
            payload = {"stage": stage_id, "workflow": str(root), "gate": gate,
                       "form_template": str(root / "forms" / (stage_id + ".json")),
                       "output": str(output), "current": current,
                       "instruction": "修源后重新测量；需实际听看而未执行的项目保留空值。返回值0不代表验收通过。"}
            if current["status"] == "failed":
                if repair is None:
                    return {**report, "stop": "有未解决问题，需源文件修复程序或制作助手处理"}
                if invoke(repair, request, {**payload, "action": "repair"}):
                    return {**report, "stop": "修复程序未完成；保留问题及证据"}
            output.unlink(missing_ok=True)
            if invoke(inspector, request, {**payload, "action": "inspect"}):
                return {**assess(root, gate), "stop": "检查程序未完成；不能认定通过"}
            require(output.is_file() and read(output).get("stage") == stage_id, "检查程序须返回当前阶段的完整观察表")
            outcome = record(root, output)
            updated = assess(root, gate)
            if not outcome["recorded"]:
                return {**updated, "stop": "同一输入与观察，没有进展；停止重复调用"}
            if updated["stages"][stage_id]["status"] == "pending":
                return {**updated, "stop": "缺少有效测量或实际审阅，先补证据"}
        result = assess(root, gate)
        return result if result["status"] == "passed" else {**result, "stop": "达到本次轮次预算，保存进度；不视为验收通过"}
