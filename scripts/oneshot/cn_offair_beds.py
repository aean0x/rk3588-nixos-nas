#!/usr/bin/env python3
"""Build the off-air bed videos: card + slow crossfaded music.

Five beds are cut from the CC0 Loyalty Freak Music library so the break bed
does not repeat every ten minutes:

    offair-music-01  LOFI 01-04      (the original bed)
    offair-music-02  LOFI 05-08
    offair-music-03  CHILL 01-04
    offair-music-04  MINIMAL 01-04
    offair-music-05  one track from each album

Each bed is crossfaded, loudness-normalised to -32 LUFS, faded in and out,
then muxed under the silent card as a 600-second filler.

    nix shell nixpkgs#ffmpeg-headless --command python3 cn_offair_beds.py
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
LUFS = -32
CROSSFADE = 2
SECONDS = 600


def probe(path):
    result = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", path],
        capture_output=True, text=True,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        return None


def build(tracks, card, out, secs=SECONDS):
    with tempfile.TemporaryDirectory() as tmp:
        raw = os.path.join(tmp, "bed.m4a")
        inputs = []
        for track in tracks:
            inputs += ["-i", track]
        chain = []
        current = "[0]"
        for index in range(1, len(tracks)):
            label = f"[a{index}]"
            chain.append(f"{current}[{index}]acrossfade=d={CROSSFADE}:c1=tri:c2=tri{label}")
            current = label
        chain.append(f"{current}loudnorm=I={LUFS}:TP=-4:LRA=9[a]")
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", *inputs,
             "-filter_complex", ";".join(chain), "-map", "[a]",
             "-c:a", "aac", "-b:a", "128k", raw],
            check=True,
        )
        duration = probe(raw) or secs
        fade_out = max(1, duration - 5)
        bed = os.path.join(tmp, "faded.m4a")
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-i", raw,
             "-af", f"afade=t=in:st=0:d=3,afade=t=out:st={fade_out}:d=5",
             "-c:a", "aac", "-b:a", "128k", bed],
            check=True,
        )
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-i", card, "-i", bed,
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
             "-c:a", "aac", "-b:a", "128k", "-shortest", out],
            check=True,
        )
    print(out, flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--music", default="/var/lib/cartoon-channel/music")
    parser.add_argument("--card", default="/media/Videos/Other Videos/cartoon-channel/offair/offair.mp4")
    parser.add_argument("--out-dir", default="/media/Videos/Other Videos/cartoon-channel/offair")
    args = parser.parse_args(argv)

    names = sorted(os.listdir(args.music))
    def pick(prefix, index):
        hits = [n for n in names if n.startswith(prefix)]
        return os.path.join(args.music, hits[index])

    groups = {
        "offair-music-01.mp4": [pick("LOFI AMBIENT SONGS ! - ", i) for i in range(4)],
        "offair-music-02.mp4": [pick("LOFI AMBIENT SONGS ! - ", i) for i in range(4, 8)],
        "offair-music-03.mp4": [pick("Loyalty Freak Music - CHILL FOR REAL _ - ", i) for i in range(4)],
        "offair-music-04.mp4": [pick("Loyalty Freak Music - MINIMAL AMBIENT BOUNCE - ", i) for i in range(4)],
        "offair-music-05.mp4": [
            pick("LOFI AMBIENT SONGS ! - ", 0),
            pick("Loyalty Freak Music - CHILL FOR REAL _ - ", 1),
            pick("Loyalty Freak Music - MINIMAL AMBIENT BOUNCE - ", 2),
            pick("LOFI AMBIENT SONGS ! - ", 6),
        ],
    }
    os.makedirs(args.out_dir, exist_ok=True)
    built = []
    for name, tracks in groups.items():
        out = os.path.join(args.out_dir, name)
        build(tracks, args.card, out)
        built.append(out)
    print(json.dumps({"beds": built}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
