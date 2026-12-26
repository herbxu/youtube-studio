"""Bounded, reusable explanations: source highlights and persistent objects."""
import html
import json
import re
import shutil
from collections import defaultdict

from .core import require, number, normalize
from .visual_actions import anchor, camera_motion, tracked_arrow

KINDS = {'evidence', 'object_scene', 'essay_scene'}
CSS = '''
.explain-title{position:absolute;left:140px;top:90px;font-size:54px;font-weight:600;max-width:1640px}
.explain-world{position:absolute;inset:0;background:#f4f0e4}
.explain-object{position:absolute;width:300px;height:180px;border:3px solid #50634d;border-radius:24px;background:#faf7ef;display:flex;align-items:center;justify-content:center;flex-direction:column;padding:18px;font-size:40px;text-align:center;color:#202724}
.explain-object.token{border-radius:90px;background:#e2e9d9}.explain-object img{width:230px;height:95px;object-fit:contain;margin-bottom:8px}.explain-object:has(img){height:240px}
.explain-object.company,.explain-object.cash,.explain-object.person,.explain-object.document{height:270px;border:0;background:transparent;gap:14px}.object-drawing{width:220px;height:155px;flex-shrink:0}
.explain-context{position:absolute;left:140px;top:210px;font-size:38px;color:#994027;max-width:1640px}
.tracked-link{position:absolute;transform-origin:0 3px;pointer-events:none}
.tracked-link i{position:absolute;height:6px;background:#50634d;transform-origin:left center}
.tracked-link b{position:absolute;top:-9px;border-left:18px solid #50634d;border-top:12px solid transparent;border-bottom:12px solid transparent}
.object-view{position:absolute;inset:0;overflow:hidden;transform-origin:960px 520px}
.object-pan{position:absolute;inset:0}
.evidence-page{position:absolute;object-fit:contain;border:1px solid #a9a99d}
.evidence-mark{position:absolute;border:4px solid #ae3d2f;transform-origin:left center;pointer-events:none}
.evidence-label{position:absolute;left:160px;top:660px;width:1500px;font-size:46px;line-height:1.5;color:#202724;border-left:6px solid #ae3d2f;padding-left:24px}
.evidence-credit{position:absolute;left:140px;top:810px;width:1640px;font-size:25px;color:#53594e}
'''


def asset_refs(shot):
    refs = [(shot.get('asset'), shot.get('provenance'), shot['id'])]
    refs += [(o.get('asset'), o.get('provenance'), f"{shot['id']}-{o['id']}") for o in shot.get('objects', [])]
    return [(p, provenance, key) for p, provenance, key in refs if p]


def validate_shot(s, text, sources):
    if s['kind'] == 'essay_scene':
        from .essay import validate
        return validate(s, text, sources)
    sid = s['id']
    require(isinstance(s.get('headline'), str) and 0 < len(s['headline']) <= 26, f'{sid} headline 须为 1–26 字')
    require(bool(s.get('note')), f'{sid} 需要表达边界 note')
    if s['kind'] == 'evidence':
        require(s.get('layout', 'stacked') in {'stacked', 'beside'}, '证据布局无效')
        require(s.get('source_id') in sources and bool(s.get('page')), f'{sid} 证据需 source_id 与原文页码/位置')
        require(isinstance(s.get('asset'),str) and s['asset'] and bool(s.get('provenance')), f'{sid} 需要真实原始材料截图及来源')
        require(isinstance(s.get('credit'),str) and 0 < len(s['credit']) <= 90, f'{sid} 需要来源署名')
        require(re.fullmatch(r'[a-f0-9]{64}', s.get('source_sha256','')), f'{sid} 需要截图 SHA-256')
    else:
        require(re.fullmatch(r'[a-z][a-z0-9-]{0,40}', s.get('scene_id','')), f'{sid} scene_id 无效')
        require(s.get('variant') in {'context','relation'}, f'{sid} variant 无效')
        objects = s.get('objects', [])
        require(isinstance(objects,list) and 1 <= len(objects) <= 6, f'{sid} 需 1–6 个对象')
        ids = set()
        for o in objects:
            require(isinstance(o,dict) and re.fullmatch(r'[a-z][a-z0-9-]{0,30}',o.get('id','')) and o['id'] not in ids, f'{sid} 对象 ID 无效/重复')
            ids.add(o['id'])
            require(isinstance(o.get('label'),str) and 0 < len(o['label']) <= 14, f'{sid} 对象标签过长')
            require(o.get('shape','card') in {'card','token','company','cash','person','document'}, f'{sid} shape 无效')
            number(o.get('x'),140,1480,'object.x');number(o.get('y'),310,540,'object.y')
            if o.get('asset'):require(isinstance(o['asset'],str) and bool(o.get('provenance')), f'{sid} 对象图片需要来源')
    events=s.get('events',[])
    require(isinstance(events,list) and events, f'{sid} 缺少 events')
    for e in events:
        require(isinstance(e,dict) and isinstance(e.get('cue'),str) and (not e['cue'] or (normalize(e['cue']) and text.count(normalize(e['cue']))==1)),f'{sid} 动作锚点不唯一')
        number(e.get('duration',.55),.1,1.5,'event.duration')
        if s['kind']=='evidence':
            require(e.get('action')=='highlight', f'{sid} 证据只支持 highlight')
            number(e.get('zoom',1),1,4,'highlight.zoom')
            rect=e.get('rect',[]);require(isinstance(rect,list) and len(rect)==4,f'{sid} rect 为归一化 x,y,w,h')
            for v in rect:number(v,0,1,'rect')
            require(rect[2]>0 and rect[3]>0 and rect[0]+rect[2]<=1 and rect[1]+rect[3]<=1,f'{sid} 高亮越出原始截图')
            require(isinstance(e.get('label'),str) and 0<len(e['label'])<=36,f'{sid} 证据解释须在 36 字内')
        else:
            require(e.get('action') in {'reveal','move','emphasize','context','connect','retire','focus','wide','relabel'},f'{sid} action 无效')
            if e['action']=='wide':
                continue
            if e['action']=='focus':
                number(e.get('zoom',1.35),1,2.2,'focus.zoom')
            if e['action']=='context':
                require(isinstance(e.get('label'),str) and 0<len(e['label'])<=36,f'{sid} 情境文字过长')
            else:
                require(e.get('target') in ids,f'{sid} 对象不存在')
                if e['action']=='relabel':
                    require(isinstance(e.get("label"),str) and 0<len(e["label"])<=14,"更新后的对象标签需为1–14字")
                if e['action']=='move':number(e.get('x'),140,1480,'move.x');number(e.get('y'),310,540,'move.y')
                if e['action']=='connect':require(e.get('to') in ids and e['to']!=e['target'],f'{sid} 连接目标无效')


def validate_scenes(shots):
    """One declaration and a continuous interval per scene; no invisible actions."""
    groups=defaultdict(list)
    for i,s in enumerate(shots):
        if s['kind']=='object_scene':groups[s['scene_id']].append((i,s))
    for key,group in groups.items():
        require([i for i,_ in group]==list(range(group[0][0],group[-1][0]+1)),f'{key} 场景被其他镜头打断')
        first=group[0][1];shown=set();retired=set()
        for _,s in group:
            require(s['objects']==first['objects'] and s['variant']==first['variant'],f'{key} 跨单元对象声明不一致')
            anchored = False
            for e in s['events']:
                require(not anchored or e.get("cue"), f"{key} 段首动作不能排在词位动作之后")
                anchored = anchored or bool(e.get("cue"))
                action=e['action'];target=e.get('target')
                if action=='reveal':
                    require(target not in shown|retired,f'{key} 对象重复入场')
                    shown.add(target)
                elif action=='retire':
                    require(target in shown,f'{key} 退场前对象尚未出现')
                    shown.remove(target)
                    retired.add(target)
                elif action in {'move','emphasize','connect','focus','relabel'}:
                    require(target in shown,f'{key} 动作引用尚未出现的对象')
                    if action=='connect':
                        require(e['to'] in shown,f'{key} 连线目标尚未出现')


def freeze(media, src, name):
    filename=name+src.suffix.lower();shutil.copy2(src, media/filename)
    return 'media/'+filename


def render_evidence(s,media,assets):
    esc=html.escape;sid=s['id'];w,h=s['image_size'];scale=min(1640/w,430/h)
    width,height=w*scale,h*scale;x,y=140+(1640-width)/2,230+(390-height)/2
    beside=s.get('layout')=='beside'
    if beside:
        scale=min(1070/w,640/h)
        width,height=w*scale,h*scale
        x,y=120+(1070-width)/2,155+(640-height)/2
    label_style=' style="left:1250px;top:350px;width:500px;white-space:pre-line;font-size:56px"' if beside else ''
    src=freeze(media,assets[sid],sid)
    body = f'<div class="explain-title">{esc(s["headline"])}</div>' if s.get("show_title",True) else ""
    camera=(1,0,0)
    motion=[]
    viewport = (120,155,1070,640) if beside else (140,210,1640,430)
    left,top,vw,vh = viewport
    x,y=(vw-width)/2,(vh-height)/2
    page=f'<img class="evidence-page" src="{src}" style="left:{x}px;top:{y}px;width:{width}px;height:{height}px"/>'
    labels=[]
    for i,e in enumerate(s["events"]):
        a,b,c,d=e["rect"]
        mark=f"{sid}-mark-{i}"
        label=f"{sid}-explanation-{i}"
        at=e["at"]
        duration=e.get("duration",.55)
        zoom=min(e.get("zoom",1),max(1,.94*vw/(c*width)),max(1,.94*vh/(d*height)))
        delta=((.5-a-c/2)*width,(.5-b-d/2)*height) if zoom>1 else (0,0)
        if zoom>1 or camera[0]>1:
            require(not i or at>=prior_end,"相邻资料推镜需要错开")
            codes,camera=camera_motion(sid,camera,delta,zoom,at,duration)
            motion.extend(codes)
        prior_end=at+duration
        page+=f'<div id="{mark}" class="evidence-mark" data-layout-allow-overlap style="left:{x+a*width}px;top:{y+b*height}px;width:{c*width}px;height:{d*height}px"></div>'
        labels.append(f'<div id="{label}" class="evidence-label"{label_style}>{esc(e["label"])}</div>')
        motion += [f'tl.fromTo("#{mark}",{{opacity:0,scaleX:0}},{{opacity:1,scaleX:1,duration:{duration},ease:"power2.out"}},{at});',
                   f'tl.fromTo("#{label}",{{opacity:0,y:12}},{{opacity:1,y:0,duration:{duration*.6}}},{at+duration*.4});']
        if i+1<len(s["events"]):
            nxt=s["events"][i+1]["at"]
            motion.append(f'tl.to("#{mark},#{label}",{{opacity:0,duration:.15}},{nxt-.15});')
    body+=(f'<div style="position:absolute;overflow:hidden;left:{left}px;top:{top}px;width:{vw}px;height:{vh}px">'
           f'<div id="{sid}-zoom" style="position:absolute;inset:0"><div id="{sid}-pan" class="object-pan">{page}</div></div></div>')
    body+="".join(labels)
    body+=f'<div class="evidence-credit">{esc(s["credit"])} · {esc(str(s["page"]))}</div>'
    return body,motion


def object_drawing(shape):
    """Code-native explanation objects, not stock photos or event evidence."""
    pieces={
        'company':'<path d="M20 60L110 10L200 60V145H20Z" fill="#e2e9d9" stroke="#50634d" stroke-width="5"/><path d="M80 145V90H140V145" fill="#faf7ef" stroke="#50634d" stroke-width="4"/><path d="M40 70H65M155 70H180M40 100H65M155 100H180" stroke="#50634d" stroke-width="10"/>',
        'cash':'<rect x="16" y="40" width="180" height="100" rx="8" fill="#c9d7bd" stroke="#50634d" stroke-width="4"/><rect x="30" y="24" width="180" height="100" rx="8" fill="#e2e9d9" stroke="#50634d" stroke-width="4"/><circle cx="120" cy="74" r="28" fill="#faf7ef" stroke="#50634d" stroke-width="3"/><path d="M60 58V90M180 58V90" stroke="#50634d" stroke-width="6"/>',
        'person':'<circle cx="110" cy="40" r="28" fill="#e2e9d9" stroke="#50634d" stroke-width="4"/><path d="M50 145V113C50 65 170 65 170 113V145" fill="#e2e9d9" stroke="#50634d" stroke-width="4"/>',
        'document':'<path d="M55 10H145L175 40V145H55Z" fill="#faf7ef" stroke="#50634d" stroke-width="4"/><path d="M145 10V40H175M78 65H150M78 88H150M78 111H130" fill="none" stroke="#50634d" stroke-width="5"/>'}
    if shape not in pieces:return ''
    return '<svg class="object-drawing" viewBox="0 0 220 155" aria-hidden="true">'+pieces[shape]+'</svg>'


def render_objects(shots,media,assets):
    groups=defaultdict(list)
    for s in shots:groups[s['scene_id']].append(s)
    body=[];motion=[]
    for scene,group in groups.items():
        first=group[0];prefix='world-'+scene;start=first['start'];end=group[-1]['end']
        fragment=f'<section id="{prefix}-clip" class="clip shot" data-start="{start}" data-duration="{end-start}" data-track-index="40"><div id="{prefix}" class="explain-world">'
        overlay = [f'<div class="explain-title">{html.escape(first["headline"])}</div>'] if first.get("show_title",True) else []
        fragment+=f'<div id="{prefix}-zoom" class="object-view"><div id="{prefix}-pan" class="object-pan">'
        camera = (1,0,0)
        camera_end = start
        moves = defaultdict(list)
        for item in group:
            for event in item["events"]:
                if event["action"] == "move":
                    path = moves[event["target"]]
                    require(not path or path[-1][0]+path[-1][1] <= event["at"], "同一对象的移动重叠")
                    path.append((event["at"],event.get("duration",.55),event["x"],event["y"]))
        positions={o['id']:(o['x'],o['y']) for o in first['objects']};orig=dict(positions)
        changes = defaultdict(list)
        for shot in group:
            for event in shot["events"]:
                if event["action"]=="relabel":
                    changes[event["target"]].append(event)
        for o in first['objects']:
            oid=prefix+'-'+o['id'];art=object_drawing(o.get('shape','card'))
            if o.get('asset'):
                src=freeze(media,assets[first['id']+'-'+o['id']],oid)
                art=f'<img src="{src}"/>'
            labels = [o["label"]] + [e["label"] for e in changes[o["id"]]]
            text = "".join(f'<span id="{oid}-label-{j}" style="grid-area:1/1;opacity:{int(j==0)}">{html.escape(label)}</span>'
                           for j,label in enumerate(labels))
            label_html = (f'<span style="display:grid">{text}</span>' if len(labels)>1
                          else f'<span>{html.escape(o["label"])}</span>')
            fragment+=f'<div id="{oid}" class="explain-object {o.get("shape","card")}" style="left:{o["x"]}px;top:{o["y"]}px">{art}{label_html}</div>'
        contexts=[];notes=[]
        objects = {o["id"]:o for o in first["objects"]}
        active_links = {}
        label_index = defaultdict(int)
        ready = {}
        scheduled = {e["target"] for item in group for e in item["events"] if e["action"] == "reveal"}
        for obj in sorted(objects.keys()-scheduled):
            motion.append(f'tl.set("#{prefix}-{obj}",{{opacity:0}},0);')
        for s in group:
            if s.get('show_note', True):
                note_id=prefix+'-note-'+s['id'];notes.append((note_id,s['start']))
                overlay.append(f'<div id="{note_id}" class="note">{html.escape(s["note"])}</div>')
            for e in s['events']:
                at=e['at'];dur=e.get('duration',.55);target=e.get('target');oid=prefix+'-'+str(target);action=e['action']
                if action in ('reveal', 'move'):
                    ready[target] = at+dur
                if action in ("focus","wide"):
                    require(at >= camera_end, "推近与拉远重叠")
                    dx,dy,zoom = 0,0,1
                    if action == "focus":
                        require(ready[target] <= at, "待焦点对象落定后再推近")
                        x,y,_ = anchor(objects[target], positions[target])
                        dx,dy,zoom = 960-x,520-y,e.get("zoom",1.35)
                    codes,camera = camera_motion(prefix,camera,(dx,dy),zoom,at,dur)
                    motion.extend(codes)
                    camera_end = at+dur
                elif action=='relabel':
                    require(at>=ready[target], "标签更新前请先让对象落定")
                    j = label_index[target]
                    motion.append(f'tl.to("#{oid}-label-{j}",{{opacity:0,duration:{dur*.4}}},{at});')
                    motion.append(f'tl.to("#{oid}-label-{j+1}",{{opacity:1,duration:{dur*.6}}},{at+dur*.4});')
                    label_index[target] += 1
                    ready[target] = at+dur
                elif action=='retire':
                    ids = [oid]+[lid for lid, pair in active_links.items() if target in pair]
                    for lid in ids[1:]:
                        del active_links[lid]
                    selector = ','.join('#'+i for i in ids)
                    motion.append(f'tl.to("{selector}",{{opacity:0,duration:{dur},ease:"power2.in"}},{at});')
                elif action=='reveal':motion.append(f'tl.fromTo("#{oid}",{{opacity:0,scale:.92}},{{opacity:1,scale:1,duration:{dur},ease:"power2.out"}},{at});')
                elif action=='move':
                    x,y=positions[target];ox,oy=orig[target]
                    motion.append(f'tl.fromTo("#{oid}",{{x:{x-ox},y:{y-oy}}},{{x:{e["x"]-ox},y:{e["y"]-oy},duration:{dur},immediateRender:false,ease:"power2.inOut"}},{at});');positions[target]=(e['x'],e['y'])
                elif action=='emphasize':motion.append(f'tl.fromTo("#{oid}",{{borderColor:"#50634d"}},{{borderColor:"#ae3d2f",duration:{dur},immediateRender:false}},{at});')
                elif action=='context':
                    cid=prefix+'-context-'+str(len(contexts));contexts.append((cid,at));overlay.append(f'<div id="{cid}" class="explain-context">{html.escape(e["label"])}</div>')
                elif action=='connect':
                    dest=e["to"]
                    begin=max(at, ready[target], ready[dest])
                    require(begin+dur <= s["end"], f'{scene} 连线需在两个端点落定后绘制，请调整口播锚点')
                    lid=prefix+'-link-'+str(len(motion))
                    active_links[lid]=(target,dest)
                    until=min([r["at"] for item in group for r in item["events"]
                               if r["action"] == "retire" and r.get("target") in (target,dest) and r["at"] >= at]+[end])
                    require(begin+dur <= until, "端点退场前需要完成连线")
                    link, steps = tracked_arrow(lid,objects,(target,dest),moves,begin,dur,until)
                    fragment+=link
                    motion.extend(steps)
        for items in [contexts,notes]:
            for i,(cid,at) in enumerate(items):
                motion.append(f'tl.fromTo("#{cid}",{{opacity:0}},{{opacity:1,duration:.2}},{at});')
                if i+1<len(items):motion.append(f'tl.to("#{cid}",{{opacity:0,duration:.15}},{items[i+1][1]-.15});')
        body.append(fragment+'</div></div>'+''.join(overlay)+'</div></section>')
    return ''.join(body),motion
