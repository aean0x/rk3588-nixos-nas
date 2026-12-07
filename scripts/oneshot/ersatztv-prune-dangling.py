#!/usr/bin/env python3
"""Delete library rows whose file no longer resolves.

When a pack is removed from the account, or a show's symlink tree is rebuilt,
ErsatzTV keeps the MediaFile row. The scanner only *flags* a missing episode;
it does not delete it, so the playout keeps scheduling it and the stream dies
with `Input/output error` when it comes up.

This walks every MediaFile under a library root, resolves the tree symlink to
the mount, and removes the rows for the ones that are gone:

    MediaFile -> MediaVersion -> Episode (and the Season/Show when emptied)

The files themselves are never touched.

    nix shell nixpkgs#python3 --command \
        python3 ersatztv-prune-dangling.py --dry-run
"""
import argparse
import os
import sqlite3
import sys

DEFAULT_DB = "/var/lib/ersatztv/ersatztv.sqlite3"
DEFAULT_ROOT = "/media/cloud"
DEFAULT_TREE = "/var/lib/cartoon-channel/cloud"
DEFAULT_MOUNT = "/mnt/torbox"
CONTAINER_MOUNT = "/media/torbox"
LIBRARY_MOUNT = "/media/library"
LIBRARY_HOST = "/media/Videos"


def host_target(path, tree, mount):
    """Where the row actually points on this host, or None when unresolvable."""
    if path.startswith(DEFAULT_ROOT + "/"):
        link = os.path.join(tree, path[len(DEFAULT_ROOT) + 1:])
        if not os.path.islink(link):
            return None
        return os.readlink(link).replace(CONTAINER_MOUNT, mount, 1)
    # Local libraries are bind-mounted: /media/library in the container is
    # /media/Videos on the host. Without this a routine prune would treat every
    # bumper and reel as missing and delete the whole local library from the DB.
    if path.startswith(LIBRARY_MOUNT + "/"):
        return path.replace(LIBRARY_MOUNT, LIBRARY_HOST, 1)
    return path.replace(CONTAINER_MOUNT, mount, 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--root", default=DEFAULT_ROOT)
    parser.add_argument("--tree", default=DEFAULT_TREE)
    parser.add_argument("--mount", default=DEFAULT_MOUNT)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="stop after N deletions")
    args = parser.parse_args(argv)

    conn = sqlite3.connect(args.db)
    conn.execute("PRAGMA foreign_keys = ON")
    rows = conn.execute(
        'SELECT "Id", "Path" FROM "MediaFile" WHERE "Path" LIKE ?',
        (args.root.rstrip("/") + "/%",),
    ).fetchall()
    print(f"{len(rows)} row(s) under {args.root}", flush=True)

    dead = []
    for index, (file_id, path) in enumerate(rows, 1):
        target = host_target(path, args.tree, args.mount)
        if target is None or not os.path.exists(target):
            dead.append((file_id, path))
        if index % 500 == 0:
            print(f"  checked {index}", flush=True)

    print(f"dangling: {len(dead)}", flush=True)
    for _file_id, path in dead[:10]:
        print(f"  {path}", flush=True)
    if args.dry_run or not dead:
        return 0
    if args.limit:
        dead = dead[: args.limit]

    removed_files = 0
    removed_versions = 0
    removed_episodes = 0
    for file_id, _path in dead:
        versions = [
            row[0]
            for row in conn.execute(
                'SELECT "MediaVersionId" FROM "MediaFile" WHERE "Id" = ?', (file_id,)
            )
        ]
        episodes = [
            row[0]
            for version in versions
            for row in conn.execute(
                'SELECT "EpisodeId" FROM "MediaVersion" WHERE "Id" = ?', (version,)
            )
            if row[0] is not None
        ]
        with conn:
            removed_files += conn.execute(
                'DELETE FROM "MediaFile" WHERE "Id" = ?', (file_id,)
            ).rowcount
        for version in versions:
            with conn:
                removed_versions += conn.execute(
                    'DELETE FROM "MediaVersion" WHERE "Id" = ?', (version,)
                ).rowcount
        for episode in episodes:
            with conn:
                removed_episodes += conn.execute(
                    'DELETE FROM "Episode" WHERE "Id" = ?', (episode,)
                ).rowcount

    # Removing the versions is not enough for a leaf library item: the filler
    # collection still enumerates the OtherVideo/Movie/MusicVideo row, and the
    # scheduler crashes with "Sequence contains no elements" when it asks a
    # version-less item for its duration. Delete the leaf row, its metadata,
    # its tag rows, and the MediaItem itself.
    for table, column, meta_table, meta_fk, tag_column in (
        ("OtherVideo", "OtherVideoId", "OtherVideoMetadata", "OtherVideoId",
         "OtherVideoMetadataId"),
        ("Movie", "MovieId", "MovieMetadata", "MovieId", "MovieMetadataId"),
        ("MusicVideo", "MusicVideoId", "MusicVideoMetadata", "MusicVideoId",
         "MusicVideoMetadataId"),
    ):
        orphans = [
            row[0]
            for row in conn.execute(
                f'SELECT "Id" FROM "{table}" WHERE "Id" NOT IN ('
                f'SELECT "{column}" FROM "MediaVersion" WHERE "{column}" IS NOT NULL)'
            )
        ]
        if not orphans:
            continue
        marked = ",".join("?" for _ in orphans)
        meta_ids = [
            row[0]
            for row in conn.execute(
                f'SELECT "Id" FROM "{meta_table}" WHERE "{meta_fk}" IN ({marked})',
                orphans,
            )
        ]
        with conn:
            if meta_ids:
                tags = ",".join("?" for _ in meta_ids)
                conn.execute(
                    f'DELETE FROM "Tag" WHERE "{tag_column}" IN ({tags})', meta_ids
                )
                conn.execute(
                    f'DELETE FROM "{meta_table}" WHERE "Id" IN ({tags})', meta_ids
                )
            conn.execute(f'DELETE FROM "{table}" WHERE "Id" IN ({marked})', orphans)
            conn.execute(f'DELETE FROM "MediaItem" WHERE "Id" IN ({marked})', orphans)

    problems = conn.execute("PRAGMA foreign_key_check").fetchall()
    print(
        f"deleted: {removed_files} file(s), {removed_versions} version(s), "
        f"{removed_episodes} episode(s); fk violations: {len(problems)}",
        flush=True,
    )
    conn.close()
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
