"""Compile the same editorial decisions for guide sound and aligned final narration."""
from pathlib import Path
import re
from .core import number, normalize, require, file_hash, run
from .casting import select, catalog

def frame(rect):
    require(isinstance(rect,list) and len(rect)==4,"取景用原图归一化 x,y,w,h")
    for v in rect:
        number(v,0,1,"取景位置")
    x,y,w,h = rect
    require(w>0 and h>0 and x+w<=1 and y+h<=1, "取景超出原件")
    return rect


def compile_takes(beat, units, assets, pool, index, previous=None):
    first,last = beat["paragraphs"]
    shots = []
    starts = []
    background = beat.get("matte","#f5f7fa")
    require(isinstance(background,str) and re.fullmatch("#[0-9a-fA-F]{6}",background),"衬底按本期配色填 #RRGGBB")
    for n,t in enumerate(beat["takes"],1):
        p = t.get("paragraph",first)
        require(type(p) is int and first<=p<=last,"镜头不属于该段解释")
        text = normalize(units[p-1].get("spoken_text") or units[p-1]["text"])
        def anchor(cue):
            if cue=="":
                return 0
            token = normalize(cue)
            require(token and text.count(token)==1, f"第 {p} 段找不到唯一动作词 {cue}")
            return text.index(token)
        cue = t.get("cue","")
        require((p not in starts) == (cue==""),"每段首镜 cue 留空，其余镜头跟随唯一口播词")
        starts.append(p)
        role = t.get("role",beat.get("role","context"))
        require(beat.get("role") not in {"record","operation"} or role==beat["role"],
                "不能把原件或产品操作降级为配图，调整用途须回到该场导演设计")
        m = select(assets,pool,t["pick"],role)
        if role in ("record","operation"):
            require(t.get("subject",m["provenance"]["subject"]) == m["provenance"]["subject"],
                    f"第 {index} 场素材与指定产品或证据不符")
        src = t.get("in",0)
        number(src,0,86400,"入点")
        require(src==0 if m["still"] else src<m["seconds"],"素材入点超界")
        events = []
        for move in t.get("moves",[]):
            duration = move.get("duration",.8)
            number(duration,.1,60,"推拉时长")
            events.append({"action":"reframe","cue":move["cue"],"rect":frame(move["rect"]),"duration":duration})
        comparison = t.get("compare")
        if comparison:
            target = select(assets,pool,comparison["pick"],role)
            require(m["still"] and target["still"] and m["sha256"]!=target["sha256"],
                    "前后擦换只用同一对象两张不同的截图")
            require(m["width"]*target["height"]==target["width"]*m["height"]
                    and comparison.get("registered") is True,"请先对齐两版原件，核对坐标与比例")
            require(m["provenance"]["subject"]==target["provenance"]["subject"],"擦换比较须为同一对象")
            duration = comparison.get("duration",.75)
            number(duration,.15,12,"擦换时长")
            events.append({"action":"compare","cue":comparison["cue"],"duration":duration})
            m.update(secondary_asset=target["asset"],secondary_sha256=target["sha256"],
                     secondary_provenance=target["provenance"])
        position = anchor(cue)
        markers = [anchor(e["cue"]) if e["cue"] else position for e in events]
        require(markers==sorted(set(markers)) and all(k>=position for k in markers), "镜内推拉锚点乱序")
        if len(shots) and shots[-1]["paragraph"]==p:
            require(position>shots[-1]["last_anchor"],"切镜提前打断了上一动作")
        fit = frame(t.get("frame",[0,0,1,1]))
        if t.get("match"):
            prev = shots[-1] if shots else previous
            require(m["still"] and prev and prev.get("secondary_sha256",prev["sha256"])==m["sha256"],
                    "接续取景须使用上一镜落幅的同一静态原件，视频需指定连续入点")
            fit = next((e["rect"] for e in reversed(prev["events"]) if "rect" in e), prev["frame"])
        require(len(m["credit"])<=90,"请为画面提供短署名并保留完整来源")
        shots.append({**m,"id":f"take-{index}-{n}","paragraph":p,"cue":cue,"source_in":src,
            "kind":"footage","directed_take":True,"layout":"standard","transition":"cut",
            "frame":fit,"matte":background,"events":events,"purpose":t.get("purpose") or beat["action"],
            "note":m["provenance"]["usage"][:48],"role":role,"last_anchor":markers[-1] if markers else position,
            "object":beat["object"],"family":"visual/"+t["pick"],"beat":index})
    require(sorted(set(starts))==list(range(first,last+1)) and starts==sorted(starts),
            f"第 {index} 场须覆盖本场口播各段，按顺序切镜")
    return shots


def deploy(doc, story, assets, fallback):
    pool = catalog(assets) if any(b.get("takes") for b in story) else {}
    for idx,b in enumerate(story,1):
        if b.get("takes"):
            previous = doc["units"][b["paragraphs"][0]-2]["shots"][-1] if idx>1 else None
            shots = compile_takes(b,doc["units"],assets,pool,idx,
                                  previous if previous and previous.get("directed_take") else None)
            for p in range(b["paragraphs"][0],b["paragraphs"][1]+1):
                node = doc["units"][p-1]
                node["shots"] = [s for s in shots if s["paragraph"]==p]
        else:
            require(not fallback, f"第 {idx} 场缺少正式分镜，提供 takes 或自编 script.json，禁止自动退回文字卡")
            for p in range(b["paragraphs"][0],b["paragraphs"][1]+1):
                for s in doc["units"][p-1]["shots"]:
                    s["beat"] = idx
                    s.setdefault("object", b["object"])
                    s.setdefault("role", b.get("role","context"))


def camera(shot, fps):
    # Frame coordinates refer to the original image, never the previous crop.
    matte = shot["matte"]
    require(re.fullmatch("#[0-9a-fA-F]{6}",matte),"衬底色无效")
    ratio = shot["width"]/shot["height"]/(16/9)
    w,h = min(1,ratio),min(1,1/ratio)
    def coords(rect):
        x,y,a,b = rect
        size = max(a*w,b*h,1/6)
        def origin(pos):
            return min(max(0,pos-size/2),1-size)
        return [size, origin((1-w)/2+(x+a/2)*w), origin((1-h)/2+(y+b/2)*h)]
    last = coords(shot["frame"])
    expr = [str(v) for v in last]
    ready = shot["start"]
    for e in shot["events"]:
        require(ready<=e["at"] and e["at"]+e["duration"]<=shot["end"]+.001,
                f"{shot['id']} 前一镜头动作未结束，请调整锚点或时长")
        ready = e["at"]+e["duration"]
        if e["action"]=="compare":
            continue
        now = coords(e["rect"])
        phase = f"clip((on/{fps}-{e['at']-shot['start']:.7f})/{e['duration']},0,1)"
        for i,v in enumerate(now):
            expr[i] += f"+({v-last[i]})*(1-cos(PI*{phase}))/2"
        last = now
    if not shot["events"] and shot["frame"]==[0,0,1,1]:
        sw,sh = (1920,1080) if fps==30 else (960,540)
        return (f"fps={fps},scale={sw}:{sh}:force_original_aspect_ratio=decrease,"
                f"pad={sw}:{sh}:(ow-iw)/2:(oh-ih)/2:color=0x{matte[1:]},setsar=1,format=yuv420p")
    return (f"fps={fps},scale=3840:2160:force_original_aspect_ratio=decrease,"
            f"pad=3840:2160:(ow-iw)/2:(oh-ih)/2:color=0x{matte[1:]},setsar=1,"
            f"zoompan=z='max(1,1/({expr[0]}))':x='iw*({expr[1]})':y='ih*({expr[2]})':"
            f"d=1:s={'1920x1080' if fps==30 else '960x540'}:fps={fps},format=yuv420p")


def film(shot,path,out,fps=30,secondary=None):
    require(file_hash(path)==shot["sha256"],f"{shot['id']} 选定素材已替换")
    span = shot["end"]-shot["start"]
    require(shot["still"] or shot["source_in"]+span<=shot["seconds"]+.02,
            f"{shot['id']} 源片不足，换素材或调整切镜，禁止自动循环")
    options = ["-loop","1","-framerate",str(fps)] if shot["still"] else ["-ss",str(shot["source_in"])]
    cmd = ["ffmpeg","-nostdin","-y","-v","error",*options,"-i",path]
    lens = camera(shot,fps)
    if secondary:
        require(file_hash(secondary)==shot["secondary_sha256"],"对照原件已变")
        wipe = next(e for e in shot["events"] if e["action"]=="compare")
        start = wipe["at"]-shot["start"]
        # Keep the two exposures registered: a moving boundary, no alpha-blended numerals.
        graph = (f"[0:v]{lens}[old];[1:v]{lens}[new];"
                 f"[old][new]blend=all_expr='if(lt(X,W*clip((T-{start})/{wipe['duration']},0,1)),B,A)'[v]")
        cmd += [*options,"-i",secondary,"-filter_complex",graph,"-map","[v]"]
    else:
        cmd += ["-vf",lens]
    run([*cmd,"-an","-t",str(span),"-c:v","libx264","-preset","veryfast","-crf","18",out],timeout=900)


def rough_video(row,files,temp,idx,length):
    """Rough only. Approximate phrase positions never leak into forced alignment."""
    offsets,total = {},0
    for p,words in row["phrases"]:
        offsets[p] = (total,words)
        total += len(words)
    shots = []
    for s in row["cut"]:
        start,words = offsets[s["paragraph"]]
        def at(cue):
            return length*(start+(words.index(normalize(cue)) if cue else 0))/total
        shots.append({**s,"start":at(s["cue"]),"events":[dict(e,at=at(e["cue"] or s["cue"])) for e in s["events"]]})
    parts = []
    for i,s in enumerate(shots):
        s["end"] = shots[i+1]["start"] if i+1<len(shots) else length
        path = temp/f"take-{idx}-{i}.mp4"
        other = Path(files[s["secondary_asset"]]["path"]) if s.get("secondary_asset") else None
        film(s,Path(files[s["asset"]]["path"]),path,24,other)
        parts.append("file '"+path.name+"'")
    listing = temp/f"take-{idx}.txt"
    listing.write_text("\n".join(parts)+"\n")
    result = temp/f"cut-{idx}.mp4"
    run(["ffmpeg","-nostdin","-v","error","-f","concat","-safe","1","-i",listing,"-c","copy",result])
    return result



def shot_identity(shot):
    """Retain the choices, not the guide track's estimated timing."""
    identity = {key:shot[key] for key in (
        "id","kind","cue","asset","secondary_asset","sha256","secondary_sha256","frame","source_in","scene_id",
        "headline","label_cues","labels","headline_parts","change_cue","objects","source_sha256","exit_cue"
    ) if key in shot}
    identity["events"] = [{k:v for k,v in event.items() if k != "at"}
                          for event in shot.get("events",[])]
    return identity


def direction_plan(rows):
    """One ordered list for guide, custom renderer and final comparison."""
    plan = []
    for i, row in enumerate(rows,1):
        scene = {k:row[k] for k in ("paragraphs","before","after","object","action","voice_intent","sound")}
        scene.update(beat=i,role=row.get("role","context"),takes=row.get("takes",[]),
                     shots=[shot_identity(s) for s in row.get("cut",row.get("authored",[]))])
        plan.append(scene)
    return plan


def compare_direction(direction, rows, duration):
    """Automatic comparisons only where source decisions are represented in both cuts."""
    from .visual_actions import scene_notes
    differences = []
    if not rows or scene_notes(rows,duration)["unmapped"] or any(
            left["start"]>=right["start"] for left,right in zip(rows,rows[1:])):
        differences.append("缺少覆盖正片的实际镜头时间表")
    by_beat = {}
    order = []
    for shot in rows:
        beat = shot.get("beat")
        if type(beat) is not int or not 1 <= beat <= len(direction):
            if shot.get("kind") not in ("cover","outro"):
                differences.append(f'{shot["id"]} 未关联粗剪场景')
            continue
        by_beat.setdefault(beat,[]).append(shot)
        if not order or order[-1]!=beat:
            order.append(beat)
    if order != list(range(1,len(direction)+1)):
        differences.append("场景丢失、重排或被切断")
    for scene in direction:
        beat = scene["beat"]
        actual = by_beat.get(beat,[])
        if not actual:
            continue
        if any(r.get("object") != scene["object"] for r in actual):
            differences.append(f"第 {beat} 场比较对象改变")
        if scene["role"] in ("record","operation") and any(r.get("role")!=scene["role"] for r in actual):
            differences.append(f"第 {beat} 场原件或操作用途丢失")
        for row in actual:
            choice = row.get("identity",{})
            if (any("at" not in e for e in row.get("actions",[]))
                    or len(choice.get("headline_parts",[]))!=len(row.get("headline_times",[]))
                    or len(choice.get("label_cues",[]))!=len(row.get("label_times",[]))
                    or any(cue in choice and timing not in row for cue,timing in
                           (("exit_cue","exit_time"),("change_cue","change_time")))):
                differences.append(f'{row["id"]} 缺少实际动作或文字时间')
        if scene["shots"] and scene["shots"] != [r.get("identity") for r in actual]:
            differences.append(f"第 {beat} 场素材、锚点或动作顺序改变")
        if not scene["shots"] and scene["role"] in ("record","operation"):
            if any(not (r.get("sha256") or r.get("source_sha256")) for r in actual):
                differences.append(f"第 {beat} 场原件或演示缺少素材指纹")
    return differences
