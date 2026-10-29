#!/usr/bin/env python3
# Build Cartoon Network style filler for ErsatzTV:
#   fetch-video  queue bumper compilations from YouTube (<= 1080p, one download)
#   fetch-audio  queue instrumental music for music breaks
#   split        cut a bumper compilation into single bumpers on black frames
#   musicbreaks  render Adult-Swim-style music breaks (black card, white text)
#   slate        render a silent off-air card
#
# Safe to re-run: existing outputs and already-downloaded URLs are skipped.
# The channel stream-copies H.264 and HEVC instead of transcoding, so
# resolution is not a target: bumpers keep their native quality up to 1080p
# and generated cards default to 1280x720.
#
# Run on the NAS as root:
#   nix shell nixpkgs#python3 nixpkgs#ffmpeg-headless nixpkgs#yt-dlp \
#     --command python3 scripts/oneshot/cn_breaks.py --help
#
# Examples:
#   python3 scripts/oneshot/cn_breaks.py fetch-video --out /srv/media/cn/raw \
#     'https://www.youtube.com/watch?v=VIDEO'
#   python3 scripts/oneshot/cn_breaks.py fetch-video --out /srv/media/cn/raw \
#     'ytsearch3:cartoon network bumper compilation'
#   python3 scripts/oneshot/cn_breaks.py split --out /srv/media/cn/bumpers comp.mp4
#   python3 scripts/oneshot/cn_breaks.py musicbreaks --audio /srv/media/cn/audio \
#     --out /srv/media/cn/musicbreak --font /srv/media/fonts/Inter.ttf \
#     --lines scripts/oneshot/cartoon-breaks-lines.txt --count 20 --seed 7
#   python3 scripts/oneshot/cn_breaks.py slate --out /srv/media/cn/slate/offair.mp4 \
#     --font /srv/media/fonts/Inter.ttf --text 'be right back.\ncartoons soon.'
#
# Archived under scripts/oneshot/ (not part of deploy).
import argparse
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AUDIO_SUFFIXES = {".m4a", ".mp3", ".opus", ".flac", ".wav", ".ogg"}
VIDEO_FORMAT = (
    "bv*[vcodec^=avc1][height<=1080]+ba[acodec^=mp4a]"
    "/b[vcodec^=avc1][height<=1080]/bv*[height<=1080]+ba/b[height<=1080]"
)
BLACK_RE = re.compile(r"black_start:([\d.]+) black_end:([\d.]+)")
SIZE_RE = re.compile(r"^\d+x\d+$")
MAX_LINE_CHARS = 48
MIN_TRACK_SECONDS = 30.0
LEAD_IN_SECONDS = 10.0
TAIL_SECONDS = 20.0
FADE_SECONDS = 0.6


def die(message, code=1):
    print(message, file=sys.stderr)
    raise SystemExit(code)


def run(argv, cwd=None):
    """Run argv (no shell) and return its exit code."""
    try:
        return subprocess.run(argv, cwd=cwd, check=False).returncode
    except FileNotFoundError:
        die(f"missing program: {argv[0]}")


def num(value):
    return f"{value:g}"


def check_exists(path, what):
    p = Path(path)
    if not p.is_file():
        die(f"no {what} at {p}")
    return p


def check_size(size):
    if not SIZE_RE.match(size):
        die(f"bad --size: {size} (want WxH, e.g. 1280x720)")
    return size


def probe_duration(ffprobe, path):
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        die(f"ffprobe failed: {path}")
    try:
        return float(json.loads(proc.stdout)["format"]["duration"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        die(f"no duration: {path}")


def ytdlp_download(args, out, fmt, match_filter, extra, urls):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    argv = [
        args.ytdlp,
        "-f",
        fmt,
        *extra,
        "--download-archive",
        str(out / ".archive.txt"),
        "--no-overwrites",
        "--match-filter",
        match_filter,
        "-o",
        str(out / "%(title).80B [%(id)s].%(ext)s"),
        *urls,
    ]
    return run(argv)


def cmd_fetch_video(args):
    return ytdlp_download(
        args,
        args.out,
        VIDEO_FORMAT,
        "duration < 14400",
        ["--merge-output-format", "mp4"],
        args.urls,
    )


def cmd_fetch_audio(args):
    return ytdlp_download(
        args,
        args.out,
        "ba",
        "duration < 900",
        ["-x", "--audio-format", "m4a"],
        args.urls,
    )


def black_cut_points(ffmpeg, path, black_min, pix_th):
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(path),
            "-vf",
            f"blackdetect=d={num(black_min)}:pix_th={num(pix_th)}",
            "-an",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        die(f"blackdetect failed: {path}")
    cuts = []
    for match in BLACK_RE.finditer(proc.stderr):
        start, end = float(match.group(1)), float(match.group(2))
        cuts.append((start + end) / 2.0)
    return sorted(cuts)


def cmd_split(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name in args.files:
        path = check_exists(name, "input file")
        duration = probe_duration(args.ffprobe, path)
        if duration < args.compilation_min:
            dest = out / path.name
            if not dest.exists():
                shutil.copy2(path, dest)
            print(f"{path}: single bumper")
            continue
        cuts = black_cut_points(args.ffmpeg, path, args.black_min, args.pix_th)
        if not cuts:
            print(f"no cut points: {path}")
            continue
        bounds = [0.0, *cuts, duration]
        segments = []
        for index in range(len(bounds) - 1):
            start, end = bounds[index], bounds[index + 1]
            if end - start >= args.min_len:
                segments.append((start, end - start))
        kept = 0
        for index, (start, length) in enumerate(segments, 1):
            dest = out / f"{path.stem}_{index:03d}.mp4"
            kept += 1
            if dest.exists():
                continue
            rc = run(
                [
                    args.ffmpeg,
                    "-hide_banner",
                    "-y",
                    "-ss",
                    f"{start:.3f}",
                    "-i",
                    str(path),
                    "-t",
                    f"{length:.3f}",
                    "-vf",
                    "scale=-2:min(720\\,ih)",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "20",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "160k",
                    "-ar",
                    "48000",
                    "-threads",
                    "2",
                    str(dest),
                ]
            )
            if rc != 0:
                die(f"ffmpeg failed: {dest}")
        print(f"{path}: {kept} clips")
    return 0


def load_lines(path):
    usable = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if len(line) > MAX_LINE_CHARS:
            print(f"warning: skipping long line in {path}: {line}", file=sys.stderr)
            continue
        usable.append(line)
    return usable


def alpha_expr(start, end):
    return (
        f"if(lt(t,{start:.3f}),0,"
        f"if(lt(t,{start + FADE_SECONDS:.3f}),(t-{start:.3f})/{FADE_SECONDS},"
        f"if(lt(t,{end - FADE_SECONDS:.3f}),1,"
        f"if(lt(t,{end:.3f}),({end:.3f}-t)/{FADE_SECONDS},0))))"
    )


def drawtext(textfile, start, end, fontsize):
    expr = alpha_expr(start, end)
    return (
        f"drawtext=fontfile=font.ttf:textfile={textfile}:fontcolor=white"
        f":fontsize={fontsize}:x=(w-text_w)/2:y=(h-text_h)/2:alpha='{expr}'"
    )


def render_musicbreak(args, track, length, start, line1, line2, dest):
    with tempfile.TemporaryDirectory() as workdir:
        tmp = Path(workdir)
        shutil.copyfile(check_exists(args.font, "font"), tmp / "font.ttf")
        cards = {
            "c1.txt": line1,
            "c2.txt": line2,
            "sign.txt": args.sign,
        }
        for name, text in cards.items():
            (tmp / name).write_text(text + "\n", encoding="utf-8")
        filters = (
            "[0:v]"
            + drawtext("c1.txt", 2.0, 10.0, 32)
            + ","
            + drawtext("c2.txt", 11.0, 19.0, 32)
            + ","
            + drawtext("sign.txt", length - 6.0, length - 1.0, 26)
            + "[v];[1:a]afade=t=in:st=0:d=2,"
            + f"afade=t=out:st={length - 3.0:.3f}:d=3,"
            + "loudnorm=I=-23:TP=-2:LRA=11,aresample=48000[a]"
        )
        argv = [
            args.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s={args.size}:r=30:d={length:.3f}",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{length:.3f}",
            "-i",
            str(track.resolve()),
            "-filter_complex",
            filters,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-t",
            f"{length:.3f}",
            "-threads",
            "2",
            "-movflags",
            "+faststart",
            str(dest),
        ]
        rc = run(argv, cwd=workdir)
    if rc != 0:
        die(f"ffmpeg failed: {dest}")


def cmd_musicbreaks(args):
    if args.count < 1:
        die("--count must be at least 1")
    check_size(args.size)
    if args.min_sec < 0 or args.max_sec < args.min_sec:
        die("bad --min/--max")
    audio = Path(args.audio)
    if not audio.is_dir():
        die(f"no audio files in {audio}", 2)
    tracks = sorted(
        p
        for p in audio.iterdir()
        if p.is_file() and p.suffix.lower() in AUDIO_SUFFIXES
    )
    if not tracks:
        die(f"no audio files in {audio}", 2)
    lines = load_lines(check_exists(args.lines, "lines file"))
    if len(lines) < 2:
        die(f"fewer than 2 usable lines in {args.lines}", 2)
    check_exists(args.font, "font")

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    pool = list(tracks)

    for index in range(1, args.count + 1):
        while True:
            track = rng.choice(pool)
            duration = probe_duration(args.ffprobe, track)
            if duration >= MIN_TRACK_SECONDS:
                break
            pool.remove(track)
            if not pool:
                die(f"no audio track at least 30 s long in {audio}", 2)
        usable = duration - TAIL_SECONDS
        if usable < args.min_sec:
            start = 0.0
            length = duration
        else:
            length = min(rng.uniform(args.min_sec, args.max_sec), usable)
            start = LEAD_IN_SECONDS + rng.uniform(0.0, usable - length)
        line1, line2 = rng.sample(lines, 2)
        dest = out / f"musicbreak_s{args.seed}_{index:03d}.mp4"
        if dest.exists():
            print(f"skip: {dest}")
            continue
        render_musicbreak(args, track, length, start, line1, line2, dest)
        print(f"{dest} <- {track.name} [{start:.1f}s +{length:.1f}s]")
    return 0


def cmd_slate(args):
    check_size(args.size)
    if args.seconds <= 0:
        die("--seconds must be positive")
    font = check_exists(args.font, "font")
    text = args.text.replace("\\n", "\n")
    if not text.strip():
        die("--text is empty")
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as workdir:
        tmp = Path(workdir)
        shutil.copyfile(font, tmp / "font.ttf")
        (tmp / "slate.txt").write_text(text.rstrip("\n") + "\n", encoding="utf-8")
        argv = [
            args.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s={args.size}:d={num(args.seconds)}",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-vf",
            (
                "drawtext=fontfile=font.ttf:textfile=slate.txt:fontcolor=white"
                ":fontsize=32:x=(w-text_w)/2:y=(h-text_h)/2"
            ),
            "-c:v",
            "libx264",
            "-tune",
            "stillimage",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-t",
            num(args.seconds),
            str(out),
        ]
        rc = run(argv, cwd=workdir)
    if rc != 0:
        die(f"ffmpeg failed: {out}")
    print(out)
    return 0


def add_tool_options(parser, suppress=False):
    tools = (("ffmpeg", "ffmpeg"), ("ffprobe", "ffprobe"), ("ytdlp", "yt-dlp"))
    for name, default in tools:
        opts = {"default": argparse.SUPPRESS} if suppress else {"default": default}
        parser.add_argument(
            f"--{name}",
            metavar="PATH",
            help=f"{default} binary (default: {default})",
            **opts,
        )


def build_parser():
    sub_tools = argparse.ArgumentParser(add_help=False)
    add_tool_options(sub_tools, suppress=True)

    parser = argparse.ArgumentParser(
        prog="cn_breaks.py",
        description="Fetch, cut and render Cartoon Network style filler.",
    )
    add_tool_options(parser)
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser(
        "fetch-video",
        parents=[sub_tools],
        help="download bumper compilations (<= 1080p mp4)",
        description="Download bumper compilations as mp4 up to 1080p via yt-dlp.",
    )
    p.add_argument("--out", required=True, metavar="DIR", help="download directory")
    p.add_argument("urls", nargs="+", metavar="URL", help="video URL or ytsearchN:query")
    p.set_defaults(func=cmd_fetch_video)

    p = sub.add_parser(
        "fetch-audio",
        parents=[sub_tools],
        help="download instrumental music as m4a",
        description="Download audio (<= 15 min) and extract it to m4a via yt-dlp.",
    )
    p.add_argument("--out", required=True, metavar="DIR", help="download directory")
    p.add_argument("urls", nargs="+", metavar="URL", help="video URL or ytsearchN:query")
    p.set_defaults(func=cmd_fetch_audio)

    p = sub.add_parser(
        "split",
        parents=[sub_tools],
        help="cut a bumper compilation into single bumpers",
        description="Cut a bumper compilation at black frames into single bumpers.",
    )
    p.add_argument("--out", required=True, metavar="DIR", help="output directory")
    p.add_argument("--min-len", type=float, default=3.0, metavar="SEC",
                   help="drop segments shorter than this (default: 3.0)")
    p.add_argument("--black-min", type=float, default=0.25, metavar="SEC",
                   help="blackdetect minimum black duration (default: 0.25)")
    p.add_argument("--pix-th", type=float, default=0.10, metavar="TH",
                   help="blackdetect pixel threshold 0..1 (default: 0.10)")
    p.add_argument("--compilation-min", type=float, default=120.0, metavar="SEC",
                   help="inputs shorter than this are single bumpers (default: 120)")
    p.add_argument("files", nargs="+", metavar="FILE", help="input video files")
    p.set_defaults(func=cmd_split)

    p = sub.add_parser(
        "musicbreaks",
        parents=[sub_tools],
        help="render music breaks from audio tracks",
        description="Render music breaks: black screen, white text cards, music.",
    )
    p.add_argument("--audio", required=True, metavar="DIR", help="directory of audio tracks")
    p.add_argument("--out", required=True, metavar="DIR", help="output directory")
    p.add_argument("--font", required=True, metavar="FILE", help="TTF font file")
    p.add_argument("--lines", required=True, metavar="FILE", help="text card lines file")
    p.add_argument("--count", required=True, type=int, metavar="N", help="how many breaks")
    p.add_argument("--min", dest="min_sec", type=float, default=90.0, metavar="SEC",
                   help="minimum break length (default: 90)")
    p.add_argument("--max", dest="max_sec", type=float, default=180.0, metavar="SEC",
                   help="maximum break length (default: 180)")
    p.add_argument("--seed", type=int, default=1, metavar="N",
                   help="random seed (default: 1)")
    p.add_argument("--sign", default="[cartoons]", metavar="TEXT",
                   help="closing card text (default: [cartoons])")
    p.add_argument("--size", default="1280x720", metavar="WxH",
                   help="output size (default: 1280x720)")
    p.set_defaults(func=cmd_musicbreaks)

    p = sub.add_parser(
        "slate",
        parents=[sub_tools],
        help="render a silent off-air card",
        description="Render a silent off-air card with centered white text.",
    )
    p.add_argument("--out", required=True, metavar="FILE", help="output mp4 file")
    p.add_argument("--font", required=True, metavar="FILE", help="TTF font file")
    p.add_argument("--text", required=True, metavar="TEXT",
                   help="card text; literal \\n becomes a newline")
    p.add_argument("--seconds", type=float, default=600.0, metavar="SEC",
                   help="card length (default: 600)")
    p.add_argument("--size", default="1280x720", metavar="WxH",
                   help="output size (default: 1280x720)")
    p.set_defaults(func=cmd_slate)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
