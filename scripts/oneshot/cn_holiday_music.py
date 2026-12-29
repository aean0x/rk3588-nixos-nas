#!/usr/bin/env python3
"""Build seasonal music-video breaks from CC0 Loyalty Freak Music albums.

The scheduler recognizes the output folder layout:

    <out-dir>/Christmas/<NN - Title>.mp4
    <out-dir>/Halloween/<NN - Title>.mp4

It plays the matching holiday pool only on the matching holiday date and keeps
it out of the normal music rotation.

    nix shell nixpkgs#ffmpeg-headless --command python3 cn_holiday_music.py
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
ALBUMS = {
    "christmas": {
        "folder": "Christmas",
        "identifier": "loyalty-freak-music-holiday-season-songs",
        "skip": (),
    },
    "halloween": {
        "folder": "Halloween",
        "identifier": "LoyaltyFreakMusic-WitchyBattySpookyHalloweenInSeptember",
        "skip": ("We all gonna die",),
    },
}


def fetch(url: str, path: str) -> None:
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as response:
        data = response.read()
    tmp = path + ".part"
    with open(tmp, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)


def download_name(identifier: str, name: str) -> str:
    return f"https://archive.org/download/{identifier}/{urllib.parse.quote(name)}"


def output_name(mp3_name: str) -> str:
    base = os.path.basename(mp3_name)
    match = re.search(r" - (\d{2}) (.+)\.mp3$", base, re.IGNORECASE)
    if match:
        return f"{match.group(1)} - {match.group(2)}.mp4"
    return os.path.splitext(base)[0] + ".mp4"


def build_video(cover: str, audio: str, out: str) -> None:
    os.makedirs(os.path.dirname(out), exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-loop", "1", "-framerate", "1", "-i", cover,
            "-i", audio,
            "-filter_complex",
            "[0:v]scale=1280:720:force_original_aspect_ratio=decrease,"
            "pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=0x0b1020,"
            "format=yuv420p[v]",
            "-map", "[v]", "-map", "1:a:0",
            "-shortest",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
            "-crf", "26", "-pix_fmt", "yuv420p", "-r", "1", "-g", "1",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart",
            out,
        ],
        check=True,
    )
    print(out, flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--out-dir",
        default="/media/Videos/Music Videos/Cartoon Channel Holiday Lofi",
    )
    parser.add_argument("--work-dir", default="/var/lib/cartoon-channel/music-holiday")
    parser.add_argument("--owner", default="nobody:media")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    os.makedirs(args.work_dir, exist_ok=True)
    built = []
    for holiday, album in ALBUMS.items():
        identifier = album["identifier"]
        album_dir = os.path.join(args.work_dir, holiday)
        metadata_path = os.path.join(album_dir, "metadata.json")
        fetch(
            f"https://archive.org/metadata/{identifier}",
            metadata_path,
        )
        with open(metadata_path, encoding="utf-8") as handle:
            metadata = json.load(handle)
        license_url = str((metadata.get("metadata") or {}).get("licenseurl") or "")
        if "publicdomain/zero" not in license_url.lower():
            raise SystemExit(f"{identifier}: expected CC0 license, got {license_url!r}")
        files = metadata.get("files") or []
        cover_name = next(
            (
                f["name"] for f in files
                if str(f.get("name", "")).lower() == "cover.jpg"
            ),
            None,
        )
        if cover_name is None:
            raise SystemExit(f"{identifier}: no cover.jpg")
        cover = os.path.join(album_dir, "cover.jpg")
        fetch(download_name(identifier, cover_name), cover)
        tracks = [
            f for f in files
            if str(f.get("name", "")).lower().endswith(".mp3")
            and not any(token.casefold() in str(f.get("name", "")).casefold() for token in album["skip"])
        ]
        tracks.sort(key=lambda f: f["name"])
        if not tracks:
            raise SystemExit(f"{identifier}: no mp3 tracks")
        for track in tracks:
            name = track["name"]
            audio = os.path.join(album_dir, os.path.basename(name))
            fetch(download_name(identifier, name), audio)
            out = os.path.join(args.out_dir, album["folder"], output_name(name))
            if os.path.exists(out) and not args.force:
                built.append(out)
                continue
            build_video(cover, audio, out)
            built.append(out)
    if os.geteuid() == 0 and args.owner:
        user, _, group = args.owner.partition(":")
        for root, dirs, files in os.walk(args.out_dir):
            shutil.chown(root, user, group or None)
            for item in dirs + files:
                shutil.chown(os.path.join(root, item), user, group or None)
    print(json.dumps({"videos": len(built), "out_dir": args.out_dir}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
