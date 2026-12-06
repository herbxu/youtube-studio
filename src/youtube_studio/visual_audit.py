"""Independent measurements of encoded frames, never source-render comparisons.

ROIs, colours and thresholds are an episode's explicit inspection contract.
These measurements detect geometry/empty evidence, not meaning or taste.
"""
import math
import subprocess
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw

from .caption_review import read_srt
from .core import digest, file_hash, probe, require, write

VERSION = "encoded-visual/1"


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def box(value, width, height):
    require(isinstance(value, list) and len(value) == 4 and
            all(type(v) is int for v in value), "ROI 须为四个整数 x/y/width/height")
    x, y, w, h = value
    require(x >= 0 and y >= 0 and w > 0 and h > 0 and x+w <= width and y+h <= height,
            "ROI 超出实际画幅")
    return x, y, w, h


def colour(value):
    require(isinstance(value, list) and len(value) == 3 and
            all(type(v) is int and 0 <= v <= 255 for v in value), "需明确 RGB 颜色")
    return np.array(value, dtype=np.int16)


def validate(spec):
    require(spec.get("schema") == "encoded-visual/v1", "未知实帧检查契约")
    dims = spec.get("size")
    require(isinstance(dims, list) and len(dims) == 2 and
            all(type(v) is int and v > 0 for v in dims), "需明确画幅 size")
    w, h = dims
    step = spec.get("sample_step")
    require(numeric(step) and .04 <= step <= .5, "sample_step 须在 0.04—0.5 秒")
    cap = spec.get("caption")
    evidence = spec.get("evidence", [])
    require(isinstance(evidence, list) and (cap or evidence), "不能用空检查集宣告通过")
    if cap:
        box(cap["roi"], w, h)
        colour(cap["foreground"])
        for k in ("colour_tolerance", "center_tolerance", "min_pixels", "min_logo_gap"):
            require(numeric(cap.get(k)) and cap[k] >= 0, f"字幕缺有效阈值 {k}")
        require(cap["min_pixels"] > 0 and cap["colour_tolerance"] < 128, "字幕颜色/像素阈值无效")
        if cap.get("logo_box"):
            box(cap["logo_box"], w, h)
    ids = set()
    for row in evidence:
        require(isinstance(row.get("id"), str) and row["id"] and row["id"] not in ids,
                "证据区须有唯一 id")
        ids.add(row["id"])
        box(row["roi"], w, h)
        colour(row["background"])
        require(all(numeric(row.get(k)) for k in ("start", "end", "min_fraction", "colour_distance", "max_blank_seconds")),
                "证据区缺时段或阈值")
        require(0 <= row["start"] < row["end"] and 0 < row["min_fraction"] < 1 and
                0 < row["colour_distance"] < 255 and row["max_blank_seconds"] >= step,
                "证据区时间/阈值无效，空场容忍须至少一个采样间隔")
    return spec


def caption_measure(image, spec):
    a = np.asarray(image.convert("RGB"), dtype=np.int16)
    x, y, w, h = spec["roi"]
    mask = np.max(np.abs(a[y:y+h, x:x+w] - colour(spec["foreground"])), axis=2) <= spec["colour_tolerance"]
    ys, xs = np.where(mask)
    if len(xs) < spec["min_pixels"]:
        return {"visible": False, "pixels": len(xs)}
    left, right = int(xs.min()+x), int(xs.max()+x)
    top, bottom = int(ys.min()+y), int(ys.max()+y)
    center = (left+right)/2
    result = dict(visible=True, bounds=[left, top, right, bottom], center=center,
                  offset=center-image.width/2, clipped=left <= x or right >= x+w-1 or top <= y or bottom >= y+h-1)
    logo = spec.get("logo_box")
    if logo and top < logo[1]+logo[3] and bottom >= logo[1]:
        result["logo_gap"] = max(logo[0]-right, left-(logo[0]+logo[2]))
    else:
        result["logo_gap"] = None
    return result


def evidence_fraction(image, spec):
    x, y, w, h = spec["roi"]
    a = np.asarray(image.convert("RGB"), dtype=np.int16)[y:y+h, x:x+w]
    return float((np.max(np.abs(a-colour(spec["background"])), axis=2) >= spec["colour_distance"]).mean())


def extract(movie, frames, output):
    """One decode, original-resolution lossless screenshots; exact CFR frame ids."""
    output.mkdir(parents=True, exist_ok=True)
    select = "+".join(f"eq(n\\,{n})" for n in frames)
    # Keep a large selection out of argv and avoid stale images on resumed inspection.
    with TemporaryDirectory(dir=output.parent) as temporary:
        temp = Path(temporary)
        script = temp / "select.txt"
        script.write_text("select="+select)
        command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(movie), "-map", "0:v:0",
                   "-filter_script:v", str(script), "-fps_mode", "vfr", str(temp / "%06d.png")]
        proc = subprocess.run(command, capture_output=True, text=True, timeout=600)
        require(proc.returncode == 0, "实帧解码失败："+proc.stderr[-1500:])
        require(len(list(temp.glob("*.png"))) == len(frames), "实帧数量不足，不能以缺帧通过")
        for old in output.glob("*.png"):
            old.unlink()
        for fresh in temp.glob("*.png"):
            fresh.replace(output / fresh.name)
    files = sorted(output.glob("*.png"))
    require(len(files) == len(frames), "实帧数量不足，不能以缺帧通过")
    return dict(zip(frames, files))


def inspect(movie, srt, spec, output):
    spec = validate(spec)
    movie, output = Path(movie).resolve(), Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    before = file_hash(movie)
    meta = probe(movie)
    video = next(s for s in meta["streams"] if s["codec_type"] == "video")
    require([video["width"], video["height"]] == spec["size"], "实际画幅与检查契约不同")
    fps = float(Fraction(video["avg_frame_rate"]))
    require(fps > 0 and abs(fps-float(Fraction(video["r_frame_rate"]))) < .001,
            "当前实帧检测仅支持恒定帧率，不能猜测 VFR 秒点")
    duration = float(meta["format"]["duration"])
    require(not spec.get("caption") or srt is not None, "字幕检查需要同版 SRT")
    cues = read_srt(Path(srt)) if spec.get("caption") else []
    require(not spec.get("caption") or cues, "字幕检查不能跳过空 SRT")
    last = 0
    for c in cues:
        require(last <= c["start"] < c["end"] <= duration+.001, "字幕重叠或超出正片")
        last = c["end"]
    def frame(t):
        return min(int(duration*fps)-1, max(0, int(t*fps)))
    targets = {frame((c["start"]+c["end"])/2) for c in cues}
    windows = []
    for row in spec.get("evidence", []):
        require(row["end"] <= duration+.001, "证据检查时段超出正片")
        times = list(np.arange(row["start"], row["end"], spec["sample_step"]))
        times.append(max(row["start"], row["end"]-1/fps))
        ids = sorted({frame(t) for t in times})
        windows.append((row, ids))
        targets.update(ids)
    require(0 < len(targets) <= 20000, "实帧检查集为空或超过单次20000帧预算")
    files = extract(movie, sorted(targets), output / "frames")
    issues, observations = [], []
    def finding(code, identity, time, measurement, screenshots):
        issues.append(dict(id=code+":"+str(identity), code=code, subject=identity, time=time,
                           measurement=measurement, screenshots=[str(f) for f in screenshots]))
    for i, c in enumerate(cues):
        n = frame((c["start"]+c["end"])/2)
        with Image.open(files[n]) as im:
            m = caption_measure(im, spec["caption"])
        observations.append(dict(kind="caption", id=i, time=n/fps, **m, screenshot=str(files[n])))
        if not m["visible"]:
            finding("caption_missing", i, n/fps, m, [files[n]])
            continue
        if abs(m["offset"]) > spec["caption"]["center_tolerance"]:
            finding("caption_center", i, n/fps, m, [files[n]])
        if m["clipped"]:
            finding("caption_clipped", i, n/fps, m, [files[n]])
        if m["logo_gap"] is not None and m["logo_gap"] < spec["caption"]["min_logo_gap"]:
            finding("caption_logo", i, n/fps, m, [files[n]])
    for row, ids in windows:
        blank_start, blank_files = None, []
        for j, n in enumerate(ids):
            with Image.open(files[n]) as im:
                fraction = evidence_fraction(im, row)
            visible = fraction >= row["min_fraction"]
            observations.append(dict(kind="evidence", id=row["id"], time=n/fps, visible=visible,
                                     fraction=fraction, screenshot=str(files[n])))
            if not visible:
                if blank_start is None:
                    blank_start = n/fps
                blank_files.append(files[n])
            if blank_start is not None and (visible or j == len(ids)-1):
                end = n/fps if visible else row["end"]
                if end-blank_start >= row["max_blank_seconds"]-1e-6:
                    finding("evidence_blank", row["id"], [blank_start, end],
                            {"seconds": end-blank_start, "roi": row["roi"]},
                            [blank_files[0], blank_files[len(blank_files)//2], blank_files[-1]])
                blank_start, blank_files = None, []
    # Contact sheets are artifacts for an actual reviewer, not a pretend visual verdict.
    for page, start in enumerate(range(0, len(files), 24)):
        subset = list(files.items())[start:start+24]
        sheet = Image.new("RGB", (960, 204*math.ceil(len(subset)/3)), "white")
        draw = ImageDraw.Draw(sheet)
        for j, (n, f) in enumerate(subset):
            x, y = j % 3*320, j//3*204
            with Image.open(f) as im:
                sheet.paste(im.resize((320, 180)), (x, y))
            draw.text((x+4, y+182), f"{n/fps:.3f}s / frame {n}", fill="black")
        sheet.save(output / f"contact-{page:03}.jpg")
    require(file_hash(movie) == before, "检查期间正片发生变化")
    result = dict(schema=VERSION, movie_sha256=before, contract_sha256=digest(spec),
                  srt_sha256=file_hash(srt) if srt else None,
                  screenshot_sha256={str(p): file_hash(p) for p in files.values()},
                  status="failed" if issues else "passed",
                  duration=duration, frame_count=len(files), issues=issues, observations=observations,
                  limitations=["颜色分割只适用于契约声明的干净ROI；不是OCR或语义识别",
                               "字幕按每条中点测量，证据空场按sample_step采样；不声明检查所有视频帧",
                               "像素不空不代表证据正确；截图生成不等于已观看"],
                  review_tasks=["查看接续截图与连续片段", "完整有声听审及声音身份", "观众三问实际回答"])
    write(output / "report.json", result)
    return result
