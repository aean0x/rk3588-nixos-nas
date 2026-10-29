#!/usr/bin/env python3
"""Index TorBox torrents as a read-only ErsatzTV library over WebDAV.

The mount is a per-torrent view of the account, so it has no show/season shape.
This script resolves a catalogue row to cached torrents, waits for them on the
mount, checks every file against the same codec gate the download path uses,
and writes a symlink tree that ErsatzTV can scan:

    <tree>/<Show (Year)>/Season NN/<Show (Year)> - SxxEyy.mkv
        -> /media/torbox/<torrent dir>/<file>

Work happens in two phases, because the WebDAV listing lags the API by up to
fifteen minutes:

    --phase submit   put every missing show's best cached torrent in the account
    --phase link     gate and symlink whatever the mount already shows
    --phase all      both, in that order (default)

Nothing is downloaded. Torrents whose files are linked are never deleted: the
mount is a view of the account, so deleting the item removes the file.

Run on the NAS:
    nix shell nixpkgs#python3 nixpkgs#ffmpeg-headless --command \
        python3 torbox_cloud_index.py --catalogue catalogue.csv --dry-run
"""
import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cartoon_fetch as cf  # noqa: E402

DEFAULT_STATE = "/var/lib/cartoon-channel/fetch-state.json"
DEFAULT_KEY = "/run/secrets/torbox_api_key"
DEFAULT_MOUNT = "/mnt/torbox"
DEFAULT_TREE = "/var/lib/cartoon-channel/cloud"
CONTAINER_MOUNT = "/media/torbox"
# Shows come from the mount only, so a locally downloaded show is still a
# cloud candidate: `done` must not block it.
SKIP_STATUSES = {"cloud"}
# A pack that mostly fails the gate is the wrong pack; try the next candidate.
MIN_PASS_RATIO = 0.8
# Consecutive per-show failures mean the provider is down, not the shows.
MAX_FAILURE_STREAK = 5
READY_TIMEOUT = 600
POLL_INTERVAL = 10


def torrent_ready(torrent):
    return bool(torrent.get("download_finished") and torrent.get("download_present"))


def wait_ready(ids):
    """Return {id: torrent} once every id is finished, or None on timeout."""
    deadline = time.monotonic() + READY_TIMEOUT
    wanted = set(ids)
    while time.monotonic() < deadline:
        by_id = {str(item.get("id")): item for item in cf.list_torrents()}
        found = {key: by_id[key] for key in wanted if key in by_id}
        if len(found) == len(wanted) and all(torrent_ready(t) for t in found.values()):
            return found
        missing = sorted(wanted - set(found))
        print(f"    waiting: {len(found)}/{len(wanted)} present, missing {missing}", flush=True)
        time.sleep(POLL_INTERVAL)
    return None


_ROOT_CACHE = {"entries": [], "at": 0.0}


def mount_entries(mount, ttl=60):
    """Root listing, cached: one PROPFIND costs ~6 s and every show needs it."""
    now = time.monotonic()
    if _ROOT_CACHE["entries"] and now - _ROOT_CACHE["at"] < ttl:
        return _ROOT_CACHE["entries"]
    try:
        entries = os.listdir(mount)
    except OSError:
        return []
    _ROOT_CACHE["entries"] = entries
    _ROOT_CACHE["at"] = now
    return entries


def name_similarity(wanted, entry):
    """How much of the shorter name is contained in the longer one.

    The provider shortens or extends release names freely: it drops
    ", Season 1,2,3,4 S01-S04" from some, truncates others. Dividing by the
    smaller token set keeps those matches at ~1.0 while a different show stays
    low.
    """
    first = set(cf.normalize(wanted).split())
    second = set(cf.normalize(entry).split())
    if not first or not second:
        return 0.0
    return len(first & second) / min(len(first), len(second))


def resolve_mount_dir(mount, torrent):
    """Map a torrent to its directory on the mount.

    Order: the folder the files themselves sit in, then the exact torrent name,
    then a tag-prefixed suffix, then token overlap. Anything unresolved is left
    to the per-file check, which never links a file it cannot see.
    """
    entries = mount_entries(mount)
    # The folder the pack itself uses is the best key: if every file sits under
    # one top-level folder, that folder is the mount directory.
    prefixes = {
        str(item.get("name") or "").replace("\\", "/").split("/")[0]
        for item in torrent.get("files") or []
        if item.get("name")
    }
    if len(prefixes) == 1:
        prefix = prefixes.pop()
        if prefix in entries:
            return prefix
    name = str(torrent.get("name") or "")
    if name and name in entries:
        return name
    if name:
        for entry in entries:
            if entry.endswith(name):
                return entry
        # The provider rewrites the directory name (dropped episode-range
        # words, truncated releases): take the entry that shares the most
        # tokens with the torrent name. A single shared token is not a match —
        # every pack has an `S03` folder and a junk `.txt` from its site.
        best = (0, 0.0, None)
        for entry in entries:
            shared = len(
                set(cf.normalize(name).split()) & set(cf.normalize(entry).split())
            )
            ratio = name_similarity(name, entry)
            if (shared, ratio) > best[:2]:
                best = (shared, ratio, entry)
        if best[0] >= 2 and best[1] >= 0.8:
            return best[2]
    return None


def mount_relpath(mount, dirname, name, listings=None):
    """Path of a torrent file relative to the mount root.

    The API reports the name inside the top folder; the mount shows that folder
    as the torrent directory, so strip leading components until one exists.
    When the provider renamed a file, fall back to a case-insensitive basename
    match against the directory listing.
    """
    parts = str(name).replace("\\", "/").split("/")
    for start in range(len(parts)):
        relative = os.path.join(dirname, *parts[start:])
        if os.path.exists(os.path.join(mount, relative)):
            return relative
    if listings is None:
        listings = {}
    if dirname not in listings:
        try:
            listings[dirname] = os.listdir(os.path.join(mount, dirname))
        except OSError:
            listings[dirname] = []
    wanted = parts[-1].casefold()
    for entry in listings[dirname]:
        if entry.casefold() == wanted:
            return os.path.join(dirname, entry)
    return None


def dir_path_index(mount, dirname, depth=2):
    """Casefolded basename -> mount-relative path inside one torrent directory.

    Packs put episodes under `Season 1 (1998)`-style folders and the provider
    sometimes rewrites the file name, so the flat listing is not enough. Two
    levels cover every layout seen; each level costs one PROPFIND, so callers
    build this only after a plain lookup failed.
    """
    index = {}
    base = os.path.join(mount, dirname)
    for root, dirs, files in os.walk(base):
        relative_root = os.path.relpath(root, mount)
        for entry in files + dirs:
            index.setdefault(entry.casefold(), os.path.join(relative_root, entry))
        if relative_root.count(os.sep) >= depth:
            dirs[:] = []
    return index


def planned_links(row, torrent):
    """(name, file_id, (season, episode), suffix, extension) per usable file."""
    files = cf.kept_files(torrent)
    mapped = []
    for item in files:
        name = str(item.get("name") or "")
        episode = cf.map_episode(name)
        if episode:
            mapped.append((item, episode))
    if not mapped:
        ordered = sorted(files, key=lambda item: cf.natural_key(str(item.get("name") or "")))
        mapped = [(item, (1, index)) for index, item in enumerate(ordered, 1)]
    allowed = cf.season_scope(row.get("scope") or "")
    if allowed:
        mapped = [
            (item, episode)
            for item, episode in mapped
            if allowed[0] <= episode[0] <= allowed[1]
        ]
    cap = cf.episode_cap(row.get("scope") or "")
    if cap:
        mapped.sort(key=lambda pair: (pair[1][0], pair[1][1]))
        mapped = mapped[:cap]
    planned = []
    for item, (season, episode) in mapped:
        name = str(item.get("name") or "")
        basename = os.path.basename(name.replace("\\", "/"))
        segment = cf.SEGMENT_RE.search(basename)
        suffix = segment.group(1) if segment else ""
        extension = Path(name).suffix.lower()
        planned.append((name, item.get("id"), (season, episode), suffix, extension))
    return planned


def link_path(tree, folder, season, episode, suffix, extension):
    season_dir = os.path.join(tree, folder, f"Season {season:02d}")
    filename = f"{folder} - S{season:02d}E{episode:02d}{suffix}{extension}"
    return season_dir, os.path.join(season_dir, filename)


def submit_candidate(args, row, candidate, entry):
    """Put one candidate into the account. Returns (torrent_id, error)."""
    folder = cf.folder_name(row["show"], int(row["year"]))
    hashes = {
        str(item.get("hash") or "").lower(): item for item in cf.list_torrents()
    }
    existing = hashes.get(str(candidate["hash"]).lower())
    if existing is not None:
        # A crashed or repeated run must not add a second copy to the account.
        torrent_id = str(existing["id"])
        print(f"    reuse {candidate['raw_title']} [{candidate['hash'][:12]}]", flush=True)
    else:
        print(f"    submit {candidate['raw_title']} [{candidate['hash'][:12]}]", flush=True)
        torrent_id, error = cf.submit_torrent(candidate, folder)
        if torrent_id is None:
            cf.log_line(entry, f"{row['show']}: createtorrent failed: {error}")
            return None, error
        torrent_id = str(torrent_id)
    if torrent_id not in entry["torrent_ids"]:
        entry["torrent_ids"].append(torrent_id)
    if candidate["hash"] and candidate["hash"] not in entry["tried_hashes"]:
        entry["tried_hashes"].append(candidate["hash"])
    entry["status"] = "submitted"
    entry["source"] = "torbox-webdav"
    return torrent_id, None


def gate_file(torrent_id, file_id, mount_path, anime):
    """Codec gate one file.

    Probe over the provider CDN link first: ffprobe reads HTTP ranges at full
    speed, where the 3 MB/s FUSE mount costs ~8 s per file and dominates a full
    indexing run. Fall back to the mounted path when the link cannot be made.
    """
    if file_id is not None:
        try:
            url = cf.request_link(torrent_id, file_id)
        except RuntimeError:
            url = None
        if url and cf.codec_gate(url, anime):
            return True
    # A failed probe over the link is not a codec verdict: the URL can expire
    # or 403. Confirm against the mounted file before rejecting anything.
    return cf.codec_gate(mount_path, anime)


def link_files(args, row, torrent, entry):
    """Gate and link one torrent that is visible on the mount."""
    folder = cf.folder_name(row["show"], int(row["year"]))
    anime = cf.is_anime(row)
    directory = resolve_mount_dir(args.mount, torrent)
    if directory is None:
        return False, "not visible on the mount yet"
    submitted = [str(torrent.get("id"))]
    created = []
    missing = 0
    attempted = 0
    passed = 0
    listings = {}
    index = None
    for name, file_id, (season, episode), suffix, extension in planned_links(row, torrent):
        season_dir, destination = link_path(
            args.tree, folder, season, episode, suffix, extension
        )
        attempted += 1
        if os.path.islink(destination) or os.path.exists(destination):
            passed += 1
            continue
        relative = mount_relpath(args.mount, directory, name, listings)
        if relative is None:
            if index is None:
                index = dir_path_index(args.mount, directory)
            relative = index.get(os.path.basename(str(name).replace("\\", "/")).casefold())
        if relative is None:
            missing += 1
            cf.log_line(
                entry,
                f"{row['show']}: not on mount: {os.path.basename(name)}",
            )
            continue
        if not gate_file(torrent.get("id"), file_id, os.path.join(args.mount, relative), anime):
            cf.log_line(
                entry,
                f"{row['show']}: codec gate rejected {os.path.basename(name)}",
            )
            continue
        os.makedirs(season_dir, exist_ok=True)
        os.symlink(f"{CONTAINER_MOUNT}/{relative}", destination)
        created.append(destination)
        passed += 1

    if attempted == 0:
        return False, "no usable files"
    if attempted < cf.MIN_TORRENT_FILES:
        # A movie, a specials reel or a two-file sampler, not a season. Same
        # rule the download path uses; without it a show ends up with one or
        # two episodes and blocks that starve.
        for torrent_id in submitted:
            cf.delete_torrent(torrent_id)
        entry["status"] = "pending"
        return False, f"only {attempted} files, not a season"
    if missing == attempted:
        # The provider has not published the files yet. Keep the torrent and
        # leave the show submitted; a later pass will link it.
        return False, "not on mount yet"
    rejected = attempted - passed - missing
    if rejected and passed / attempted < MIN_PASS_RATIO:
        for destination in created:
            try:
                os.unlink(destination)
            except OSError:
                pass
        for torrent_id in submitted:
            cf.delete_torrent(torrent_id)
        entry["status"] = "pending"
        return False, f"only {passed}/{attempted} files passed the gate"
    entry["files_ok"] = passed
    entry["files_failed"] = rejected
    entry["bytes"] = 0
    if missing:
        # Never mark a show cloud while part of its pack is still invisible:
        # cloud is terminal, so the gap would never be filled. Links already
        # made are kept and a later pass completes the set.
        return False, f"{passed}/{attempted} linked, {missing} still unpublished"
    return True, f"linked {passed}/{attempted}"


def resolve_id(row, entry):
    imdb_id = str(entry.get("imdb_id") or "").strip()
    if imdb_id:
        return imdb_id
    # The catalogue's `query` column exists for titles Cinemeta misses by name.
    query = (row.get("query") or "").strip() or row["show"]
    imdb_id = cf.pick_imdb(row, cf.cinemeta_search(query))
    if imdb_id:
        entry["imdb_id"] = imdb_id
    return imdb_id


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--catalogue", required=True, help="catalogue.csv path")
    parser.add_argument("--state", default=DEFAULT_STATE, help="fetch state JSON")
    parser.add_argument("--key-file", default=DEFAULT_KEY, help="TorBox API key file")
    parser.add_argument("--mount", default=DEFAULT_MOUNT, help="rclone WebDAV mount")
    parser.add_argument("--tree", default=DEFAULT_TREE, help="symlink tree root")
    parser.add_argument("--only", action="append", default=[], help="limit to this show")
    parser.add_argument("--dry-run", action="store_true", help="plan, submit nothing")
    parser.add_argument(
        "--recheck",
        action="store_true",
        help="also revisit shows already marked cloud and fill missing links",
    )
    parser.add_argument(
        "--phase",
        choices=("submit", "link", "all"),
        default="all",
        help="submit: put cached torrents in the account; "
        "link: gate and symlink torrents the mount already shows; all: both",
    )
    args = parser.parse_args(argv)

    if shutil.which(cf.FFPROBE) is None:
        print(f"ERROR: {cf.FFPROBE} is not on PATH; run under nixpkgs#ffmpeg-headless")
        return 1

    cf.API_KEY = cf.read_key(args.key_file)
    rows = cf.load_rows(args.catalogue)
    by_show = {row["show"]: row for row in rows}
    state = cf.load_state(args.state)
    if args.phase in ("link", "all") and not os.path.isdir(args.mount):
        print(f"ERROR: mount not found: {args.mount}")
        return 1
    if not args.dry_run:
        os.makedirs(args.tree, exist_ok=True)

    totals = {
        "submitted": 0,
        "cloud": 0,
        "skipped": 0,
        "failed": 0,
        "links": 0,
    }

    # Phase one: submit. The WebDAV listing only catches up every few minutes,
    # so submitting all shows first keeps that wait off the critical path.
    if args.phase in ("submit", "all"):
        streak = 0
        for row in rows:
            show = row["show"]
            if args.only and show not in args.only:
                continue
            entry = cf.entry_for(state, show)
            folder = cf.folder_name(show, int(row["year"]))
            if entry["status"] in SKIP_STATUSES or entry["status"] == "submitted":
                totals["skipped"] += 1
                continue
            try:
                imdb_id = resolve_id(row, entry)
                if not imdb_id:
                    print(f"{show}: no metadata match", flush=True)
                    totals["failed"] += 1
                    cf.save_state(args.state, state)
                    continue
                units = cf.build_units(
                    row, cf.order_candidates(cf.discover_candidates(row, imdb_id))
                )
            except Exception as exc:  # provider 5xx, DNS, timeout: keep going
                cf.log_line(entry, f"{show}: discovery failed: {exc}")
                print(f"{show}: discovery failed: {exc}", flush=True)
                totals["failed"] += 1
                cf.save_state(args.state, state)
                streak += 1
                if streak >= MAX_FAILURE_STREAK:
                    print(
                        f"ABORT: {streak} shows in a row failed; provider looks "
                        "unavailable, state is saved",
                        flush=True,
                    )
                    break
                continue
            streak = 0
            if not units:
                print(f"{show}: no cached candidates", flush=True)
                totals["failed"] += 1
                cf.save_state(args.state, state)
                continue
            if args.dry_run:
                best = units[0]
                print(
                    f"{show}: would submit {best['raw_title']} "
                    f"({best['size'] / cf.GIB:.1f} GiB, {len(units)} candidates)",
                    flush=True,
                )
                continue
            print(f"{show}: {len(units)} candidates, first {units[0]['raw_title']}", flush=True)
            for candidate in units:
                try:
                    torrent_id, error = submit_candidate(args, row, candidate, entry)
                except Exception as exc:  # provider 5xx, DNS, timeout
                    torrent_id, error = None, str(exc)
                if torrent_id:
                    totals["submitted"] += 1
                    print(f"{show}: submitted {torrent_id}", flush=True)
                    break
                cf.log_line(entry, f"{show}: candidate rejected: {error}")
            else:
                entry["status"] = "pending"
                totals["failed"] += 1
                print(f"{show}: no candidate accepted, left pending", flush=True)
            cf.save_state(args.state, state)

    # Phase two: link. Anything already visible is gated and linked now;
    # anything the listing has not picked up yet stays submitted for a rerun.
    if args.phase in ("link", "all"):
        streak = 0
        for show in sorted(state):
            entry = state[show]
            status = entry.get("status")
            if status != "submitted" and not (args.recheck and status == "cloud"):
                continue
            if args.only and show not in args.only:
                continue
            row = by_show.get(show)
            if row is None:
                continue
            try:
                torrents = {str(item.get("id")): item for item in cf.list_torrents()}
                ids = [key for key in entry.get("torrent_ids", []) if key in torrents]
                if not ids:
                    entry["status"] = "pending"
                    continue
                ready = wait_ready([ids[-1]])
                if ready is None:
                    cf.log_line(entry, f"{show}: torrent not finished yet")
                    continue
                ok, message = link_files(args, row, ready[ids[-1]], entry)
                cf.log_line(entry, f"{show}: {message}")
                if ok:
                    entry["status"] = "cloud"
                    totals["cloud"] += 1
                    totals["links"] += entry["files_ok"]
                    print(f"{show}: cloud, {entry['files_ok']} episodes", flush=True)
                else:
                    print(f"{show}: {message}", flush=True)
            except Exception as exc:  # provider 5xx, DNS, timeout
                cf.log_line(entry, f"{show}: link failed: {exc}")
                print(f"{show}: link failed: {exc}", flush=True)
                streak += 1
                if streak >= MAX_FAILURE_STREAK:
                    print(
                        f"ABORT: {streak} shows in a row failed; provider looks "
                        "unavailable, state is saved",
                        flush=True,
                    )
                    cf.save_state(args.state, state)
                    break
            else:
                streak = 0
            cf.save_state(args.state, state)

    print(json.dumps(totals), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
