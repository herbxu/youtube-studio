"""Local visual research and selection. A match is a lead, never publication rights."""
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .core import digest, file_hash, probe, read, require, run, source, write, StudioError
from .rsi_evidence import has_text

POOL = "visual-pool.json"
STILLS = {".jpeg", ".jpg", ".png", ".webp"}
ROLES = {"record", "operation", "context", "illustration"}
ORIGINS = {"original", "official", "licensed", "generated", "simulation"}


def catalog(assets, *, import_selected=False):
    path = assets / POOL
    if not path.exists():
        return {}
    rows = read(source(assets, POOL))["assets"]
    require(isinstance(rows, list), "visual-pool.assets 须为数组")
    result = {}
    for row in rows:
        key = row["id"]
        require(isinstance(key, str) and re.fullmatch(r"[\w-]{1,80}", key) and key not in result,
                "候选素材 id 重复或无效")
        if row.get("library_id"):
            from .library import freeze
            if import_selected:
                frozen = freeze(row["library_id"],assets)
            else:
                records = read(source(assets,"media/library-manifest.json"))["assets"]
                frozen = next((r for r in records if r["id"]==row["library_id"]),None)
                require(frozen,"先用 scout 将选定素材复制到本期")
            require(frozen["type"] in ("image","video"),"素材须为图片或视频")
            row = {**frozen,**row,"path":frozen["path"],"sha256":frozen["sha256"]}
        require(isinstance(row["path"], str) and not Path(row["path"]).is_absolute(), "素材使用包内相对路径")
        result[key] = row
    return result


def inspect(path):
    info = probe(path)
    v = next((t for t in info["streams"] if t["codec_type"] == "video"
              and not t.get("disposition", {}).get("attached_pic")), None)
    require(v and v.get("width") and v.get("height"), "无可见画面")
    w,h = v["width"],v["height"]
    rotation = next((d["rotation"] for d in v.get("side_data_list", []) if "rotation" in d), 0)
    if abs(rotation) % 180 == 90:
        w,h = h,w
    still = path.suffix.lower() in STILLS
    require(still or path.suffix.lower() in {".mov",".mp4",".mkv",".webm",".m4v"}, "请先转换为本地位图或视频")
    length = None if still else float(v.get("duration") or info["format"]["duration"])
    require(still or (math.isfinite(length) and length > 0), "素材时长无效")
    return {"sha256":file_hash(path), "width":w, "height":h, "seconds":length, "still":still}


def unresolved(row, media, role):
    missing = [k for k in ("subject","action","origin","credit","rights","usage") if not has_text(row.get(k))]
    if row.get("sha256") != media["sha256"]:
        missing.append("待核对原件指纹")
    if row.get("cleared") is not True or row.get("kind") not in ORIGINS:
        missing.append("授权或来源类型未确认")
    if role!="illustration" and row.get("kind") in {"simulation","generated"}:
        missing.append("示意不能充当实证或现场画面")
    if role in {"record","operation"}:
        if not has_text(row.get("locator")):
            missing.append("缺页行或操作位置")
    return missing


def terms(value):
    text = str(value).lower()
    return set(re.findall(r"(?=([\u3400-\u9fff]{2}))",text)) | set(re.findall(r"[a-z0-9]+",text))


def sample(path, media, target):
    """Use actual decoded frames. Preserve aspect ratio for portraits and primary sources."""
    from PIL import Image, ImageStat
    times = [0] if media["still"] else [media["seconds"]*f for f in (.12,.5,.88)]
    tiles, metrics = [], []
    for n, at in enumerate(times):
        out = target/f"frame-{n}.png"
        run(["ffmpeg","-nostdin","-v","error","-ss",str(at),"-i",path,"-frames:v","1",
             "-vf","scale=480:270:force_original_aspect_ratio=decrease",out])
        with Image.open(out) as img:
            lum = img.convert("L")
            stat = ImageStat.Stat(lum)
            thumb = list(lum.resize((9,8)).getdata())
            fp = sum(int(thumb[i] > thumb[i+1]) << (i-i//9) for i in range(72) if i%9<8)
            metrics.append({"at":round(at,3),"luma":round(stat.mean[0],1),
                            "contrast":round(stat.stddev[0],1),"dhash":f"{fp:016x}"})
            tiles.append(img.convert("RGB"))
    sheet = Image.new("RGB",(480*len(tiles),270),"#ecf0f4")
    for n,img in enumerate(tiles):
        sheet.paste(img,(480*n+(480-img.width)//2,(270-img.height)//2))
    sheet.save(target/"strip.jpg",quality=94)
    return metrics


def scout(root, assets, review):
    from .cut_review import locked
    from .library import load
    doc = read(review)
    story = doc["story"]
    sources = doc.get("brief", {}).get("sources", {})
    library = [r for r in load()["assets"] if r["type"] in {"image","video"}]
    folder = root/"casting"
    with locked(root):
        pool = catalog(assets,import_selected=True)
        folder.mkdir(exist_ok=True)
        candidates, errors, seen = [], [], {}
        for key,row in pool.items():
            try:
                path = source(assets,row["path"])
                media = inspect(path)
                sha = media["sha256"]
                strip = folder/sha
                if not strip.exists():
                    with TemporaryDirectory(dir=folder) as tmp:
                        temp = Path(tmp)/"frames"
                        temp.mkdir()
                        write(temp/"samples.json", sample(path,media,temp))
                        require(file_hash(path) == sha,"取样期间素材变化")
                        temp.rename(strip)
                metrics = read(strip/"samples.json")
                mid = int(metrics[len(metrics)//2]["dhash"],16)
                near = [k for k,v in seen.items() if (mid^v).bit_count() <= 5]
                seen[key] = mid
                candidates.append({"id":key,**media,"strip":str(strip/"strip.jpg"),
                                   "samples":metrics,"similar_leads":near,"source":row.get("origin")})
            except (StudioError,ValueError,KeyError,OSError,TypeError) as exc:
                errors.append({"id":key,"error":str(exc)})
        board = []
        for i,beat in enumerate(story,1):
            query = " ".join(beat.get(k,"") for k in ("object","action"))
            role = beat.get("role","context")
            def match(row):
                return len(terms(query) & terms(" ".join(str(row.get(k,"")) for k in ("subject","action","tags","usage"))))
            ranked = []
            for media in candidates:
                row = pool[media["id"]]
                score = match(row)
                if score:
                    ranked.append({"id":row["id"],"subject":row.get("subject"),"action":row.get("action"),
                                   "locator":row.get("locator"),"matches":score,"check":unresolved(row,media,role)})
            ranked.sort(key=lambda r:(bool(r["check"]),-r["matches"]))
            leads = sorted((r for r in library if match(r)),key=match,reverse=True)
            board.append({"beat":i, "originals":[sources[k] for k in beat.get("source_ids", []) if k in sources],
                          "rights":beat.get("rights"), "query":query,"role":role,"local":ranked[:6],
                          "library_leads":[r["id"] for r in leads[:5]],
                          "missing":not any(not x["check"] for x in ranked),
                          "look_for": {"record":"同期原始披露及表头、行名、单位","operation":"官方操作或自录，含动作前因及结果",
                                       "context":"有年代与对象依据的现场画面","illustration":"自制机制动画或授权图解"}.get(role)})
        report = {"beats":board,"candidates":candidates,"errors":errors}
        path = folder/(digest(report)+".json")
        write(path,report)
        return {"board":str(path),"unmatched":[b["beat"] for b in board if b["missing"]],
                "errors":errors,"next":"逐一看 strip 对照原件和使用范围，把选中 id 写入 takes，原件与操作核对 subject 和定位。相似度仅用于筛查。"}


def select(assets, pool, pick, role):
    require(role in ROLES and pick in pool, f"未找到选定素材或用途无效 {pick}")
    row = pool[pick]
    media = inspect(source(assets,row["path"]))
    missing = unresolved(row,media,role)
    require(not missing, f"{pick} 不可用于 {role}，请核对 {missing}")
    safe = {k:row[k] for k in ("id","origin","rights","credit","usage","locator","kind","subject",
                "action","on_screen_credit","sha256","cleared") if k in row}
    return {**media, "asset":row["path"], "credit":row["credit"], "provenance":{**safe,"role":role}}

