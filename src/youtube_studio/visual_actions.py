"""Seek-safe, narrated action primitives and chapter-independent recheck locations."""
import math
from .core import require


def anchor(obj, point):
    height = 270 if obj.get("shape") in ("company","cash","person","document") else 240 if obj.get("asset") else 180
    return point[0]+150, point[1]+height/2, height/2


def connector(objects, positions, a, b):
    """Intersect the ray with both actual bounding rectangles, leaving space for the tip."""
    x, y, half_a = anchor(objects[a], positions[a])
    u, v, half_b = anchor(objects[b], positions[b])
    span = math.hypot(u-x, v-y)
    require(span > 0, "连线对象重合")
    dx, dy = (u-x)/span, (v-y)/span

    def inset(half):
        return min(150/abs(dx) if dx else math.inf,
                   half/abs(dy) if dy else math.inf)+16

    start = inset(half_a)
    length = span-start-inset(half_b)
    require(length > 30, "连线无法在两对象之间完整显示，请重新安排相对位置")
    return x+start*dx, y+start*dy-3, length, math.degrees(math.atan2(dy, dx))


def draw_arrow(lid, at, dur):
    # Clip a full-size tip rather than stretching the glyph with the shaft.
    return (f'tl.fromTo("#{lid}",{{clipPath:"inset(-16px 100% -16px -4px)"}},'
            f'{{clipPath:"inset(-16px -4px -16px -4px)",duration:{dur},ease:"power2.inOut"}},{at});')


def index(shots, duration):
    rows = []
    seen = set()
    for s in shots:
        start, end = s["start"], s["end"]
        require(all(type(t) in (int,float) and math.isfinite(t) for t in (start,end))
                and 0 <= start < end <= duration+.1 and s["id"] not in seen, "分镜索引重复或时间越界")
        seen.add(s["id"])
        families = {s["kind"]}
        for e in s.get("events", []):
            if isinstance(e, dict) and isinstance(e.get("action"), str):
                families.add(e["action"])
        if s.get("scene_id"):
            families.add("scene/"+s["scene_id"])
        if s.get("kind") == "flow" and s.get("layout") != "parallel":
            families.add("connect")
        if s.get("family"):
            families.add(s["family"])
        for k in ("sha256","secondary_sha256"):
            if isinstance(s.get(k),str):
                families.add("asset/"+s[k])
        rows.append({"id": s["id"], "start": start, "end": end, "families": sorted(families),
                     "kind": s["kind"], "layout": s.get("layout"), "purpose": s.get("purpose"),
                     **{k:s[k] for k in ("beat","role","object","sha256","source_in","still","frame","secondary_sha256") if k in s},
                     "actions":[{k:e[k] for k in ("action","at","duration","rect") if k in e}
                                for e in s.get("events",[]) if isinstance(e,dict)]})
    return sorted(rows, key=lambda s: s["start"])


def affected(rows, issue):
    at = issue.get("time")
    if isinstance(at, str) and ":" in at:
        try:
            parts = [float(x) for x in at.split(":")]
            at = sum(t*60**i for i,t in enumerate(reversed(parts)))
        except ValueError:
            at = None
    primary = {i for i,r in enumerate(rows) if r["id"] == issue.get("shot_id")}
    if not primary and type(at) in (int, float):
        primary = {i for i,r in enumerate(rows) if r["start"] <= at < r["end"]}
    tags = {issue["family"]} if issue.get("family") else {t for i in primary for t in rows[i]["families"]}
    if "footage" in tags and len(tags)>1 and any(t.startswith("asset/") for t in tags):
        tags.discard("footage")
    matches = {i for i,r in enumerate(rows) if tags.intersection(r["families"])}
    neighbors = {j for i in primary for j in (i-1,i+1) if 0 <= j < len(rows)}
    return [{**rows[i], "reason": "原处" if i in primary else "接续" if i in neighbors else "同类"}
            for i in sorted(primary|neighbors|matches)]


def rechecks(rows, issues):
    """Use the new cut's timing even when previous fixes moved the chapters."""
    result = {}
    for issue in issues:
        if issue.get("file", "正片.mp4") == "正片.mp4":
            result[issue["id"]] = affected(rows, issue)
    return result

def camera_motion(prefix, state, focus, zoom, at, duration):
    """Center the evidence inside its viewport. Pan inside the zoom layer."""
    start, x, y = state
    dx, dy = focus
    code = [
        f'tl.fromTo("#{prefix}-zoom",{{scale:{start}}},{{scale:{zoom},duration:{duration},ease:"power2.inOut",immediateRender:false}},{at});',
        f'tl.fromTo("#{prefix}-pan",{{x:{x},y:{y}}},{{x:{dx},y:{dy},duration:{duration},ease:"power2.inOut",immediateRender:false}},{at});']
    return code, (zoom, dx, dy)


def tracked_arrow(lid, objects, pair, moves, begin, duration, until):
    """Bake only motion intervals. No callbacks or live DOM geometry during seeking."""
    def geometry(t):
        positions = {}
        for key in pair:
            x, y = objects[key]["x"], objects[key]["y"]
            for at, d, u, v in moves[key]:
                if at >= t:
                    break
                p = min(1., (t-at)/d)
                p = 4*p**3 if p < .5 else 1-4*(1-p)**3
                x, y = x+(u-x)*p, y+(v-y)*p
            positions[key] = (x,y)
        return connector(objects, positions, *pair)

    x, y, length, angle = geometry(begin)
    body = (f'<div id="{lid}" class="tracked-link" style="left:{x}px;top:{y}px">'
            f'<i id="{lid}-stem" style="width:{length-16}px"></i>'
            f'<b id="{lid}-tip" style="left:{length-16}px"></b></div>')
    code = [f'tl.set("#{lid}",{{rotation:{angle}}},0);',
            f'tl.fromTo("#{lid}-stem",{{scaleX:0}},{{scaleX:1,duration:{duration},ease:"power2.inOut"}},{begin});',
            f'tl.fromTo("#{lid}-tip",{{opacity:0}},{{opacity:1,duration:{duration*.18}}},{begin+duration*.82});']
    times = set()
    for key in pair:
        for at, d, _, _ in moves[key]:
            if at >= until or at+d <= begin:
                continue
            require(at >= begin+duration-1e-6, "连线绘制期间端点移动，请错开锚点")
            steps = math.ceil(d*48)
            times.update(min(until, at+d*i/steps) for i in range(steps+1))
    last = begin
    for t in sorted(times):
        if t <= last + 1e-7:
            continue
        u,v,size,theta = geometry(t)
        theta = angle + (theta-angle+180)%360-180
        if geometry(last) != geometry(t):
            args = f'duration:{t-last:.8f},ease:"none",immediateRender:false'
            code.extend([f'tl.to("#{lid}",{{x:{u-x},y:{v-y},rotation:{theta},{args}}},{last});',
                         f'tl.to("#{lid}-stem",{{scaleX:{(size-16)/(length-16)},{args}}},{last});',
                         f'tl.to("#{lid}-tip",{{x:{size-length},{args}}},{last});'])
        last, angle = t, theta
    return body, code

def scene_notes(rows, duration):
    """Editorial leads, never a score. Include gaps and repetitions late in the cut."""
    runs, missing = [], []
    transitions, holds, reuse = [], [], {}
    previous = None
    last = 0.
    for row in sorted(rows, key=lambda r:r["start"]):
        if row["start"] > last+.05:
            missing.append([last, row["start"]])
        last = max(last,row["end"])
        kind = row.get("kind","unknown")
        category = "text" if kind in ("claim","flow","comparison") else kind
        if row.get("sha256") and row.get("frame"):
            category = (row.get("role") or kind) + ("/still" if row.get("still") else "/moving")
            last_action = row["start"]
            end_frame = row["frame"]
            for action in row.get("actions", []):
                if action.get("rect"):
                    end_frame = action["rect"]
                if isinstance(action.get("at"),(float,int)):
                    last_action = max(last_action,action["at"]+action.get("duration",.55))
            holds.append({"id":row["id"],"at":last_action,"result_seconds":round(row["end"]-last_action,3)})
            used = [row["sha256"]]
            if row.get("secondary_sha256"):
                used.append(row["secondary_sha256"])
            for key in used:
                reuse.setdefault(key,[]).append([row["id"],row["start"],row["end"]])
            if previous and previous["material"]==row["sha256"]:
                if row.get("still") and previous["frame"]!=row["frame"]:
                    transitions.append({"at":row["start"],"ids":[previous["id"],row["id"]],
                        "inspect":"同一原件重置景别，判断是否需要继承落幅或保留有意的跳切"})
                elif not row.get("still") and abs(previous["out"]-row.get("source_in",0))>.05:
                    transitions.append({"at":row["start"],"ids":[previous["id"],row["id"]],
                        "inspect":"同一源片入点不连续，检查重复播放或动作缺失"})
            previous = {"id":row["id"],"material":used[-1],"frame":end_frame,
                        "out":row.get("source_in",0)+row["end"]-row["start"]}
        else:
            previous = None
        if (runs and runs[-1]["category"] == category and
                abs(runs[-1]["end"]-row["start"]) < .05):
            runs[-1]["end"] = row["end"]
            runs[-1]["ids"].append(row["id"])
        else:
            runs.append({"category":category,"start":row["start"],"end":row["end"],"ids":[row["id"]]})
    if last < duration-.05:
        missing.append([last,duration])
    return {"unmapped":missing,"joins":transitions,
            "result_holds":sorted(holds,key=lambda r:r["result_seconds"]),
            "reused_material":[v for v in reuse.values() if len(v)>1],
            "inspect":[r for r in runs if r["category"] in ("text","unknown")
                                         or len(r["ids"]) > 1]}

