#!/usr/bin/env python3
"""Fetch the show-matched Adult Swim bumps from the archive.org collection.

The full item is 72 GiB including padding; the show bumps and generic cards
are a few GB. Bumps that reference a "new episode" or a timeslot are skipped:
our clock is not the 2004 clock, so those cards have no substance here.
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request

ARCHIVE = "AdultswimBumps"
ROOT = "/media/Videos/Other Videos/cartoon-channel/breaks/as-bumps"
SHOWS = {
    "bebop": ["bebop"], "trigun": ["trigun"], "champloo": ["champloo"],
    "outlaw": ["outlaw"], "bigo": ["big_o", "big-o", "the_big_o"],
    "rick": ["rick_and_morty", "rick_and", "rm_"],
    "southpark": ["south_park", "southpark"],
    "smiling": ["smiling_friends", "smiling"],
    "shinchan": ["shin_chan", "shinchan"],
    "aqua": ["aqua_teen", "athf", "aqua"],
    "futurama": ["futurama"],
    "koth": ["king_of_the_hill", "koth"],
    "sealab": ["sealab"],
    "spaceghost": ["space_ghost", "spaceghost"],
    "metal": ["metalocalypse"],
    "fma": ["fullmetal", "fma"],
    "inuyasha": ["inuyasha"],
    "gits": ["ghost_in_the_shell", "gits"],
}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
SKIP = re.compile(
    r"new[_ ]?episode|new[_ ]?ep|premiere|tonight|this[_ ]week|weeknight|"
    r"timeslot|_at_\d|\d{1,2}(am|pm)|schedule",
    re.I,
)

def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(request, timeout=120)

def main():
    metadata = json.load(get(f"https://archive.org/metadata/{ARCHIVE}"))
    files = [f for f in metadata.get("files", []) if f.get("name", "").endswith(".mp4")]
    def bucket(name):
        if SKIP.search(name):
            return None
        low = name.lower()
        for key, words in SHOWS.items():
            if any(word in low for word in words):
                return key
        if "next" in low or "right_back" in low or "adult_swim" in low or "bump" in low:
            return "generic"
        return None
    selected = [(f, bucket(f["name"])) for f in files]
    selected = [(f, b) for f, b in selected if b]
    print("selected", len(selected))
    total = 0
    for f, bucket_name in selected:
        target_dir = os.path.join(ROOT, bucket_name)
        os.makedirs(target_dir, exist_ok=True)
        out = os.path.join(target_dir, os.path.basename(f["name"]))
        if os.path.exists(out) and os.path.getsize(out) == int(f.get("size") or 0):
            continue
        url = f"https://archive.org/download/{ARCHIVE}/{urllib.parse.quote(f['name'])}"
        try:
            with get(url) as response, open(out + ".part", "wb") as handle:
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    handle.write(chunk)
            os.replace(out + ".part", out)
            total += 1
        except Exception as exc:
            print("failed", f["name"], exc, flush=True)
    print("downloaded", total)

if __name__ == "__main__":
    main()
