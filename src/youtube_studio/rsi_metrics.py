"""Validate a proposed regression on real cuts and measure each distinct episode once."""
from pathlib import Path

from .av_review import inspect_av
from .caption_review import inspect_captions
from .core import file_hash, read, require
from .cut_review import inspect_review


def benchmark(path):
    plan=read(path)
    tests=plan["rules"]
    require(tests and set(tests)<= {"navigation_samples","switches","chapter_audio","numbers","subtitle_timing"},
            "未指定可实测的规则")
    cases=[]
    for role in ("old","fixed","independent"):
        spec=plan[role]
        bundle=path.parent/spec["bundle"]
        manifest=path.parent/spec["manifest"]
        av=inspect_av(bundle,manifest)
        measured={}
        for field in tests:
            if field=="subtitle_timing":
                cap=inspect_captions(bundle,read(manifest)["production"]["captions"],manifest.parent,av["duration"])
                measured[field]={"passed":cap["status"]=="passed","total":cap["total"],"hits":cap["within_200ms"]}
            else:
                rows=av[field]
                measured[field]={"passed":bool(rows) and all(r["passed"] for r in rows),"total":len(rows),
                                 "hits":sum(r["passed"] for r in rows),"observations":rows}
        cases.append({"role":role,"topic":spec["topic"],"movie":av["movie_sha256"],"checks":measured})
    old,new,independent=cases
    require(old["topic"]==new["topic"]!=independent["topic"] and len({c["movie"] for c in cases})==3,
            "需要同题旧片、新片和另一选题的三个不同文件")
    result={}
    for field in tests:
        checks=[c["checks"][field] for c in cases]
        hits=sum([checks[0]["total"]>0 and not checks[0]["passed"],checks[1]["passed"],checks[2]["passed"]])
        result[field]={"hits":hits,"total":3,"status":"validated" if hits==3 else "candidate"}
    return {"rules":result,"cases":cases}


def episode_metrics(root):
    folders=sorted(root.glob("round-*"))
    require(folders,"找不到候选轮次")
    first=read(folders[0]/"candidate.json")
    latest=read(folders[-1]/"candidate.json")
    first_results=read(folders[0]/"first-check.json") if (folders[0]/"first-check.json").exists() else None
    found={}; rounds={}
    for idx,folder in enumerate(folders):
        meta=read(folder/"candidate.json")
        for item in read(folder/"review.json")["issues"]:
            found.setdefault(item["id"],item.get("found_in","review"))
            start,end=rounds.setdefault(item["id"],[idx,None])
            if item.get("status")=="fixed" and end is None:
                rounds[item["id"]][1]=idx
        for name,check in meta["machine"].get("inventory",{}).get("checks",{}).items():
            if not check["passed"]:
                rounds.setdefault(name,[idx,None])
            elif name in rounds and rounds[name][1] is None:
                rounds[name][1]=idx
            if name == "字幕文本与时序":
                for cue in check["observation"].get("cues", []):
                    key = f'caption-{cue["id"]}'
                    corrected = (cue["valid_time"] and cue["text_match"]
                                 and cue["error"] is not None and cue["error"] <= .20)
                    if not check["passed"] and not corrected:
                        rounds.setdefault(key, [idx, None])
                    elif corrected and key in rounds and rounds[key][1] is None:
                        rounds[key][1] = idx
    costs=latest["machine"].get("inventory",{}).get("checks",{}).get("重复付费请求",{})
    review=read(folders[-1]/"review.json")
    full=review.get("continuous_viewing",{}).get("speed")==1 and all(review.get(x,{}).get("status")=="passed" and review[x].get("observation") and review[x].get("start")==0 and
             abs(review[x].get("end",-1)-latest["machine"]["duration"])<=.05 for x in ("listening","continuous_viewing"))
    return {"topic":latest["machine"].get("inventory",{}).get("topic") or first["destination"],
            "candidate":latest["key"],"first_pass":first_results,
            "first_found_in_final_review":sum(v=="final_review" for v in found.values()) if full else None,
            "repair_rounds":{k:(b-a if b is not None else None) for k,(a,b) in rounds.items()},
            "duplicate_paid_requests":costs.get("hits") if costs.get("passed") or costs.get("total") else None}


def summarize(roots):
    episodes=[episode_metrics(r) for r in roots]
    require(len({e["topic"] for e in episodes})==len(episodes),"同一期多轮不能作多期统计")
    known=[e["first_pass"] for e in episodes if e["first_pass"]]
    return {"episodes":episodes,"episode_count":len(episodes),"three_episode_review_due":len(episodes)>=3,
            "first_pass":{"hits":sum(r["hits"] for r in known),"total":sum(r["total"] for r in known)},
            "final_review_complete":sum(e["first_found_in_final_review"] is not None for e in episodes)}
