"""Evidence shared by portable production, external cuts and final review."""
import re
import unicodedata
from pathlib import Path

from .aliyun_voice import endpoint
from .caption_review import inspect_captions
from .core import StudioError, digest, file_hash, read
from .portable import narration
from .rsi_contract import QUESTIONS


def metric(hits, total, observation):
    return {"passed":hits==total, "hits":hits, "total":total, "observation":observation}


def opening_span(cues, quote):
    """Measure the end of the entire quote, even when SRT wraps it across cues."""
    def compact(text):
        text = unicodedata.normalize("NFKC", text).casefold()
        return re.sub(r"[\s,。!?、:;“”‘’《》「」『』…]|(?<!\d)\.|\.(?!\d)", "", text)
    target = compact(quote)
    if not target:
        return None
    stream, owners = [], []
    for i, cue in enumerate(cues):
        part = compact(cue["text"])
        stream.append(part)
        owners.extend([i] * len(part))
    text = "".join(stream)
    # Do not mistake a fragment of a signed amount for the stated amount.
    pattern = (r"(?<![\d.+−-])" if target[0].isdigit() else "") + re.escape(target)
    if target[-1].isdigit():
        pattern += r"(?![\d.%])"
    match = re.search(pattern, text)
    if match:
        rows = cues[owners[match.start()]:owners[match.end()-1]+1]
        return {"start": rows[0]["start"], "end": rows[-1]["end"],
                "text": "".join(row["text"] for row in rows), "cues": [row["id"] for row in rows]}


def voice_receipt(path):
    record = read(path)
    if "response" not in record:
        if record.get("fingerprint") or not path.name.endswith(".receipt.json"):
            return record
        response = path.with_name(path.name.removesuffix(".receipt.json") + ".response.json")
        if not response.is_file():
            return record
        return voice_receipt(response)
    details = path.with_name(path.name.removesuffix(".response.json") + ".receipt.json")
    saved = read(details) if details.is_file() else {}
    if saved.get("request_id") != record["response"].get("request_id"):
        return {}
    return {**saved, "fingerprint": record["fingerprint"]}


def inventory(bundle, manifest, script, approval, qa):
    if not manifest or not script or approval.get("status")!="passed":
        return {"pending":["当期声画清单、已审脚本及证据"],"checks":{}}
    spec=read(manifest)
    plan=spec.get("production")
    if not plan:
        return {"pending":["九阶段实测清单"],"checks":{}}
    base=manifest.parent
    results={};pending=[]
    report=read(Path(approval["report"]))
    brief=report["brief"]
    paragraphs=narration(script)[1]
    results["作者意见映射"]=metric(len(brief["feedback"]),len(brief["feedback"]),brief["feedback"])
    results["研究核数"]=metric(len(brief["figures"]),len(brief["figures"]),[r["id"] for r in brief["figures"]])
    results["脚本六项"]=metric(6,6,approval["review_digest"])
    shots=plan.get("shots",[])
    times=[r["start"] for r in shots]
    good=sum(bool(r.get("purpose") and r.get("id")) for r in shots)
    if not shots or len(set(r["id"] for r in shots))!=len(shots) or times!=sorted(set(times)) or times[0]!=0 or times[-1]>=qa["duration"]:
        pending.append("完整按序分镜表")
    results["分镜贡献"]=metric(good,len(shots),shots)
    materials=plan.get("materials")
    if not isinstance(materials,list):
        pending.append("素材清单")
    else:
        matched=sum(bool(r.get("source") and r.get("usage") and (base/r["file"]).is_file()
                         and file_hash(base/r["file"])==r["sha256"]) for r in materials)
        results["素材来源"]=metric(matched,len(materials),[r["file"] for r in materials])
    voices=plan.get("voices",[])
    verified=[];requests={}
    for row in voices:
        i=row["paragraph"]
        receipt=voice_receipt(base/row["receipt"])
        raw=base/row["raw"]
        payload={"model":row["model"],"input":{"text":row["spoken"],"voice":plan["voice_id"],"format":"wav","sample_rate":24000}}
        if row.get("instruction"):
            payload["input"]["instruction"]=row["instruction"]
        fingerprint=digest({"payload":payload,"base_url":endpoint({"base_url":row["endpoint"]})})
        rid=receipt.get("request_id")
        if (0<i<=len(paragraphs) and row["script_text"]==paragraphs[i-1] and rid
                and receipt.get("fingerprint")==fingerprint and raw.is_file()
                and file_hash(raw)==row["sha256"]==receipt.get("audio_sha256")):
            verified.append(i)
            requests.setdefault(fingerprint,set()).add(rid)
    for attempt in plan.get("request_receipts", []):
        record = voice_receipt(base/attempt)
        if record.get("fingerprint") in requests and record.get("request_id"):
            requests[record["fingerprint"]].add(record["request_id"])
    results["阿里云正文"]=metric(len(set(verified)),len(paragraphs),sorted(verified))
    duplicate=sum(len(ids)-1 for ids in requests.values())
    # A sunk charge belongs in the cost review. Rebuilding a cut cannot reverse it.
    billing = {"duplicate_paid_requests": duplicate if results["阿里云正文"]["passed"] else None,
               "receipts_by_request": {key: sorted(ids) for key, ids in requests.items()}}
    av=qa.get("audiovisual",{})
    if av:
        for field,label in [("chapter_audio","逐章混音"),("navigation_samples","章节高亮与简介")]:
            if field == "navigation_samples" and not av.get("navigation_applicable", True):
                continue
            rows=av[field]
            results[label]=metric(sum(x["passed"] for x in rows),len(rows),rows)
        if any(i["id"]=="description" for i in av["issues"]):
            results.setdefault("章节高亮与简介", metric(0, 1, av["issues"]))["passed"]=False
    if plan.get("captions"):
        try:
            cap=inspect_captions(bundle,plan["captions"],base,qa["duration"])
        except (OSError, ValueError, KeyError, StudioError) as exc:
            cap={"status":"failed","total":0,"within_200ms":0,"cues":[],"error":str(exc)}
        results["字幕文本与时序"]={"passed":cap["status"]=="passed","hits":cap["within_200ms"],"total":cap["total"],"observation":cap}
        first=opening_span(cap["cues"], brief["opening_quote"])
        opening_ok = bool(first and ("story" in report or first["end"] <= 30))
        results["开场问题" if brief.get("schema")=="editorial/2" else "开篇投资选择"]={"passed":opening_ok,"hits":int(opening_ok),
                            "total":1,"observation":first}
        windows=av.get("numbers",[])
        marked=[c for c in cap["cues"] if c["critical"]]
        covered=sum(any(w["passed"] and w["start"]<=c["spoken"]+.001 and w["end"]>=c["end"]-.001 for w in windows) for c in marked)
        results["关键报数混音"]=metric(covered,len(marked),"每条关键口播均有包含该句的人声与器乐实测窗口")
    else:
        pending.append("全片字幕逐条实测和开篇口播时点")
    if not isinstance(plan.get("pronunciations"),list) or not plan["pronunciations"]:
        pending.append("关键读音逐条清单")
    if "joins" not in plan or not isinstance(plan["joins"],list):
        pending.append("报幕与正文接缝清单")
    if not av:
        pending.append("最终解码的配乐、报数与章节检查")
    return {"schema":2,"billing":billing,"checks":results,"pending":pending,"shots":[r["id"] for r in shots],
            "pronunciations":plan.get("pronunciations",[]),"joins":plan.get("joins",[]),
            "short_title":plan.get("short_title",True),"topic":plan.get("topic",script.stem),"feedback":brief["feedback"]}


SIZES=("1280x720","1920x1080")


def pronunciation_items(contract):
    captions = contract.get("checks", {}).get("字幕文本与时序", {}).get("observation", {})
    numbers = [f'{cue["start"]:.2f}s {cue["text"]}' for cue in captions.get("cues", []) if cue["critical"]]
    return list(dict.fromkeys([*contract.get("pronunciations", []), *numbers]))


def review_form(contract):
    return {"desktop":{size:{"shots":[],"cover_lines":None,"opening_title_lines":None,"obstructions":None,"overflows":None,
                             "production_labels":None,"observation":""} for size in SIZES},
            "pronunciations":{item:None for item in pronunciation_items(contract)},
            "joins":{item:None for item in contract.get("joins",[])},
            "recall":{q:{"answer":"","correct":None} for q in contract.get("questions", QUESTIONS)},
            "feedback":{n["request"]:{"observation":"","passed":None} for n in contract.get("feedback",[])}}


def manual_status(contract, form):
    pending=[];failed=[]
    def score(label, ready, ok):
        if not ready:pending.append(label)
        elif not ok:failed.append(label)
    for size in SIZES:
        row=form.get("desktop",{}).get(size,{})
        counts=[row.get(k) for k in ("obstructions","overflows","production_labels")]
        ready=bool(contract.get("shots") and row.get("observation") and all(type(v) is int and v>=0 for v in counts)
                   and set(row.get("shots",[]))==set(contract["shots"]) and type(row.get("cover_lines")) is int
                   and type(row.get("opening_title_lines")) is int)
        short=contract.get("short_title",True)
        score(size+" 全镜及两处封面",ready,all(v==0 for v in counts) and
              (not short or row.get("cover_lines")==row.get("opening_title_lines")==1))
    for key, label in [("pronunciations","读音"),("joins","接缝实听")]:
        for item in (pronunciation_items(contract) if key == "pronunciations" else contract.get(key, [])):
            row=form.get(key,{}).get(item) or {}
            score(label+" "+item, isinstance(row,dict) and bool(row.get("observation")) and type(row.get("errors")) is int,
                  isinstance(row,dict) and row.get("errors")==0)
    for q in contract.get("questions", QUESTIONS):
        a=form.get("recall",{}).get(q,{})
        answered = (isinstance(a, dict) and isinstance(a.get("answer"), str)
                    and bool(a["answer"].strip()) and type(a.get("correct")) is bool)
        score(q, answered, answered and a["correct"])
    for comment in contract.get("feedback",[]):
        a=form.get("feedback",{}).get(comment["request"],{})
        score(comment["request"],bool(a.get("observation")) and type(a.get("passed")) is bool,a.get("passed") is True)
    return pending,failed


def first_check(folder):
    candidate=read(folder/"candidate.json")
    qa=candidate["machine"]
    inventory=qa.get("inventory",{})
    # Registration precedes the first viewing. Never score an empty review as a failure.
    checks = {name: row["passed"] for name, row in inventory.get("checks", {}).items()
              if row.get("total") or not row["passed"]}
    pending = list(inventory.get("pending", []))
    for label, status in (("解码与导出", qa.get("machine_checks")),
                          ("实片声画", qa.get("audiovisual", {}).get("status"))):
        if status in ("passed", "failed"):
            checks[label] = status == "passed"
        else:
            pending.append(label)
    review = read(folder/"review.json")
    missing, failed = manual_status(inventory, review.get("quantified", {}))
    pending.extend(missing)
    checks.update({label: False for label in failed})
    for label, row in [("连续观看", review.get("continuous_viewing", {})),
                       ("全片听审", review.get("listening", {})), *review.get("goals", {}).items()]:
        if row.get("status") in ("passed", "failed") and row.get("observation"):
            checks[label] = row["status"] == "passed"
        else:
            pending.append(label)
    pending = list(dict.fromkeys(pending))
    return {"hits": sum(checks.values()), "total": len(checks) + len(pending), "checks": checks,
            "measured_total": len(checks), "failed": len(checks) - sum(checks.values()),
            "pending": pending, "basis": "measured_at_registration"}
