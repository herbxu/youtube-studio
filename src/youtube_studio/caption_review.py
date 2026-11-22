"""Measure spoken and burned-in caption starts against the actual upload track."""
import math
import re
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .core import file_hash, probe, read, require


def read_srt(path):
    def seconds(raw):
        h, m, sec, ms = map(int,re.split("[:,]",raw))
        require(m<60 and sec<60, "SRT 时间超出范围")
        return 3600*h+60*m+sec+ms/1000
    rows = []
    for index, block in enumerate(re.split(r"\n\s*\n",path.read_text(encoding="utf-8-sig").strip()),1):
        lines = block.splitlines()
        require(len(lines)>=3 and lines[0]==str(index),"SRT 编号或文本缺失")
        time = re.fullmatch(r"(\d{2,}:\d\d:\d\d,\d{3}) --> (\d{2,}:\d\d:\d\d,\d{3})",lines[1])
        require(time, "SRT 时码错误")
        rows.append({"text":"".join(lines[2:]),"start":seconds(time[1]),"end":seconds(time[2])})
    return rows


def screen_starts(movie, cues, style, base):
    """Compare encoded pixels to glyphs rendered from the SRT, including their dark backing."""
    x,y,w,h = style["box"]
    small=(w//3,h//3)
    font=ImageFont.truetype(str(base/style["font"]),style["size"])
    if "weight" in style:
        font.set_variation_by_axes([style["weight"]])
    references=[]
    for cue in cues:
        plate=Image.new("L",(w,h),45)
        draw=ImageDraw.Draw(plate)
        draw.text((w//2,h//2-1),cue["text"],anchor="mm",font=font,fill=255)
        target=np.asarray(plate.resize(small,Image.Resampling.BOX),dtype=float)
        rr,cc=np.where(target>100)
        require(len(rr) and cc.min()>1 and cc.max()<small[0]-2,"字幕字模越界或为空")
        bounds=np.s_[rr.min()-1:rr.max()+2,cc.min()-1:cc.max()+2]
        references.append((bounds,target[bounds]))
    fps=float(Fraction(next(s for s in probe(movie)["streams"] if s["codec_type"]=="video")["avg_frame_rate"]))
    cmd=["ffmpeg","-nostdin","-v","error","-i",str(movie),"-map","0:v:0","-vf",
         f"crop={w}:{h}:{x}:{y},scale={small[0]}:{small[1]}:flags=area,format=gray",
         "-fps_mode","passthrough","-f","rawvideo","-"]
    seen=[[] for _ in cues]
    with subprocess.Popen(cmd,stdout=subprocess.PIPE) as proc:
        frame=0;first=0
        while data:=proc.stdout.read(small[0]*small[1]):
            require(len(data)==small[0]*small[1],"解码字幕帧不完整")
            image=np.frombuffer(data,np.uint8).reshape(small[::-1])
            t=frame/fps
            while first<len(cues) and cues[first]["end"]+.6<t:
                first+=1
            for i in range(first,len(cues)):
                if cues[i]["start"]-.6>t:
                    break
                box,ref=references[i]
                error=np.abs(image[box]-ref)
                if error.mean()<21 and error[ref>150].mean()<34:
                    seen[i].append(round(t,4))
            frame+=1
        require(proc.wait()==0,"字幕画面解码失败")
    return [times[0] if times else None for times in seen]


def caption_result(cues, spoken, starts, duration):
    require(len(cues)==len(spoken)==len(starts) and cues, "口播、画内字幕和 SRT 必须逐条覆盖")
    rows=[]
    for i,(cue,voice,frame) in enumerate(zip(cues,spoken,starts)):
        require(type(voice["start"]) in (int,float) and math.isfinite(voice["start"])
                and 0<=voice["start"]<duration and type(voice.get("critical")) is bool,"口播定位或报数标记缺失")
        error=None if frame is None else round(max(abs(frame-voice["start"]),abs(cue["start"]-voice["start"])),4)
        rows.append({**cue,"id":i+1,"spoken":voice["start"],"screen":frame,"error":error,"critical":voice["critical"],
                     "text_match":frame is not None and cue["text"]==voice["text"],
                     "valid_time":0<=cue["start"]<cue["end"]<=duration+.001 and (i==0 or cues[i-1]["end"]<=cue["start"])})
    matched=sum(r["text_match"] for r in rows)
    valid=sum(r["valid_time"] for r in rows)
    within=sum(r["error"] is not None and r["error"]<=.20 for r in rows)
    critical=[r for r in rows if r["critical"]]
    good=sum(r["error"] is not None and r["error"]<=.30 for r in critical)
    errors=sorted(r["error"] for r in rows if r["error"] is not None)
    return {"status":"passed" if matched==valid==len(rows) and within*100>=95*len(rows) and good==len(critical) else "failed",
            "total":len(rows),"matching":matched,"valid_time":valid,"within_200ms":within,
            "p95_seconds":errors[math.ceil(.95*len(rows))-1] if len(errors)==len(rows) else None,
            "critical_total":len(critical),"critical_within_300ms":good,"cues":rows}


def inspect_captions(bundle, spec, base, duration):
    movie=bundle/"正片.mp4"
    reference=read(base/spec["observations"])
    require(reference.get("audio_sha256")==audio_hash(movie),"发音定位必须属于同一条实际编码音轨")
    cues=read_srt(bundle/"中文字幕.zh-Hans.srt")
    if "style" in spec:
        starts=screen_starts(movie,cues,spec["style"],base)
    else:
        verified=read(base/spec["screen_log"])
        require(verified["movie_sha256"]==file_hash(movie),"实片字幕观察已过期")
        starts=[row["start"] if row["text"]==cue["text"] else None for cue,row in zip(cues,verified["cues"])]
    return caption_result(cues,reference["cues"],starts,duration)


def audio_hash(movie):
    return subprocess.check_output(["ffmpeg","-v","error","-i",str(movie),"-map","0:a:0","-c","copy",
                                    "-f","hash","-hash","sha256","-"],text=True).strip().split("=")[-1]
