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
    if (root/"current.json").is_file():
        active = read(root/"current.json")["round"]
        require((root/active) in folders, "候选目录缺失")
        folders = folders[:folders.index(root/active)+1]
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
    inventory = latest["machine"].get("inventory", {})
    costs = inventory.get("checks", {}).get("重复付费请求", {})
    duplicates = inventory.get("billing", {}).get("duplicate_paid_requests",
        costs.get("hits") if costs.get("passed") or costs.get("total") else None)
    review=read(folders[-1]/"review.json")
    full=review.get("continuous_viewing",{}).get("speed")==1 and all(review.get(x,{}).get("status")=="passed" and review[x].get("observation") and review[x].get("start")==0 and
             abs(review[x].get("end",-1)-latest["machine"]["duration"])<=.05 for x in ("listening","continuous_viewing"))
    from .audience import pending_review, project
    if latest["machine"].get("production"):
        full = full and not pending_review(review, latest)
    from .first_listener import comparison_report
    work = latest["machine"].get("acceptance",{}).get("root")
    script = latest["machine"].get("editorial",{}).get("script_sha256")
    return {"rework": edit_metrics(folders),
            "comparison":comparison_report(Path(work), script) if work and script else {"status":"unrecorded"},
            "movie_sha256":latest.get("files",{}).get("正片.mp4"),
            "publication": project(folders[-1])["publication"] if (folders[-1]/"publication.json").exists() else "unrecorded",
            "topic":latest["machine"].get("inventory",{}).get("topic") or first["destination"],
            "candidate":latest["key"],"first_pass":first_results,
            "first_found_in_final_review":sum(v=="final_review" for v in found.values()) if full else None,
            "repair_rounds":{k:(b-a if b is not None else None) for k,(a,b) in rounds.items()},
            "duplicate_paid_requests":duplicates}


def publication_followup(episodes):
    groups, seen, movies = {}, set(), set()
    for e in episodes:
        row = e.get("publication")
        if not isinstance(row,dict) or not row.get("evidence_intact") or row.get("visibility")!="public":
            continue
        if not (row.get("video_id") and row.get("candidate")==e.get("candidate") and e.get("movie_sha256")
                and row.get("movie_sha256")==e["movie_sha256"]):
            continue
        require(row["video_id"] not in seen and e["movie_sha256"] not in movies, "同一作品不能重复计入三期")
        seen.add(row["video_id"])
        movies.add(e["movie_sha256"])
        stats = row.get("analytics") or {}
        if all(stats.get(k) is not None for k in ("retention_30s_pct","impressions","ctr_pct","window","traffic_source")):
            key = (stats["window"],stats["traffic_source"])
            groups.setdefault(key,[]).append({"topic":e["topic"],"video_id":row["video_id"],
                                              "analytics":stats, "comparison":e.get("comparison"),
                                              "rework":e.get("rework")})
    return {"verified_public":len(seen),"comparable":[{"window":k[0],"traffic_source":k[1],"episodes":v}
                                                      for k,v in groups.items()],
            "three_episode_review_due":any(len(v)>=3 for v in groups.values())}


def summarize(roots):
    episodes=[episode_metrics(r) for r in roots]
    require(len({e["topic"] for e in episodes})==len(episodes),"同一期多轮不能作多期统计")
    known=[e["first_pass"] for e in episodes if (e["first_pass"] or {}).get("basis") == "measured_at_registration"]
    recurring = {}
    for episode in episodes:
        for name, rows in episode["rework"]["families"].items():
            recurring.setdefault(name,[]).append({"topic":episode["topic"], "locations":rows})
    return {"episodes":episodes,"episode_count":len(episodes),
            "cross_episode_leads":{k:v for k,v in recurring.items() if len(v)>1},**publication_followup(episodes),
            "first_pass":{"hits":sum(r["hits"] for r in known),"total":sum(r["total"] for r in known),
                          "measured_total":sum(r["measured_total"] for r in known),
                          "failed":sum(r["failed"] for r in known),
                          "pending":sum(len(r["pending"]) for r in known),
                          "unclassified_episodes":len(episodes)-len(known)},
            "final_review_complete":sum(e["first_found_in_final_review"] is not None for e in episodes)}


def edit_metrics(folders):
    """Durations are unioned per timeline. Unknowns must not silently become zero."""
    from .audience import num
    origins = {}
    repair_stages = {}
    families = {}
    times = {}
    missing = []
    first = {}
    for folder in folders:
        meta = read(folder/"candidate.json")
        review = read(folder/"review.json")
        for row in review["issues"]:
            # Later source investigation can classify a blind report. A carried issue is not
            # a new miss, and a range from a different edit must never move to the first cut.
            movie = meta["files"]["正片.mp4"]
            key = row["id"]
            saved, original, duration = first.setdefault(key,(dict(row),movie,meta["machine"]["duration"]))
            for field in ("origin_type","family","source","repair_stage"):
                if row.get(field) and not saved.get(field):
                    saved[field] = row[field]
            if movie == original and row.get("affected_ranges") and not saved.get("affected_ranges"):
                saved["affected_ranges"] = row["affected_ranges"]
    for key,(row,movie,duration) in first.items():
        origin = row.get("origin_type") or "unclassified"
        origins[origin] = origins.get(origin,0)+1
        if origin != "production_miss" or row.get("file", "正片.mp4") != "正片.mp4":
            continue
        stage = row.get("repair_stage") or "unclassified"
        repair_stages.setdefault(stage,[]).append(key)
        if row.get("family"):
            families.setdefault(row["family"], []).append({"id":key,"movie":movie,
                "time":row.get("time"),"source":row.get("source"),"criterion":row.get("criterion")})
        ranges = row.get("affected_ranges")
        if not isinstance(ranges, list) or not ranges or not all(
                isinstance(pair,list) and len(pair)==2 and all(num(x) for x in pair)
                and 0 <= pair[0] < pair[1] <= duration+.05 for pair in ranges):
            missing.append(key)
        else:
            times.setdefault(movie, []).extend(ranges)
    seconds = {}
    for key, spans in times.items():
        end = total = 0
        for a,b in sorted(spans):
            total += max(0,b-max(end,a))
            end = max(b,end)
        seconds[key] = round(total,3)
    return {"classified_issues": origins, "return_to":repair_stages, "production_issue_seconds_by_movie": seconds or None,
            "missing_ranges": missing, "families":families,
            "repeated_families": {k:[r["id"] for r in v] for k,v in families.items() if len(v)>1},
            "note": "按发现版本合并已知问题区间。跨版不相加，不能推算工时。"}
