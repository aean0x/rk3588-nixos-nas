#!/usr/bin/env python3
"""Verify the cartoon channel end to end against the catalogue and the schedule.

Four questions, all answered from the live database and the mounted library:

1. Media: does every catalogue row resolve to an indexed show with episodes,
   and does each episode file exist on the mount?
2. Schedule: does every scheduled show come from the catalogue, and does every
   catalogue show that has media appear in the playout window?
3. Air time: is every half-hour slot filled with real content, and what share
   of the window is filler?
4. Playback: do the episode files the playout will read pass a quick probe
   (container, codec)? Probing every file is optional; the default samples.

Run on the NAS:
    nix shell nixpkgs#python3 nixpkgs#ffmpeg-headless --command \
        python3 verify-cartoon-channel.py --catalogue catalogue.csv

Exit status is non-zero when a check fails, so it can guard a deploy.
"""
import argparse
import collections
import importlib.util
import json
import os
import random
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_DB = "/var/lib/ersatztv/ersatztv.sqlite3"
DEFAULT_TREE = "/var/lib/cartoon-channel/cloud"
DEFAULT_MOUNT = "/mnt/torbox"
CONTAINER_MOUNT = "/media/torbox"
DEFAULT_ETV = "http://127.0.0.1:8409"
CHANNEL_NUMBER = 2
SLOT = timedelta(minutes=30)


def load_seeder(path):
    spec = importlib.util.spec_from_file_location("seed", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["seed"] = module
    spec.loader.exec_module(module)
    module.SYSTEMCTL = None
    return module


def host_path(db_path, tree, mount):
    """Resolve a container-visible library path to a host path.

    Episode paths use the symlink tree; read the link and map its target into
    the host mount, because the target only exists inside the container.
    """
    cloud = "/media/cloud/"
    if db_path.startswith(cloud):
        link = os.path.join(tree, db_path[len(cloud):])
        if os.path.islink(link):
            return os.readlink(link).replace(CONTAINER_MOUNT, mount, 1)
        return link
    return db_path.replace(CONTAINER_MOUNT, mount, 1)


def parse_db_time(text):
    if not text:
        return None
    return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--catalogue", required=True)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--tree", default=DEFAULT_TREE)
    parser.add_argument("--mount", default=DEFAULT_MOUNT)
    parser.add_argument("--seeder", default="/var/lib/cartoon-channel/ersatztv-seed-cartoons.py")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--probe", type=int, default=12, help="files to ffprobe (0 disables)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    seed = load_seeder(args.seeder)
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    catalogue = seed.resolve_catalogue(
        seed.load_catalogue(args.catalogue), seed.ShowIndex(conn)
    )
    available = [row for row in catalogue if row["available"]]
    missing = [row for row in catalogue if not row["available"]]

    playout = conn.execute(
        'SELECT "Id" FROM "Playout" WHERE "ChannelId" = '
        '(SELECT "Id" FROM "Channel" WHERE "Number" = ?)', (CHANNEL_NUMBER,)
    ).fetchone()
    if playout is None:
        print("ERROR: no playout for channel", CHANNEL_NUMBER)
        return 2
    playout_id = playout["Id"]

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    # Count whole slots that have not started yet: a slot in progress may have
    # begun before the playout build did.
    boundary = now.replace(second=0, microsecond=0)
    if boundary.minute % 30:
        boundary += timedelta(minutes=30 - boundary.minute % 30)
    start = boundary.replace(minute=boundary.minute - boundary.minute % 30)
    horizon_row = conn.execute(
        'SELECT MAX("Finish") AS finish FROM "PlayoutItem" WHERE "PlayoutId" = ?',
        (playout_id,),
    ).fetchone()
    horizon = parse_db_time(horizon_row["finish"]) if horizon_row else None
    requested_end = start + timedelta(days=args.days)
    # The playout builder only fills a couple of days ahead; a longer window
    # would count unbuilt time as empty slots.
    end = min(requested_end, horizon) if horizon else requested_end

    items = conn.execute(
        '''SELECT "Id", "Start", "Finish", "FillerKind", "MediaItemId"
             FROM "PlayoutItem"
            WHERE "PlayoutId" = ? AND "Start" >= ? AND "Start" < ?
            ORDER BY "Start"''',
        (playout_id, start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")),
    ).fetchall()

    # Episode -> show, and file paths, for everything real in the window.
    aired = collections.Counter()
    episode_ids = sorted({item["MediaItemId"] for item in items if not item["FillerKind"]})
    episodes = {}
    if episode_ids:
        placeholders = ",".join("?" for _ in episode_ids)
        for row in conn.execute(
            f'''SELECT e."Id" AS episode_id, sm."Title", sm."Year", sm."ShowId",
                       (SELECT mf."Path" FROM "MediaFile" mf
                          JOIN "MediaVersion" v ON v."Id" = mf."MediaVersionId"
                         WHERE v."EpisodeId" = e."Id" LIMIT 1) AS path
                  FROM "Episode" e
                  JOIN "Season" s ON s."Id" = e."SeasonId"
                  JOIN "ShowMetadata" sm ON sm."ShowId" = s."ShowId"
                 WHERE e."Id" IN ({placeholders})''',
            episode_ids,
        ):
            episodes[row["episode_id"]] = dict(row)

    files_checked = 0
    files_missing = []
    for item in items:
        info = episodes.get(item["MediaItemId"])
        if info is None:
            continue
        path = info["path"] or ""
        files_checked += 1
        host = host_path(path, args.tree, args.mount)
        if not os.path.exists(host):
            files_missing.append(path)

    # Slot coverage: a slot counts as filled when a real item starts in it.
    slots = int((end - start) / SLOT)
    empty_slots = [i for i in range(slots) if slot_has_no_real_item(items, start, i)]

    # Which catalogue shows air in the window.
    airing = collections.Counter()
    for item in items:
        info = episodes.get(item["MediaItemId"])
        if info is not None:
            airing[info["Title"]] += 1
    catalogue_titles = {row["title"] for row in available}
    RESERVE_ROLES = ("BENCH", "FAV-TRIAL-", "FAMILY-QUEUE-")
    benched = {
        row["title"]
        for row in available
        if row["role"].startswith(RESERVE_ROLES)
    }
    not_aired = sorted(
        title for title in catalogue_titles - benched if title not in airing
    )
    unknown = sorted(title for title in airing if title not in catalogue_titles)

    # Static coverage: every available show must be referenced by a block the
    # templates use, which is what keeps it in rotation after this window.
    scheduled_ids = set()
    for item in conn.execute('SELECT "CollectionType", "MediaItemId", "CollectionId" FROM "BlockItem"'):
        if item["CollectionType"] == 1 and item["MediaItemId"]:
            scheduled_ids.add(item["MediaItemId"])
        elif item["CollectionId"]:
            for member in conn.execute(
                'SELECT "MediaItemId" FROM "CollectionItem" WHERE "CollectionId" = ?',
                (item["CollectionId"],),
            ):
                scheduled_ids.add(member["MediaItemId"])
    scheduled_titles = {
        row["Title"]
        for row in conn.execute('SELECT "ShowId", "Title" FROM "ShowMetadata"')
        if row["ShowId"] in scheduled_ids
    }
    not_scheduled = sorted(
        title for title in catalogue_titles - benched if title not in scheduled_titles
    )

    # Optional probe of a random sample of airing episodes.
    probe_failures = []
    if args.probe:
        sample = random.sample(sorted(episodes.items()), min(args.probe, len(episodes)))
        for episode_id, info in sample:
            host = host_path(info["path"] or "", args.tree, args.mount)
            if not os.path.exists(host):
                continue
            command = [
                "ffprobe", "-v", "error", "-show_entries",
                "stream=codec_type,codec_name", "-of", "json", host,
            ]
            result = subprocess.run(command, capture_output=True, text=True)
            if result.returncode != 0:
                probe_failures.append(
                    {"episode": episode_id, "path": info["path"], "error": result.stderr.strip()[:200]}
                )

    real = sum(1 for item in items if not item["FillerKind"])
    filler = len(items) - real
    report = {
        "window": {"start": start.isoformat(), "end": end.isoformat(), "days": args.days},
        "catalogue": {
            "rows": len(catalogue),
            "with_media": len(available),
            "without_media": [
                f'{row["show"]} ({row["year"]}) {row["role"]}' for row in missing
            ],
        },
        "playout": {
            "items": len(items),
            "real": real,
            "filler": filler,
            "real_share": round(real / len(items), 3) if items else 0,
            "slots": slots,
            "empty_slots": len(empty_slots),
            "first_empty": empty_slots[:8],
        },
        "airing": {
            "shows": len(airing),
            "benched": sorted(benched),
            "catalogue_shows_not_aired": not_aired,
            "catalogue_shows_not_scheduled": not_scheduled,
            "aired_but_not_catalogue": unknown,
        },
        "files": {
            "episodes_checked": files_checked,
            "missing": files_missing[:20],
            "missing_count": len(files_missing),
        },
        "probe": {"checked": args.probe, "failures": probe_failures},
    }

    ok = (
        not empty_slots
        and not files_missing
        and not not_scheduled
        and not probe_failures
    )
    report["ok"] = ok

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"window {start} .. {end} ({args.days} days)")
        print(
            f"catalogue {len(catalogue)} rows, {len(available)} with media, "
            f"{len(missing)} without"
        )
        print(
            f"playout {len(items)} items: {real} real ({report['playout']['real_share']:.1%}) "
            f"+ {filler} filler, {len(empty_slots)}/{slots} empty slots"
        )
        print(f"airing shows {len(airing)}; not aired in window: {len(not_aired)}")
        for title in not_aired[:10]:
            print(f"    not aired yet: {title}")
        print(f"scheduled shows missing from blocks: {len(not_scheduled)}")
        for title in not_scheduled[:20]:
            print(f"    not scheduled: {title}")
        for title in unknown[:10]:
            print(f"    not in catalogue: {title}")
        print(f"files missing: {len(files_missing)} of {files_checked}")
        for path in files_missing[:5]:
            print(f"    missing: {path}")
        print(f"probe failures: {len(probe_failures)}")
        for failure in probe_failures[:5]:
            print(f"    {failure['path']}: {failure['error']}")
        print(f"RESULT: {'OK' if ok else 'FAIL'}")
    conn.close()
    return 0 if ok else 1


def slot_has_no_real_item(items, start, index):
    """True when no real item overlaps the slot.

    An episode that starts in the previous slot and runs into this one still
    fills it; only filler means the slot is empty.
    """
    window_start = start + index * SLOT
    window_end = window_start + SLOT
    for item in items:
        if item["FillerKind"]:
            continue
        when = parse_db_time(item["Start"])
        finish = parse_db_time(item["Finish"]) or when
        if when < window_end and finish > window_start:
            return False
    return True


if __name__ == "__main__":
    sys.exit(main())
