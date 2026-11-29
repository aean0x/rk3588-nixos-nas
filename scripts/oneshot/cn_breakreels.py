#!/usr/bin/env python3
"""Render break reels for the cartoon channel.

A reel is the break the channel plays between two episodes:

    CN bumper -> music video -> music video -> CN bumper

Rendered once, at the house format (1280x720, H.264 8-bit 4:2:0, AAC stereo),
so the copy-only channel can stitch it into the HLS playlist without a
resolution change on every bumper. The deco filler points at the reel folder,
so a one-reel gap plays one item and a longer gap plays two, instead of a pile
of 15-second bumpers.

    nix shell nixpkgs#ffmpeg-headless --command \
        python3 cn_breakreels.py --count 6

Reels land in the Other Videos tree under `breakreel/`; the folder name is the
tag that the `BRK-REEL` smart collection matches.
"""
import argparse
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_BUMPERS = "/media/Videos/Other Videos/cartoon-channel/breaks/cn"
DEFAULT_MUSIC = "/media/Videos/Music Videos"
DEFAULT_OUT = "/media/Videos/Other Videos/cartoon-channel/breakreel"
FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
WIDTH = 1280
HEIGHT = 720
FPS = 30000 / 1001


def duration(path):
    result = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path],
        capture_output=True,
        text=True,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        return None


def collect(root, suffixes):
    found = []
    for base, _dirs, files in os.walk(root):
        for name in files:
            if Path(name).suffix.lower() in suffixes:
                found.append(os.path.join(base, name))
    return sorted(found)


def normalise(path, target, seconds=None):
    """Decode one input into the house format for the concat step."""
    command = [
        FFMPEG, "-v", "error", "-y", "-i", path,
        "-t", str(seconds) if seconds else "9999",
        "-vf", f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
               f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,fps={FPS:.6f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.0",
        "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "48000",
        "-movflags", "+faststart", target,
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip()[-400:])


def build_reel(bumpers, videos, out_path):
    with tempfile.TemporaryDirectory(prefix="reel-") as tmp:
        parts = []
        # Two bumpers: one to open the break, one to close it.
        for index, bumper in enumerate(random.sample(bumpers, 2)):
            part = os.path.join(tmp, f"b{index}.mp4")
            normalise(bumper, part, seconds=12)
            parts.append(part)
        for index, video in enumerate(videos):
            part = os.path.join(tmp, f"v{index}.mp4")
            normalise(video, part)
            parts.append(part)
        # Order: bumper, videos, bumper.
        ordered = [parts[0], *parts[1:-1], parts[-1]]
        listing = os.path.join(tmp, "list.txt")
        with open(listing, "w", encoding="utf-8") as handle:
            for part in ordered:
                handle.write(f"file '{part}'\n")
        # The parts already use identical parameters, so the join is a copy.
        result = subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing,
             "-c", "copy", "-movflags", "+faststart", out_path],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip()[-400:])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bumpers", default=DEFAULT_BUMPERS)
    parser.add_argument("--music", default=DEFAULT_MUSIC)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--count", type=int, default=6)
    parser.add_argument("--videos", type=int, default=2, help="music videos per reel")
    parser.add_argument("--prefix", default="reel")
    args = parser.parse_args(argv)

    bumpers = collect(args.bumpers, {".mp4", ".mkv", ".webm"})
    videos = [
        path for path in collect(args.music, {".mp4", ".mkv", ".webm"})
        if (duration(path) or 0) >= 150
    ]
    if len(bumpers) < 2 or len(videos) < args.videos:
        print(f"need 2 bumpers and {args.videos} videos, "
              f"found {len(bumpers)} and {len(videos)}")
        return 2
    os.makedirs(args.out, exist_ok=True)
    random.seed()
    for index in range(1, args.count + 1):
        target = os.path.join(args.out, f"{args.prefix}-{index:02d}.mp4")
        if os.path.exists(target):
            print(f"skip existing {target}")
            continue
        chosen = random.sample(videos, args.videos)
        print(f"reel {index}: " + ", ".join(os.path.basename(v)[:40] for v in chosen), flush=True)
        try:
            build_reel(bumpers, chosen, target)
        except RuntimeError as exc:
            print(f"  failed: {exc}")
            continue
        length = duration(target)
        print(f"  wrote {target} ({length / 60:.1f} min)" if length else f"  wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
