#!/usr/bin/env python3
"""Build the bumper allowlists: rendered cards plus rips above a quality floor.

The downloaded pools are dominated by 720p upscales of 360p clips. Cards are
always kept; rips need 720p, 4-20 seconds and 2 Mbps. Output is JSON per group
so cn_breakreels can use --bumper-list.
"""
import json
import os
import subprocess

ROOT = "/media/Videos/Other Videos/cartoon-channel/breaks"
def info(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,width,height:format=duration,size", "-of", "json", path],
        capture_output=True, text=True)
    try:
        payload = json.loads(out.stdout)
    except ValueError:
        return None
    video = next((s for s in payload.get("streams") or [] if s.get("codec_type") == "video"), {})
    fmt = payload.get("format") or {}
    try:
        duration = float(fmt.get("duration") or 0)
    except ValueError:
        duration = 0
    try:
        size = int(fmt.get("size") or 0)
    except ValueError:
        size = 0
    return {"h": int(video.get("height") or 0), "dur": duration,
            "mbps": (size * 8 / duration / 1e6) if duration else 0}

GROUPS = {
    "cn": 720,
    "toonami": 720,
    "adultswim": 360,
    "cn-city": 360,
    "cn-city-seasonal": 360,
}

for group in GROUPS:
    base = os.path.join(ROOT, group)
    kept = []
    cards = []
    for root, _dirs, names in os.walk(base):
        for name in names:
            path = os.path.join(root, name)
            if os.path.splitext(name)[1].lower() not in (".mp4", ".mkv", ".webm"):
                continue
            meta = info(path)
            if not meta or meta["h"] < GROUPS[group] or not 4 <= meta["dur"] <= 20:
                continue
            if "-card-" in name or name.startswith("adultswim-"):
                cards.append(path)
            elif group.startswith("cn-city") or meta["mbps"] >= 2.0:
                kept.append(path)
    approved = sorted(cards) + sorted(kept)
    out = f"/var/lib/cartoon-channel/bumpers-{group}.json"
    json.dump(approved, open(out, "w"), indent=1)
    print(group, "cards", len(cards), "rips", len(kept), "->", out)
