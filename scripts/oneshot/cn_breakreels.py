#!/usr/bin/env python3
"""Render break reels for the cartoon channel.

One reel is one break:

    CN bumper -> one music video -> low-key filler bed -> CN bumper

The filler bed is the off-air slate (or any calm clip), looped to length and
faded, so a short gap trims the bed instead of cutting a music video in half.
Every part is loudness-normalised on the way in, so a quiet bumper and a loud
music video end up at the same level inside the reel.

Rendered at the house format (1280x720, H.264 8-bit 4:2:0, AAC stereo) because
the channel streams by copy.

    nix shell nixpkgs#ffmpeg-headless --command \
        python3 cn_breakreels.py --count 6

Reels land in the Other Videos tree under `breakreel/`; the folder name is the
tag that the `BRK-REEL` smart collection matches.
"""
import argparse
import glob
import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_BUMPERS = "/media/Videos/Other Videos/cartoon-channel/breaks/cn"
DEFAULT_MUSIC = "/media/Videos/Music Videos"
DEFAULT_FILLER = "/media/Videos/Other Videos/cartoon-channel/offair/offair-music.mp4"
DEFAULT_OUT = "/media/Videos/Other Videos/cartoon-channel/breakreel"
FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
WIDTH = 1280
HEIGHT = 720
FPS = 30000 / 1001
DEFAULT_LUFS = -21.5

def loudness(lufs):
    return f"loudnorm=I={lufs}:TP=-2:LRA=11"


def probe(path):
    result = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries",
         "stream=codec_type,width,height:format=duration",
         "-of", "json", path],
        capture_output=True,
        text=True,
    )
    try:
        payload = json.loads(result.stdout)
        duration = float(payload["format"]["duration"])
    except (ValueError, KeyError):
        return None
    video = next(
        (s for s in payload.get("streams") or [] if s.get("codec_type") == "video"),
        {},
    )
    return {"duration": duration, "height": int(video.get("height") or 0)}


def collect(root, suffixes):
    found = []
    for base, _dirs, files in os.walk(root):
        for name in files:
            if Path(name).suffix.lower() in suffixes:
                found.append(os.path.join(base, name))
    return sorted(found)


def clean_bumpers(paths, min_height=720, low=4, high=20):
    """Keep bumpers that are HD, sane length and actually bumpers."""
    kept = []
    for path in paths:
        info = probe(path)
        if not info:
            continue
        if info["height"] < min_height:
            continue
        if not low <= info["duration"] <= high:
            continue
        kept.append(path)
    return kept


def encode_part(path, target, seconds, lufs=DEFAULT_LUFS, loop=False, fade=None):
    """Decode one input into the house format, loudness-normalised."""
    command = [FFMPEG, "-v", "error", "-y"]
    if loop:
        command += ["-stream_loop", "-1"]
    command += ["-i", path, "-t", str(seconds)]
    if fade:
        audio = (
            f"{loudness(lufs)},afade=t=in:st=0:d=1.5,"
            f"afade=t=out:st={max(0, seconds - 2)}:d=2"
        )
    else:
        audio = loudness(lufs)
    command += [
        "-vf", f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
               f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS:.6f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-threads", "2",
        "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.0",
    ]
    command += [
        "-af", audio,
        "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "48000",
        "-movflags", "+faststart", target,
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip()[-400:])


def build_reel(bumpers, video, filler, out_path, filler_seconds, lufs=DEFAULT_LUFS,
               bed_lufs=None, tail=None):
    if bed_lufs is None:
        # The bed is background music under a slate: keep it well below the
        # programming so it reads as a quiet room, not a music bed.
        bed_lufs = lufs - 10.5
    # One bumper only: the reel opens the break and ends in the filler bed, so
    # a break that needs two reels can never put two bumpers back to back.
    opener = random.choice(bumpers)
    with tempfile.TemporaryDirectory(prefix="reel-") as tmp:
        parts = []
        first = os.path.join(tmp, "open.mp4")
        # Use the bumper's real length; a fixed 12 s cut long AS cards. The
        # deco's trim-to-fit absorbs any extra seconds.
        bumper_info = probe(opener) or {}
        encode_part(opener, first, min(bumper_info.get("duration") or 12, 30), lufs)
        parts.append(first)
        music = os.path.join(tmp, "music.mp4")
        encode_part(video, music, probe(video)["duration"], lufs)
        parts.append(music)
        bed = os.path.join(tmp, "bed.mp4")
        encode_part(filler, bed, filler_seconds, bed_lufs, loop=True, fade=True)
        parts.append(bed)
        if tail:
            # The faithful order: break opener, content, bed, return card
            # ("Up next: <show>") right before the next programme.
            ending = os.path.join(tmp, "tail.mp4")
            tail_info = probe(tail) or {}
            encode_part(tail, ending, min(tail_info.get("duration") or 8, 30), lufs)
            parts.append(ending)
        listing = os.path.join(tmp, "list.txt")
        with open(listing, "w", encoding="utf-8") as handle:
            for part in parts:
                handle.write(f"file '{part}'\n")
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
    parser.add_argument("--bumper-list", default=None,
                        help="JSON list of approved bumper paths; overrides --bumpers")
    parser.add_argument("--min-bumper-height", type=int, default=720,
                        help="source height floor for bumpers (SD City bumps pass 360)")
    parser.add_argument("--tail-bumper", default=None,
                        help="bumper appended after the bed, e.g. an Up next card")
    parser.add_argument("--music", default=DEFAULT_MUSIC)
    parser.add_argument("--filler", default=DEFAULT_FILLER)
    parser.add_argument("--filler-dir", default=None,
                        help="pick a random offair-music-*.mp4 from this directory per reel")
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--count", type=int, default=6)
    parser.add_argument("--videos", type=int, default=1, help="music videos per reel")
    parser.add_argument("--filler-seconds", type=int, default=420)
    parser.add_argument("--lufs", type=float, default=DEFAULT_LUFS,
                        help="integrated loudness target (default -21.5)")
    parser.add_argument("--bed-lufs", type=float, default=None,
                        help="bed target (default: 10.5 dB below --lufs)")
    parser.add_argument("--prefix", default="reel")
    parser.add_argument("--used-file", default=None,
                        help="JSON list of tracks already used by an earlier reel")
    parser.add_argument("--allow-file", default=None,
                        help="JSON list of approved track paths; only these are used")
    parser.add_argument("--max-height", type=int, default=1080,
                        help="skip videos taller than this (default 1080)")
    args = parser.parse_args(argv)

    if args.bumper_list:
        approved = json.load(open(args.bumper_list, encoding="utf-8"))
        bumpers = clean_bumpers(
            [path for path in approved if os.path.exists(path)],
            min_height=args.min_bumper_height,
        )
    else:
        bumpers = clean_bumpers(
            collect(args.bumpers, {".mp4", ".mkv", ".webm"}),
            min_height=args.min_bumper_height,
        )
    videos = [
        path for path in collect(args.music, {".mp4", ".mkv", ".webm"})
        if (probe(path) or {}).get("duration", 0) >= 150
        and (probe(path) or {}).get("height", 0) <= args.max_height
    ]
    if args.allow_file:
        approved = set(json.load(open(args.allow_file, encoding="utf-8")))
        videos = [path for path in videos if path in approved]
    if len(bumpers) < 1 or len(videos) < 1:
        print(f"need 1 clean bumper and 1 video, found {len(bumpers)} and {len(videos)}")
        return 2
    fillers = [args.filler]
    if args.filler_dir:
        fillers = sorted(glob.glob(os.path.join(args.filler_dir, "offair-music-*.mp4")))
    missing = [path for path in fillers if not os.path.exists(path)]
    if not fillers or missing:
        print(f"filler not found: {missing or args.filler_dir or args.filler}")
        return 2
    used_file = args.used_file or os.path.join(args.out, "used-tracks.json")
    used = set()
    if os.path.exists(used_file):
        try:
            used = set(json.load(open(used_file, encoding="utf-8")))
        except (OSError, ValueError):
            used = set()
    videos = [path for path in videos if path not in used]
    print(f"{len(bumpers)} clean bumpers, {len(videos)} unused videos", flush=True)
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
            filler = random.choice(fillers)
            build_reel(bumpers, chosen[0], filler, target, args.filler_seconds,
                       args.lufs, args.bed_lufs, args.tail_bumper)
        except RuntimeError as exc:
            print(f"  failed: {exc}")
            continue
        info = probe(target)
        print(f"  wrote {target} ({info['duration'] / 60:.1f} min)" if info else f"  wrote {target}")
        used.update(chosen)
        videos = [path for path in videos if path not in used]
        with open(used_file, "w", encoding="utf-8") as handle:
            json.dump(sorted(used), handle, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
