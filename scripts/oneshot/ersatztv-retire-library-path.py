#!/usr/bin/env python3
"""Retire a library path from the ErsatzTV database, keeping the files.

A path the scanner can no longer reach (an unmounted share, a replaced tree)
keeps its rows forever: the startup cleaner only walks mounted paths. Its
episodes then poison the playout, because the scheduler still picks them and
the player falls back to bumper after bumper.

Deletion order follows the foreign keys, and every step is idempotent:

1. MediaFile under the path (LibraryFolder holds them with ON DELETE RESTRICT)
2. MediaItem for the path (cascades to Show/Season/Episode, and through
   Episode to MediaVersion)
3. MediaVersion rows left without an episode
4. LibraryFolder rows, leaves first (the self-reference ParentId is RESTRICT)
5. the LibraryPath row itself

Stop the ErsatzTV container before a real run, and take a copy of the database.
The files on disk are never touched.

    nix shell nixpkgs#python3 --command \
        python3 ersatztv-retire-library-path.py --path /media/library/Shows
"""
import argparse
import os
import shutil
import sqlite3
import sys
from datetime import datetime

DEFAULT_DB = "/var/lib/ersatztv/ersatztv.sqlite3"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--path", required=True, help="LibraryPath.Path to retire")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-backup", action="store_true")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.db):
        print(f"ERROR: database not found: {args.db}")
        return 2

    conn = sqlite3.connect(args.db)
    conn.execute("PRAGMA foreign_keys = ON")
    row = conn.execute(
        'SELECT "Id" FROM "LibraryPath" WHERE "Path" = ?', (args.path,)
    ).fetchone()
    if row is None:
        print(f"nothing to do: no LibraryPath row for {args.path}")
        return 0
    path_id = row[0]
    pattern = args.path.rstrip("/") + "/%"

    def count(sql, params=()):
        return conn.execute(sql, params).fetchone()[0]

    files = count('SELECT COUNT(*) FROM "MediaFile" WHERE "Path" LIKE ?', (pattern,))
    items = count('SELECT COUNT(*) FROM "MediaItem" WHERE "LibraryPathId" = ?', (path_id,))
    folders = count('SELECT COUNT(*) FROM "LibraryFolder" WHERE "LibraryPathId" = ?', (path_id,))
    print(f"path id {path_id}: {files} file(s), {items} item(s), {folders} folder(s)")
    if args.dry_run:
        return 0

    if not args.no_backup:
        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        backup = f"{args.db}.bak-{stamp}"
        shutil.copy2(args.db, backup)
        print(f"backup: {backup}")

    with conn:
        removed = conn.execute(
            'DELETE FROM "MediaFile" WHERE "Path" LIKE ?', (pattern,)
        ).rowcount
    print(f"files deleted: {removed}")

    with conn:
        removed = conn.execute(
            'DELETE FROM "MediaItem" WHERE "LibraryPathId" = ?', (path_id,)
        ).rowcount
    print(f"items deleted: {removed}")

    with conn:
        removed = conn.execute(
            '''DELETE FROM "MediaVersion" WHERE "EpisodeId" IS NOT NULL
                 AND "EpisodeId" NOT IN (SELECT "Id" FROM "Episode")'''
        ).rowcount
    print(f"orphan versions deleted: {removed}")

    removed = 0
    while True:
        with conn:
            batch = conn.execute(
                '''DELETE FROM "LibraryFolder" WHERE "LibraryPathId" = ?
                    AND "Id" NOT IN (SELECT "ParentId" FROM "LibraryFolder"
                                      WHERE "ParentId" IS NOT NULL)''',
                (path_id,),
            ).rowcount
        removed += batch
        if batch == 0:
            break
    print(f"folders deleted: {removed}")

    with conn:
        conn.execute('DELETE FROM "LibraryPath" WHERE "Id" = ?', (path_id,))

    remaining = count(
        'SELECT COUNT(*) FROM "MediaFile" WHERE "Path" LIKE ?', (pattern,)
    )
    problems = conn.execute("PRAGMA foreign_key_check").fetchall()
    print(f"remaining files: {remaining}")
    print(f"episodes: {count('SELECT COUNT(*) FROM \"Episode\"')}")
    print(f"shows: {count('SELECT COUNT(*) FROM \"ShowMetadata\"')}")
    print(f"fk violations: {len(problems)}")
    conn.close()
    return 0 if remaining == 0 and not problems else 1


if __name__ == "__main__":
    sys.exit(main())
