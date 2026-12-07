#!/usr/bin/env python3
"""Render clean on-brand bumper cards with subtle motion.

The downloaded bumper rips are mostly 720p upscales of 360p clips, so the reel
pool looks soft. These cards are drawn at 1280x720, CRF 18, with a fade and a
line wipe, and they sit next to the rips in the same folder so the reel builder
can mix them.

    nix shell nixpkgs#ffmpeg-headless --command python3 cn_bumpers.py
"""
import argparse
import os
import subprocess
import sys
import tempfile

FFMPEG = "ffmpeg"
FONT = "/var/lib/cartoon-channel/LiberationSans-Regular.ttf"
WIDTH, HEIGHT, FPS, SECONDS = 1280, 720, 25, 6

CARDS = {
    "cn": [
        "CARTOON NETWORK CLASSIC",
        "We'll be right back",
        "Up next",
        "Back to the cartoon",
        "Stay tuned",
        "You're watching Cartoon Network Classic",
        "Cartoons, all day",
    ],
    "toonami": [
        "TOONAMI",
        "Stay gold",
        "Only on Toonami",
        "Up next",
        "We'll be right back",
        "Later",
    ],
    "adultswim": [
        "Up next",
        "Stay tuned",
        "All night",
        "Only on Adult Swim",
        "We'll be right back",
        "[as]",
    ],
}


def render(text, out):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as handle:
        handle.write(text)
        textfile = handle.name
    size = 72 if len(text) > 22 else 96
    fade = "if(lt(t,0.8),t/0.8,if(gt(t,5.2),(6-t)/0.8,1))"
    wipe = f"drawbox=x=0:y={HEIGHT//2 + size // 2 + 24}:w='iw*min(t/1.4,1)':h=2:color=white@0.85:t=fill"
    vf = (
        f"drawtext=fontfile={FONT}:textfile={textfile}:fontcolor=white:"
        f"fontsize={size}:x=(w-text_w)/2:y=(h-text_h)/2:alpha='{fade}',"
        + wipe
    )
    subprocess.run([
        FFMPEG, "-v", "error", "-y",
        "-f", "lavfi", "-i", f"color=c=black:s={WIDTH}x{HEIGHT}:r={FPS}:d={SECONDS}",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-shortest", "-vf", vf,
        "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
        "-profile:v", "high", "-level", "4.0",
        "-c:a", "aac", "-b:a", "128k", out,
    ], check=True)
    os.unlink(textfile)
    print(out, flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default="/media/Videos/Other Videos/cartoon-channel/breaks")
    parser.add_argument("--group", action="append", choices=sorted(CARDS), default=[])
    parser.add_argument("--text", default=None,
                        help="render one card with this text (use \n for a second line)")
    parser.add_argument("--out", default=None, help="output path for --text")
    args = parser.parse_args(argv)
    if args.text:
        if not args.out:
            parser.error("--text needs --out")
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        render(args.text.replace("\\n", "\n"), args.out)
        return 0
    groups = args.group or sorted(CARDS)
    for group in groups:
        target = os.path.join(args.root, group)
        os.makedirs(target, exist_ok=True)
        for index, text in enumerate(CARDS[group], start=1):
            out = os.path.join(target, f"{group}-card-{index:02d}.mp4")
            render(text, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
