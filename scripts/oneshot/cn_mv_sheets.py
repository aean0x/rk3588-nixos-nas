#!/usr/bin/env python3
"""Build contact sheets of music videos for content review.

Each video gets eight frames spread across its runtime, laid out 4x2 with a
label. Four videos stack into one sheet, so one look covers four tracks.

    nix shell nixpkgs#ffmpeg-headless --command \
        python3 cn_mv_sheets.py --list /tmp/candidates.txt --out /tmp/review
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
WIDTH = 320
HEIGHT = 180
COLUMNS = 4
ROWS = 2
PER_SHEET = 4


def probe(path):
    result = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", path],
        capture_output=True,
        text=True,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        return None


def tile_one(path, out, font, label):
    duration = probe(path) or 240.0
    steps = COLUMNS * ROWS
    piece = duration / (steps + 1)
    with tempfile.TemporaryDirectory() as tmp:
        frames = []
        for index in range(1, steps + 1):
            target = os.path.join(tmp, f"f{index}.png")
            subprocess.run(
                [FFMPEG, "-v", "error", "-y", "-ss", f"{piece * index:.1f}",
                 "-i", path, "-frames:v", "1", "-vf",
                 f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
                 f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2",
                 target],
                capture_output=True,
            )
            if os.path.exists(target):
                frames.append(target)
        if not frames:
            return False
        while len(frames) < steps:
            frames.append(frames[-1])
        listing = os.path.join(tmp, "frames.txt")
        with open(listing, "w", encoding="utf-8") as handle:
            for frame in frames:
                handle.write(f"file '{frame}'\nduration 1\n")
            handle.write(f"file '{frames[-1]}'\n")
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0",
             "-i", listing, "-vf",
             f"tile={COLUMNS}x{ROWS}:padding=2:margin=2,"
             f"drawtext=fontfile={font}:text='{label}':fontcolor=white:"
             f"fontsize=18:box=1:boxcolor=black@0.6:x=6:y=6",
             "-frames:v", "1", out],
            check=False,
        )
        return os.path.exists(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--font", default="/var/lib/cartoon-channel/LiberationSans-Regular.ttf")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--count", type=int, default=36)
    args = parser.parse_args(argv)

    paths = [line.strip() for line in open(args.list, encoding="utf-8") if line.strip()]
    paths = paths[args.start:args.start + args.count]
    os.makedirs(args.out, exist_ok=True)
    sheets = []
    for index in range(0, len(paths), PER_SHEET):
        group = paths[index:index + PER_SHEET]
        with tempfile.TemporaryDirectory() as tmp:
            tiles = []
            for offset, path in enumerate(group):
                label = os.path.basename(path)[:48].replace("'", "")
                tile = os.path.join(tmp, f"t{offset}.png")
                if tile_one(path, tile, args.font, label):
                    tiles.append(tile)
            if not tiles:
                continue
            sheet = os.path.join(args.out, f"sheet-{args.start + index:03d}.png")
            inputs = []
            for tile in tiles:
                inputs += ["-i", tile]
            subprocess.run(
                [FFMPEG, "-v", "error", "-y", *inputs,
                 "-filter_complex", f"vstack=inputs={len(tiles)}",
                 "-frames:v", "1", sheet],
                check=False,
            )
            if os.path.exists(sheet):
                sheets.append(sheet)
                print(sheet, flush=True)
    print(json.dumps({"sheets": sheets}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
