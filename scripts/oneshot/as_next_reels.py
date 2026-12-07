import json, os, subprocess, sys

ROOT = "/media/Videos/Other Videos/cartoon-channel/breaks"
BASE = "/media/.cartoon-src/as-bumps"
OUT = os.path.join(ROOT, "as-next-reels")
NEXT = os.path.join(ROOT, "as-next")
SKIP = ("new", "next_week", "sunday", "monday", "tuesday", "wednesday", "thursday",
        "friday", "saturday", "tonight", "premiere", "pm", "am")
SLUGS = {
    "shin": ["shin_chan"], "aqua": ["athf", "aqua_teen"], "rick": ["rick_and"],
    "sp": ["south_park"], "smile": ["smiling"], "bebop": ["bebop"],
    "futurama": ["futurama"], "koth": ["king_of_the_hill"],
    "sealab": ["sealab"], "spaceghost": ["space_ghost"],
    "fma": ["fullmetal"], "metal": ["metalocalypse"],
    "trigun": ["trigun"], "champloo": ["champloo"],
}
CARD = {
    "shin": "shin-chan.mp4", "aqua": "aqua-teen-hunger-force.mp4",
    "rick": "rick-and-morty.mp4", "sp": "south-park.mp4",
    "smile": "smiling-friends.mp4", "bebop": "cowboy-bebop.mp4",
    "futurama": "futurama.mp4", "koth": "king-of-the-hill.mp4",
    "sealab": "sealab-2021.mp4", "spaceghost": "space-ghost-coast-to-coast.mp4",
    "fma": "fullmetal-alchemist.mp4", "metal": "metalocalypse.mp4",
    "trigun": "trigun.mp4", "champloo": "samurai-champloo.mp4",
}

def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration", "-of", "json", path], capture_output=True, text=True)
    try:
        payload = json.loads(out.stdout)
    except ValueError:
        return None
    video = next((s for s in payload.get("streams") or [] if s.get("codec_type") == "video"), {})
    try:
        dur = float((payload.get("format") or {}).get("duration") or 0)
    except ValueError:
        dur = 0
    return {"h": int(video.get("height") or 0), "dur": dur}

def usable(path):
    info = probe(path)
    return info and info["h"] >= 360 and 4 <= info["dur"] <= 20

heads = []
for folder in ("generic",):
    base = os.path.join(BASE, folder)
    if not os.path.isdir(base):
        continue
    for name in os.listdir(base):
        path = os.path.join(base, name)
        if usable(path) and not any(word in name.lower() for word in SKIP):
            heads.append(path)

os.makedirs(OUT, exist_ok=True)
json.dump(heads, open("/var/lib/cartoon-channel/as-heads.json", "w"), indent=1)
print("heads", len(heads), flush=True)
os.makedirs("/tmp/asr", exist_ok=True)
for slug, keys in SLUGS.items():
    tails = []
    for folder in os.listdir(BASE) if os.path.isdir(BASE) else []:
        if not folder.startswith("next-"):
            continue
        key = folder[5:]
        if key not in keys:
            continue
        for name in os.listdir(os.path.join(BASE, folder)):
            path = os.path.join(BASE, folder, name)
            if usable(path) and not any(word in name.lower() for word in SKIP):
                tails.append(path)
    # Head placement: the deco trims the reel's tail to fit the gap, so a card
    # at the end can be cut. The "Next" card opens the gap instead, which is
    # how the break announced the coming show.
    card = sorted(tails)[0] if tails else os.path.join(NEXT, CARD[slug])
    card_list = f"/tmp/asr/cards-{slug}.json"
    json.dump([card], open(card_list, "w"))
    command = [
        "nice", "-n", "19", "/run/current-system/sw/bin/python3",
        "/var/lib/cartoon-channel/cn_breakreels.py",
        "--count", "2", "--prefix", f"asn-{slug}",
        "--bumper-list", card_list,
        "--min-bumper-height", "360",
        "--out", OUT,
        "--used-file", f"/tmp/asr/used-{slug}.json",
        "--filler-dir", "/media/Videos/Other Videos/cartoon-channel/offair",
        "--allow-file", "/var/lib/cartoon-channel/mv-allowlist.json",
    ]
    print(slug, "card", os.path.basename(card), flush=True)
    subprocess.run(command, check=False)
