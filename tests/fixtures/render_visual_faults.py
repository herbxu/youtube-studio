"""Offline encoded-video fault fixture; no network, TTS or production assets."""
import argparse
import json
import subprocess
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

parser = argparse.ArgumentParser()
parser.add_argument("source")
parser.add_argument("output")
parser.add_argument("--mode", default="normal")
args = parser.parse_args()
if args.mode == "fail":
    raise SystemExit(7)
if args.mode == "timeout":
    time.sleep(20)
config = json.loads(Path(args.source).read_text())
if args.mode == "ignore":
    config = {"caption_x": 130, "hold_until": .3}
font = ImageFont.load_default(size=20)
frames = bytearray()
for n in range(40):
    t = n/10
    im = Image.new("RGB", (320, 180), (245, 247, 250))
    draw = ImageDraw.Draw(im)
    draw.text((15, 8), "EVIDENCE", font=font, fill=(20, 20, 20))
    if t < config["hold_until"] or t >= 1.5:
        draw.rectangle((40, 55, 260, 105), fill=(50, 95, 170))
    x = config["caption_x"]
    y = 148
    if args.mode == "regress" and config["hold_until"] > 1:
        y = 120  # A regression introduced by the deliberately broken renderer.
    draw.text((x, y), "CAPTION", font=font, anchor="mt", fill=(20, 20, 20))
    draw.rectangle((290, 147, 312, 164), fill=(20, 20, 20))
    frames.extend(im.tobytes())
Path(args.output).parent.mkdir(parents=True, exist_ok=True)
subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                "-s", "320x180", "-r", "10", "-i", "pipe:0", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
                "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", args.output],
               input=frames, check=True)
