#!/usr/bin/env python3
"""Download the CN City bumper collections from archive.org.

Each item is a set of short MP4 segments (the original City bumps). Seasonal
items go to a separate folder so they are not baked into year-round reels;
show-themed items are fine in the general pool because the reels randomise.

    nix shell nixpkgs#python3 --command python3 cn_city_fetch.py
"""
import json
import os
import sys
import urllib.parse
import urllib.request

ITEMS = [
    "cn-city-bumpers-miscellaneous-2004-07",
    "cn-city-bumpers-ben-10-2005-07",
    "cn-city-bumpers-easter-themed-2004-07",
    "cn-city-bumpers-halloween-themed-2004-07",
    "cn-city-bumpers-camp-lazlo-2004-07",
    "cn-city-bumpers-christmas-themed-2004-07",
    "cn-city-bumpers-summer-themed-2004-07",
    "cn-city-bumpers-scooby-doo-2004-07",
    "cn-city-bumpers-dexters-laboratory-2004-07",
    "cn-city-bumpers-teen-titans-2004-07",
    "cn-city-bumpers-justice-league-2004-07",
    "cn-city-bumpers-duck-dodgers-2004-07",
    "cn-city-bumpers-the-powerpuff-girls-2004-07",
    "cn-city-bumpers-tom-and-jerry-2004-07",
    "cn-city-bumpers-ed-edd-n-eddy-2004-07",
    "cn-city-bumpers-courage-the-cowardly-dog-2004-07",
    "cn-city-bumpers-codename-kids-next-door-2004-07",
    "cn-city-bumpers-hi-hi-puffy-amiyumi-2004-07",
    "cn-city-bumpers-fosters-home-for-imaginary-friends-2004-07",
    "cn-city-bumpers-my-gym-partners-a-monkey-2005-07",
    "cn-city-bumpers-the-grim-adventures-of-billy-mandy-2004-07",
    "cn-city-bumpers-the-life-and-times-of-juniper-lee-2004-07",
]

ROOT = "/media/Videos/Other Videos/cartoon-channel/breaks"
SEASONAL = ("easter", "halloween", "christmas", "summer")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(request, timeout=120)


def main(argv=None):
    total = 0
    for item in ITEMS:
        seasonal = any(word in item for word in SEASONAL)
        folder = "cn-city-seasonal" if seasonal else "cn-city"
        target = os.path.join(ROOT, folder, item.replace("cn-city-bumpers-", ""))
        os.makedirs(target, exist_ok=True)
        metadata = json.load(get(f"https://archive.org/metadata/{item}"))
        files = [f for f in metadata.get("files", []) if f.get("name", "").endswith(".mp4")]
        for entry in files:
            name = entry["name"]
            out = os.path.join(target, os.path.basename(name))
            if os.path.exists(out) and os.path.getsize(out) == int(entry.get("size") or 0):
                continue
            url = f"https://archive.org/download/{item}/{urllib.parse.quote(name)}"
            with get(url) as response, open(out + ".part", "wb") as handle:
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    handle.write(chunk)
            os.replace(out + ".part", out)
            total += 1
        print(f"{item}: {len(files)} files", flush=True)
    print(f"downloaded {total} new file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
