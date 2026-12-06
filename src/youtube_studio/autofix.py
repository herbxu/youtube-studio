"""Bounded, resumable inspect -> source repair -> render -> actual-frame retest.

Render adapters consume a JSON source snapshot and write a private MP4. Only
declared JSON bindings are changed. No paid provider, release gate or upload is
invoked here. A passing mechanical audit is deliberately still needs_review.
"""
import copy
import os
import signal
import subprocess
from pathlib import Path

import numpy as np

from .core import StudioError, digest, file_hash, read, require, write
from .cut_review import locked
from .visual_audit import inspect, numeric, validate, VERSION


def local(base, name):
    require(isinstance(name, str) and name, "路径不能为空")
    path = (base / name).resolve()
    require(path.is_relative_to(base), "自动修复契约路径必须在工程内")
    return path


def pointer(document, path):
    require(isinstance(path, str) and path.startswith("/") and len(path) > 1,
            "修复绑定须为 JSON pointer")
    keys = [s.replace("~1", "/").replace("~0", "~") for s in path[1:].split("/")]
    parent = document
    for k in keys[:-1]:
        parent = parent[int(k)] if isinstance(parent, list) else parent[k]
    k = int(keys[-1]) if isinstance(parent, list) else keys[-1]
    require(numeric(parent[k]), "只允许修改已有有限数值源参数")
    return parent, k


def propose(source, report, spec):
    """Do not change test thresholds, SRT, evidence intervals or selected voice."""
    updated = copy.deepcopy(source)
    changes = []
    bindings = []
    cap = spec.get("caption", {})
    centers = [r for r in report["issues"] if r["code"] == "caption_center"]
    if centers and cap.get("repair"):
        offsets = [r["measurement"]["offset"] for r in centers]
        if max(offsets)-min(offsets) <= max(2*cap["center_tolerance"], 2):
            bindings.append((cap["repair"], -float(np.median(offsets)), "caption_center", "delta"))
    bad_evidence = {r["subject"] for r in report["issues"] if r["code"] == "evidence_blank"}
    for row in spec.get("evidence", []):
        if row["id"] in bad_evidence and row.get("repair"):
            binding = row["repair"]
            # The editor explicitly declares which already-known object may be retained.
            require(binding.get("operation") == "retain_until" and binding.get("reason"),
                    "空场修复须绑定已知对象、保留截止点和依据")
            require(numeric(binding.get("value")), "保留截止点须为数值")
            bindings.append((binding, binding["value"], "evidence_blank:"+row["id"], "max"))
    seen = set()
    for binding, amount, cause, operation in bindings:
        path = binding["pointer"]
        require(path not in seen, "一个源参数不能被多个修复同时覆盖")
        seen.add(path)
        parent, key = pointer(updated, path)
        before = parent[key]
        after = before+amount if operation == "delta" else max(before, amount)
        limits = binding.get("limits")
        require(isinstance(limits, list) and len(limits) == 2 and all(numeric(v) for v in limits)
                and limits[0] <= after <= limits[1], "修复超出本期明确声明的参数边界")
        if after != before:
            parent[key] = after
            changes.append(dict(pointer=path, before=before, after=after, cause=cause))
    return updated, changes


def render(argv, cwd, log, timeout):
    """Kill the whole local render process group on timeout; retain its log."""
    with log.open("wb") as stream:
        with subprocess.Popen(argv, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                              start_new_session=True) as proc:
            try:
                return proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                raise StudioError(f"离线渲染超时；日志：{log}") from None


def loop(config, work, max_rounds=3):
    config, work = Path(config).resolve(), Path(work).resolve()
    base, plan = config.parent, read(config)
    require(plan.get("schema") == "rsi-autofix/v1", "未知自动修复契约")
    require(type(max_rounds) is int and 1 <= max_rounds <= 20, "轮次预算须为1—20")
    spec = validate(plan["audit"])
    source = local(base, plan["source"])
    movie = local(base, plan["movie"])
    srt = local(base, plan["captions"]) if spec.get("caption") else None
    inputs = [config, source, movie, *[local(base, v) for v in plan.get("inputs", [])],
              *[local(base, v) for v in plan.get("protected", [])]]
    if srt:
        inputs.append(srt)
    require(all(p.is_file() for p in inputs) and movie.is_file(), "缺少源文件、字幕或初始候选")
    require(not source.is_relative_to(work) and not movie.is_relative_to(work), "工作目录不能包含源文件或初始候选")
    adapter = plan.get("render", {})
    argv = adapter.get("argv")
    require(adapter.get("offline") is True, "只运行声明为离线的渲染适配器，不自动调用付费配音")
    require(isinstance(argv, list) and argv and all(isinstance(v, str) and v for v in argv)
            and any("{source}" in v for v in argv) and any("{output}" in v for v in argv),
            "渲染 argv 须显式消费 {source} 并写入 {output}，不接受 shell 字符串")
    timeout = adapter.get("timeout", 300)
    require(numeric(timeout) and 0 < timeout <= 3600, "渲染超时须在0—3600秒")
    initial = {str(p): file_hash(p) for p in inputs}
    # Any config/implementation/input change starts a new isolated run; never reuse stale screenshots.
    key = digest([plan, initial, file_hash(movie), VERSION,
                  file_hash(Path(__file__)), file_hash(Path(__file__).with_name("visual_audit.py"))])
    root = work / key
    with locked(root):
        ledger_path = root / "ledger.json"
        state = read(ledger_path) if ledger_path.exists() else dict(schema="rsi-autofix-run/v1", key=key,
                     source=str(source), initial_inputs=initial, rounds=[], repairs=[], status="running")
        def unchanged():
            require(all(p.is_file() and file_hash(p) == initial[str(p)] for p in inputs),
                    "检查期间原始源文件或保护输入发生变化，停止使用旧观察")
        def finish(status, reason, report=None):
            state.update(status=status, reason=reason)
            if report:
                state["final_report"] = report
            write(ledger_path, state)
            return dict(status=status, reason=reason, run=str(root), ledger=str(ledger_path),
                        rounds=len(state["rounds"]), repairs=len(state["repairs"]),
                        movie=state.get("candidate", str(movie)), source=state.get("candidate_source", str(source)),
                        machine_status=report["status"] if report else None,
                        pending=report.get("review_tasks", []) if report else [], released=False)
        # Resumption must be as strict as reuse of a completed run.
        for entry in state["rounds"]:
            for field in ("movie", "source", "report"):
                require(Path(entry[field]).is_file() and file_hash(entry[field]) == entry[field+"_sha256"],
                        "历史复验证据被修改，不能复用完成状态")
            for path, fingerprint in read(entry["report"]).get("screenshot_sha256", {}).items():
                require(Path(path).is_file() and file_hash(path) == fingerprint,
                        "历史实帧截图被修改，不能复用完成状态")
        if state["status"] not in ("running", "budget_exhausted", "render_error", "inspection_error"):
            return finish(state["status"], state["reason"], state.get("final_report"))
        current_source = Path(state.get("candidate_source", source))
        current_movie = Path(state.get("candidate", movie))
        previous_ids = None
        if state["rounds"]:
            previous_ids = set(state["rounds"][-1]["issue_ids"])
        for _ in range(max_rounds):
            unchanged()
            if state.get("pending_render"):
                pending = state["pending_render"]
                candidate_source, output = Path(pending["source"]), Path(pending["movie"])
                require(file_hash(candidate_source) == pending["source_sha256"], "待渲染的源快照被修改")
                if pending.get("done"):
                    require(output.is_file() and file_hash(output) == pending["movie_sha256"], "已渲染候选发生变化")
                else:
                    output.unlink(missing_ok=True)
                    command = [v.replace("{source}", str(candidate_source)).replace("{output}", str(output)) for v in argv]
                    write(ledger_path, state)
                    try:
                        code = render(command, base, output.with_suffix(".log"), timeout)
                        unchanged()
                        require(code == 0 and output.is_file() and output.stat().st_size, f"渲染失败，返回码{code}")
                    except (StudioError, OSError) as exc:
                        return finish("render_error", str(exc))
                    pending.update(done=True, movie_sha256=file_hash(output))
                    write(ledger_path, state)
                current_source, current_movie = candidate_source, output
            index = len(state["rounds"])
            out = root / f"inspection-{index:03d}"
            try:
                report = inspect(current_movie, srt, spec, out)
                unchanged()
            except (StudioError, OSError, ValueError, subprocess.SubprocessError) as exc:
                return finish("inspection_error", str(exc))
            ids = {r["code"]+":"+str(r["subject"]) for r in report["issues"]}
            entry = dict(movie=str(current_movie), movie_sha256=file_hash(current_movie),
                         source=str(current_source), source_sha256=file_hash(current_source),
                         report=str(out / "report.json"), report_sha256=file_hash(out / "report.json"),
                         issue_ids=sorted(ids))
            state["rounds"].append(entry)
            state.update(candidate=str(current_movie), candidate_source=str(current_source))
            state.pop("pending_render", None)
            if state["repairs"] and state["repairs"][-1]["status"] == "awaiting_actual_retest":
                state["repairs"][-1].update(status="retested" if not ids else "retest_failed", after_test=entry)
            write(ledger_path, state)
            if previous_ids is not None and ids-previous_ids:
                state["rejected_candidate"] = entry
                accepted = state["rounds"][-2]
                state.update(candidate=accepted["movie"], candidate_source=accepted["source"])
                return finish("regression", "修复引入新问题，保留前一候选，不能缩小检查范围放行", report)
            if report["status"] == "passed":
                return finish("needs_review", "机械问题复验通过；实际截图审阅、听感和理解仍单独验收", report)
            if previous_ids is not None and ids == previous_ids:
                return finish("no_progress", "修源重导后同一组问题仍在，停止重复渲染", report)
            before = read(current_source)
            updated, changes = propose(before, report, spec)
            if not changes:
                return finish("unrepairable", "有实测问题但没有适用的源参数修复；截图和问题已定位", report)
            candidate = root / f"repair-{len(state['repairs']):03d}"
            candidate.mkdir(parents=True, exist_ok=True)
            write(candidate / "source.json", updated)
            state["repairs"].append(dict(changes=changes, before=entry, after=str(candidate / "source.json"),
                                         status="awaiting_actual_retest"))
            state["pending_render"] = dict(source=str(candidate / "source.json"),
                                           source_sha256=file_hash(candidate / "source.json"),
                                           movie=str(candidate / "candidate.mp4"), done=False)
            previous_ids = ids
            write(ledger_path, state)
        return finish("budget_exhausted", "本次检查轮次用尽，保存待渲染修复；再次运行可接续，不视为通过")
