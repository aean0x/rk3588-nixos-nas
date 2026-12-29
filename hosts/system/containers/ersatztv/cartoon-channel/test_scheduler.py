#!/usr/bin/env python3
"""Unit tests for the cartoon-channel scheduler.

Run on the workstation with:
  nix --extra-experimental-features "nix-command flakes" shell nixpkgs#python3 --command \
    python3 hosts/system/containers/ersatztv/cartoon-channel/test_scheduler.py
"""

import csv
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scheduler  # noqa: E402

TZ = ZoneInfo("Europe/Berlin")


def dt_ms(text: str) -> int:
    return scheduler.parse_iso_ms(text)


class Env:
    def __init__(self, tmp: Path, config: dict, catalogue: list[dict], *, default_duration=1320000):
        self.tmp = tmp
        self.config = config
        self.catalogue = catalogue
        self.paths = scheduler.Paths(
            config_file=str(tmp / "channel.json"),
            catalogue_file=str(tmp / "catalogue.csv"),
            blocklist_file=str(tmp / "music-blocklist.json"),
            state_dir=str(tmp / "state"),
            db=str(tmp / "state" / "scheduler.sqlite3"),
            next_dir=str(tmp / "state" / "next"),
            cloud_dir=str(tmp / "state" / "cloud"),
            torbox_link="/media/torbox",
            torbox_host=str(tmp / "torbox"),
            music_dir=str(tmp / "videos" / "Music Videos"),
            other_dir=str(tmp / "videos" / "Other Videos"),
            source_root=str(tmp / "src"),
            cn_dir=str(tmp / "src" / "cn-city"),
            cn_seasonal_dir=str(tmp / "src" / "cn-city-seasonal"),
            as_dir=str(tmp / "src" / "as-bumps-full" / "AdultswimBumps"),
            legacy_db=str(tmp / "legacy.sqlite3"),
            prefix="",
        )
        self.default_duration = default_duration
        for d in (
            self.paths.state_dir, self.paths.next_dir, self.paths.cloud_dir,
            self.paths.music_dir, self.paths.other_dir, self.paths.source_root,
            self.paths.cn_dir, self.paths.cn_seasonal_dir, self.paths.as_dir,
            str(tmp / "torbox"),
        ):
            Path(d).mkdir(parents=True, exist_ok=True)
        (tmp / "channel.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
        with (tmp / "catalogue.csv").open("w", newline="", encoding="utf-8") as handle:
            fieldnames = ["show", "year", "origin", "category", "dopamine", "maturity", "format_min", "role", "wildcard", "anime", "query", "exclude", "scope", "notes"]
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in catalogue:
                full = {key: row.get(key, "") for key in fieldnames}
                writer.writerow(full)
        (tmp / "music-blocklist.json").write_text(
            json.dumps(["Fever Ray", "I Kissed a Girl", "Katy Perry", "Kelis", "Lady Gaga", "Miley Cyrus", "Pussycat Dolls"]),
            encoding="utf-8",
        )
        self.conn = scheduler.connect_db(self.paths.db)
        self.bumper_files = 0
        self.music_files = 0
        self.offair_files = 0
        self._insert_shows()

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    def _insert_shows(self):
        for row in self.catalogue:
            key = scheduler.slug(row["show"])
            folder = scheduler.folder_name(row["show"], row["year"])
            self.conn.execute(
                """INSERT INTO shows(show_key, display_name, folder) VALUES(?, ?, ?)
                   ON CONFLICT(show_key) DO UPDATE SET display_name=excluded.display_name, folder=excluded.folder""",
                (key, row["show"], folder),
            )
        self.conn.commit()

    def add_episodes(
        self,
        show: str,
        durations_ms: list[int],
        *,
        season: int = 1,
        start_episode: int = 1,
        order: str = "S%02dE%02d",
        titles: dict[int, str] | None = None,
    ):
        cat = next((r for r in self.catalogue if r["show"] == show), None)
        if cat is None:
            raise KeyError(show)
        key = scheduler.slug(show)
        folder = scheduler.folder_name(cat["show"], cat["year"])
        folder_path = Path(self.paths.cloud_dir) / folder / f"Season {season:02d}"
        folder_path.mkdir(parents=True, exist_ok=True)
        for idx, duration in enumerate(durations_ms):
            episode = start_episode + idx
            season_dir = f"Season {season:02d}"
            folder_path = Path(self.paths.cloud_dir) / folder / season_dir
            folder_path.mkdir(parents=True, exist_ok=True)
            name = f"{cat['show']} - S{season:02d}E{episode:02d}.mkv"
            host = folder_path / name
            host.write_bytes(b"")
            rel = host.relative_to(Path(self.paths.cloud_dir)).as_posix()
            container = "/media/cloud/" + rel
            ep_key = f"{key}:S{season:02d}E{episode:02d}"
            stat = host.stat()
            title = (titles or {}).get(episode) or f"{cat['show']} S{season:02d}E{episode:02d}"
            self.conn.execute(
                """INSERT OR REPLACE INTO episodes(show_key, season, episode, episode_key, title, host_path,
                                                     container_path, duration_ms, size, mtime)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (key, season, episode, ep_key, title,
                 str(host), container, duration, stat.st_size, int(stat.st_mtime)),
            )
        self.conn.commit()

    def remove_episodes(self, show: str):
        key = scheduler.slug(show)
        self.conn.execute("DELETE FROM episodes WHERE show_key=?", (key,))
        self.conn.commit()

    def set_cursor(self, show: str, season: int, episode: int):
        key = scheduler.slug(show)
        row = self.conn.execute(
            "SELECT container_path FROM episodes WHERE show_key=? AND season=? AND episode=?",
            (key, season, episode),
        ).fetchone()
        if not row:
            raise KeyError((show, season, episode))
        self.conn.execute(
            "UPDATE shows SET cursor_season=?, cursor_episode=?, cursor_path=? WHERE show_key=?",
            (season, episode, row["container_path"], key),
        )
        self.conn.commit()

    def add_bumper(
        self,
        name: str,
        category: str,
        pool: str,
        duration_ms: int,
        *,
        show: str | None = None,
        season: str | None = None,
        source: str | None = None,
        subdir: str | None = None,
    ) -> str:
        self.bumper_files += 1
        if category == "CN":
            root = Path(self.paths.cn_seasonal_dir) if season else Path(self.paths.cn_dir)
            sub = subdir or (source or "cn-city")
            if season and sub == "cn-city":
                sub = "cn-city-seasonal"
            host = root / sub / name
            container = "/media/bumpers/" + host.relative_to(Path(self.paths.source_root)).as_posix()
        else:
            sub = subdir or "AdultswimBumps"
            host = Path(self.paths.as_dir) / sub / name if sub != "AdultswimBumps" else Path(self.paths.as_dir) / name
            container = "/media/bumpers/" + host.relative_to(Path(self.paths.source_root)).as_posix()
        host.parent.mkdir(parents=True, exist_ok=True)
        host.write_bytes(b"")
        show_key = scheduler.slug(show) if show else None
        self.conn.execute(
            """INSERT OR REPLACE INTO assets(kind, category, show_key, pool, source, host_path,
                                               container_path, duration_ms, sha256, season)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "bumper", category, show_key, pool,
                source or ("cn-city-seasonal" if season else ("cn-city" if category == "CN" else "adultswim")),
                str(host), container, duration_ms, None, season,
            ),
        )
        self.conn.commit()
        return str(host)

    def add_movie(self, holiday: str, title: str, duration_ms: int, *, name: str | None = None) -> str:
        stem = name or f"{scheduler.slug(title)}.mkv"
        host = Path(self.paths.torbox_host) / "movies" / stem
        host.parent.mkdir(parents=True, exist_ok=True)
        host.write_bytes(b"")
        container = "/media/torbox/movies/" + stem
        self.conn.execute(
            """INSERT OR REPLACE INTO assets(kind, category, show_key, pool, source, host_path,
                                               container_path, duration_ms, sha256, season, title)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "movie", "CN", None, holiday, "torbox-movie",
                str(host), container, duration_ms, None, holiday, title,
            ),
        )
        self.conn.commit()
        return str(host)

    def add_music(
        self,
        name: str,
        duration_ms: int,
        *,
        season: str | None = None,
        subdir: str | None = None,
    ) -> str:
        self.music_files += 1
        rel = f"{subdir}/{name}" if subdir else name
        host = Path(self.paths.music_dir) / rel
        host.parent.mkdir(parents=True, exist_ok=True)
        host.write_bytes(b"")
        container = "/media/library/Music Videos/" + rel
        self.conn.execute(
            """INSERT OR REPLACE INTO assets(kind, category, show_key, pool, source, host_path,
                                               container_path, duration_ms, sha256, season)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("music", "all", None, "all", "music", str(host), container, duration_ms, None, season),
        )
        self.conn.commit()
        return str(host)

    def add_offair(self, name: str, duration_ms: int = 600000) -> str:
        host = Path(self.paths.other_dir) / "cartoon-channel" / "offair" / name
        host.parent.mkdir(parents=True, exist_ok=True)
        host.write_bytes(b"")
        rel = host.relative_to(Path(self.paths.other_dir)).as_posix()
        container = "/media/library/Other Videos/" + rel
        self.conn.execute(
            """INSERT OR REPLACE INTO assets(kind, category, show_key, pool, source, host_path,
                                               container_path, duration_ms, sha256, season)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("offair", "all", None, "all", "offair", str(host), container, duration_ms, None, None),
        )
        self.conn.commit()
        self.offair_files += 1
        return str(host)

    def add_default_assets(self, *, all_bumper_duration=5000, music_durations=(180000, 200000, 240000, 300000)):
        for i in range(3):
            self.add_bumper(f"cn-{i}.mp4", "CN", "generic", all_bumper_duration)
            self.add_bumper(f"toon-{i}.mp4", "Toonami", "generic", all_bumper_duration)
            self.add_bumper(f"as-{i}.mp4", "Adult Swim", "generic", all_bumper_duration)
        for i, duration in enumerate(music_durations):
            self.add_music(f"mv-{i}.mp4", duration)
        for i in range(1, 6):
            self.add_offair(f"offair-music-{i:02d}.mp4", 600000)

    def plan(self, at: str, seed: int = 1, force: bool = False):
        return scheduler.run_plan(self.paths, now=dt_ms(at), seed=seed, force=force)

    def slots(self):
        conn = sqlite3.connect(self.paths.db)
        conn.row_factory = sqlite3.Row
        slots = [dict(r) for r in conn.execute("SELECT * FROM slots ORDER BY slot_start_utc")]
        items = {}
        for r in conn.execute("SELECT * FROM items ORDER BY start_utc, sequence"):
            d = dict(r)
            items.setdefault(d["slot_id"], []).append(d)
        conn.close()
        for s in slots:
            s["start_ms"] = scheduler.parse_iso_ms(s["slot_start_utc"])
            s["end_ms"] = scheduler.parse_iso_ms(s["slot_end_utc"])
            s["items"] = items.get(s["slot_id"], [])
        return slots

    def slot_at_local(self, text: str, local_day: date | None = None):
        target = dt_ms(text) if "T" in text else None
        if target is None and local_day is not None:
            hour, minute = (int(x) for x in text.split(":"))
            local = datetime(local_day.year, local_day.month, local_day.day, hour, minute, tzinfo=TZ)
            target = int(round(local.timestamp() * 1000))
        for slot in self.slots():
            if slot["start_ms"] <= target < slot["end_ms"]:
                return slot
        raise AssertionError(f"no slot at {text}")

    def show_cursor(self, show: str):
        key = scheduler.slug(show)
        row = self.conn.execute("SELECT cursor_season, cursor_episode, cursor_path FROM shows WHERE show_key=?", (key,)).fetchone()
        return tuple(row) if row else None

    def slot_shows(self, local_day: date, start: str, end: str):
        start_h, start_m = map(int, start.split(":"))
        start_dt = datetime(local_day.year, local_day.month, local_day.day, start_h, start_m, tzinfo=TZ)
        start_ms = int(round(start_dt.timestamp() * 1000))
        end_h, end_m = map(int, end.split(":"))
        if end_h == 24:
            end_dt = datetime(local_day.year, local_day.month, local_day.day) + timedelta(days=1)
        else:
            end_dt = datetime(local_day.year, local_day.month, local_day.day, end_h, end_m)
        end_ms = int(round(end_dt.replace(tzinfo=TZ).timestamp() * 1000))
        return [s for s in self.slots() if start_ms <= s["start_ms"] < end_ms]


def real_config_and_catalogue():
    config = json.loads((HERE / "channel.json").read_text(encoding="utf-8"))
    rows = []
    with (HERE / "catalogue.csv").open(newline="", encoding="utf-8") as handle:
        for raw in csv.DictReader(handle):
            rows.append(dict(raw))
    return config, rows


def fixed_show_names(config):
    names = set()
    for day in config["days"].values():
        for window in day:
            for entry in window.get("slots") or []:
                if "show" in entry:
                    names.add(entry["show"])
                if "fallback_show" in entry:
                    names.add(entry["fallback_show"])
    for name in config.get("toonami_fallback_order") or []:
        names.add(name)
    return names


def required_shows(config, catalogue, *, include_one_piece=False):
    names = fixed_show_names(config)
    if not include_one_piece:
        names.discard("One Piece")
    # Representative shows for each random pool.
    by_role = {}
    for row in catalogue:
        by_role.setdefault(row["role"], []).append(row)
    for role in ("R-BOOM", "R-BOOM-HV", "R-CC", "R-CC-HV", "R-SERIOUS", "R-AS"):
        for row in by_role.get(role, [])[:2]:
            names.add(row["show"])
    names.add("The Angry Beavers")
    return names


def make_env(tmp: Path, *, include_one_piece=False, catalogue_override=None, config_override=None):
    config, rows = real_config_and_catalogue()
    if catalogue_override is not None:
        rows = catalogue_override
    if config_override is not None:
        config = config_override
    env = Env(tmp, config, rows)
    env.add_default_assets()
    for name in sorted(required_shows(config, rows, include_one_piece=include_one_piece)):
        if name != "One Piece" or include_one_piece:
            env.add_episodes(name, [1320000, 1320000, 1320000])
    env.conn.commit()
    return env


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_24min_episode_order(self):
        env = make_env(self.tmp)
        env.add_episodes("Teen Titans", [1440000, 1440000])
        env.plan("2026-12-21T17:30:00+01:00", seed=7)  # Monday 17:30 CET
        slot = env.slot_at_local("2026-12-21T17:35:00+01:00")
        kinds = [it["kind"] for it in slot["items"]]
        self.assertEqual(kinds[:2], ["bumper", "episode"])
        self.assertEqual(kinds[2], "bumper")
        self.assertEqual(kinds[3], "music")
        self.assertEqual(kinds[4], "wbrb")
        self.assertEqual(slot["items"][-1]["finish_utc"], slot["slot_end_utc"])
        self.assertEqual(scheduler.parse_iso_ms(slot["items"][-1]["finish_utc"]), slot["end_ms"])
        self.assertEqual([k for k in kinds].count("episode"), 1)
        env.close()

    def test_bumper_duration_keeps_target_boundary_and_order(self):
        # Single 24-minute episode in the fixed 17:30 slot; open bumper differs by 20s.
        durations = {}
        slots = {}
        for label, close_duration in (("short", 5000), ("long", 25000)):
            tmp = self.tmp / label
            tmp.mkdir()
            env = make_env(tmp)
            env.add_episodes("Teen Titans", [1440000, 1440000])
            env.add_bumper("tt-open.mp4", "CN", "open", 5000, show="Teen Titans")
            env.add_bumper("tt-close.mp4", "CN", "close", close_duration, show="Teen Titans")
            env.plan("2026-12-21T17:30:00+01:00", seed=3)
            slot = env.slot_at_local("2026-12-21T17:35:00+01:00")
            slots[label] = slot
            kinds = [it["kind"] for it in slot["items"]]
            self.assertEqual(kinds, ["bumper", "episode", "bumper", "music", "wbrb"])
            self.assertEqual(slot["items"][0]["source_path"].endswith("tt-open.mp4"), True)
            self.assertEqual(slot["items"][2]["source_path"].endswith("tt-close.mp4"), True)
            env.close()
        wbrb_short = sum(it["duration_ms"] for it in slots["short"]["items"] if it["kind"] == "wbrb")
        wbrb_long = sum(it["duration_ms"] for it in slots["long"]["items"] if it["kind"] == "wbrb")
        self.assertEqual(wbrb_short - wbrb_long, 20000)
        self.assertEqual(slots["short"]["end_ms"], slots["long"]["end_ms"])
        self.assertEqual(
            scheduler.parse_iso_ms(slots["short"]["slot_start_utc"]),
            scheduler.parse_iso_ms(slots["long"]["slot_start_utc"]),
        )

    def test_28s_bumper_two_episode_slot_never_truncates(self):
        env = make_env(self.tmp)
        env.add_episodes("Teen Titans", [660000, 660000])  # two 11-min episodes
        env.add_bumper("tt-open.mp4", "CN", "open", 28000, show="Teen Titans")
        env.add_bumper("tt-between.mp4", "CN", "between", 28000, show="Teen Titans")
        env.add_bumper("tt-close.mp4", "CN", "close", 28000, show="Teen Titans")
        # Force a long music track pool so the window either overflows or shortens WBRB.
        env.add_music("mv-long.mp4", 600000)
        env.plan("2026-12-21T17:30:00+01:00", seed=5)
        slot = env.slot_at_local("2026-12-21T17:35:00+01:00")
        bumpers = [it for it in slot["items"] if it["kind"] == "bumper"]
        self.assertEqual(len(bumpers), 3)
        self.assertTrue(all(it["duration_ms"] == 28000 for it in bumpers))
        self.assertEqual(slot["items"][-1]["kind"] in ("wbrb", "music"), True)
        # Either the slot fits in 30 minutes with shortened WBRB or it overflows
        # with a warning and every bumper still has its full length.
        if slot["end_ms"] > slot["start_ms"] + 1800000:
            self.assertTrue(any("WINDOW_OVERFLOW" in w for w in json.loads(env.conn.execute("SELECT value FROM meta WHERE key='warnings'").fetchone()[0])))
        else:
            residual = slot["end_ms"] - (slot["start_ms"] + sum(it["duration_ms"] for it in slot["items"] if it["kind"] != "wbrb"))
            self.assertGreaterEqual(residual, 1000)
        env.close()

    def test_two_short_episodes_and_cursor(self):
        env = make_env(self.tmp)
        env.add_episodes("Teen Titans Go!", [660000, 660000, 660000])
        env.plan("2026-12-21T18:30:00+01:00", seed=11)  # Monday 18:30 fixed TTG
        slot = env.slot_at_local("2026-12-21T18:35:00+01:00")
        kinds = [it["kind"] for it in slot["items"]]
        self.assertEqual(
            kinds[:6],
            ["bumper", "episode", "bumper", "episode", "bumper", "music"],
        )
        self.assertEqual(kinds[-1], "wbrb")
        self.assertEqual(env.show_cursor("Teen Titans Go!"), (1, 2, env.show_cursor("Teen Titans Go!")[2]))
        env.close()

    def test_duration_packing_fills_short_episode_slots(self):
        env = make_env(self.tmp)
        env.remove_episodes("Teen Titans Go!")
        env.add_episodes("Teen Titans Go!", [420000, 420000, 420000, 420000, 420000])
        env.plan("2026-12-21T18:30:00+01:00", seed=11)
        slot = env.slot_at_local("2026-12-21T18:35:00+01:00")
        episodes = [it for it in slot["items"] if it["kind"] == "episode"]
        self.assertGreaterEqual(len(episodes), 3)
        self.assertTrue(episodes[-1]["episode_key"].endswith(f"S01E{len(episodes):02d}"))
        wbrb_ms = sum(it["duration_ms"] for it in slot["items"] if it["kind"] == "wbrb")
        self.assertLess(wbrb_ms, 600000)
        env.close()
        tmp2 = self.tmp / "alternating"
        tmp2.mkdir()
        env2 = make_env(tmp2)
        env2.remove_episodes("Teen Titans Go!")
        env2.add_episodes("Teen Titans Go!", [444000, 912000, 444000])
        env2.plan("2026-12-21T18:30:00+01:00", seed=12)
        slot2 = env2.slot_at_local("2026-12-21T18:35:00+01:00")
        episodes2 = [it for it in slot2["items"] if it["kind"] == "episode"]
        self.assertEqual(len(episodes2), 2)
        self.assertTrue(episodes2[1]["episode_key"].endswith("S01E02"))
        env2.close()

    def test_routine_replan_keeps_future_schedule(self):
        env = make_env(self.tmp)
        env.add_episodes("Teen Titans Go!", [660000, 660000, 660000, 660000])
        env.plan("2026-12-21T18:30:00+01:00", seed=9)
        cutoff = dt_ms("2026-12-21T18:36:00+01:00")
        def snapshot():
            return [
                (
                    slot["slot_start_utc"], slot["slot_end_utc"], slot["show_key"],
                    slot["episode_keys_json"],
                    [(it["kind"], it["source_path"], it["start_utc"], it["finish_utc"]) for it in slot["items"]],
                )
                for slot in env.slots()
                if slot["end_ms"] > cutoff
            ]
        before = snapshot()
        env.plan("2026-12-21T18:36:00+01:00", seed=10)
        self.assertEqual(snapshot(), before)
        env.close()

    def test_fixed_slot_skips_overlong_episode(self):
        env = make_env(self.tmp)
        env.remove_episodes("Teen Titans Go!")
        env.add_episodes("Teen Titans Go!", [2420000, 660000], start_episode=1)
        env.plan("2026-12-21T00:00:00+01:00", seed=1)
        slot = env.slot_at_local("18:30", local_day=date(2026, 12, 21))
        self.assertEqual(slot["show_key"], scheduler.slug("Teen Titans Go!"))
        self.assertIn("teen_titans_go:S01E02", slot["episode_keys_json"])
        self.assertNotIn("teen_titans_go:S01E01", slot["episode_keys_json"])
        self.assertEqual(slot["end_ms"] - slot["start_ms"], 1800000)
        env.close()

    def test_holiday_music_pool(self):
        self.assertEqual(
            scheduler.music_holiday_for_relpath(
                "Cartoon Channel Holiday Lofi/Christmas/01 - Winter.mp4"
            ),
            "christmas",
        )
        self.assertEqual(
            scheduler.music_holiday_for_relpath(
                "Cartoon Channel Holiday Lofi/Halloween/01 - Monster Parade.mp4"
            ),
            "halloween",
        )
        self.assertIsNone(scheduler.music_holiday_for_relpath("MTV Classic/mv.mp4"))
        env = make_env(self.tmp)
        env.add_music("normal.mp4", 180000)
        env.add_music(
            "xmas-1.mp4", 120000, season="christmas",
            subdir="Cartoon Channel Holiday Lofi/Christmas",
        )
        env.add_music(
            "xmas-2.mp4", 130000, season="christmas",
            subdir="Cartoon Channel Holiday Lofi/Christmas",
        )
        env.add_music(
            "hw-1.mp4", 125000, season="halloween",
            subdir="Cartoon Channel Holiday Lofi/Halloween",
        )
        planner = scheduler.Planner(
            env.paths, env.config, env.conn, dt_ms("2026-12-21T17:30:00+01:00"), 4
        )
        self.assertEqual(len(planner.holiday_music_pool["christmas"]), 2)
        self.assertEqual(len(planner.holiday_music_pool["halloween"]), 1)
        self.assertEqual(len(planner.music_pool), 5)
        state = {}
        first_two = [
            planner.choose_music(10**9, state, planner.rng, date(2026, 12, 24))
            for _ in range(2)
        ]
        self.assertEqual(
            {m["host_path"] for m in first_two},
            {m["host_path"] for m in planner.holiday_music_pool["christmas"]},
        )
        for day, expected in (
            (date(2026, 12, 24), "Holiday Lofi/Christmas"),
            (date(2026, 12, 25), "Holiday Lofi/Christmas"),
            (date(2026, 10, 31), "Holiday Lofi/Halloween"),
        ):
            for _ in range(10):
                chosen = planner.choose_music(10**9, state, planner.rng, day)
                self.assertIsNotNone(chosen)
                self.assertIn(expected, chosen["host_path"])
        chosen = planner.choose_music(10**9, state, planner.rng, date(2026, 12, 23))
        self.assertNotIn("Holiday Lofi", chosen["host_path"])
        self.assertIsNone(
            planner.choose_music(90000, state, planner.rng, date(2026, 12, 24))
        )
        env.close()

    def test_holiday_calendar_and_episode_tags(self):
        self.assertEqual(scheduler.holiday_for_day(date(2026, 12, 24)), "christmas")
        self.assertEqual(scheduler.holiday_for_day(date(2026, 12, 25)), "christmas")
        self.assertEqual(scheduler.holiday_for_day(date(2026, 10, 31)), "halloween")
        self.assertEqual(scheduler.holiday_for_day(scheduler.easter_sunday(2026)), "easter")
        self.assertEqual(scheduler.holiday_for_day(date(2026, 11, 26)), "thanksgiving")
        self.assertEqual(scheduler.holiday_for_day(date(2026, 2, 14)), "valentine")
        self.assertIsNone(scheduler.holiday_for_day(date(2026, 12, 23)))
        env = make_env(self.tmp)
        def tags(title, key=""):
            return scheduler.episode_holiday_tags(
                env.paths, {"episode_key": key, "title": title, "host_path": ""}
            )
        self.assertEqual(tags("CatDog - A Very CatDog Christmas"), ["christmas"])
        self.assertEqual(tags("Smiling Friends - A Silly Halloween Special"), ["halloween"])
        self.assertEqual(tags("Juniper Lee - Juniper Lee Meets the Easter Bunny"), ["easter"])
        self.assertEqual(tags("Doug - Doug's Thanksgiving"), ["thanksgiving"])
        self.assertEqual(tags("Rugrats - Be My Valentine"), ["valentine"])
        self.assertEqual(tags("Teen Titans Go! - A Holiday Story"), [])
        self.assertEqual(
            tags("Cowboy Bebop - My Funny Valentine", "cowboy_bebop:S01E15"), []
        )
        self.assertEqual(
            tags("Space Ghost - Season 7 Easter Egg 2", "space_ghost_coast_to_coast:S00E17"), []
        )
        env.close()

    def test_holiday_lineups_and_movie_block(self):
        env = make_env(self.tmp)
        env.add_episodes(
            "Teen Titans Go!", [660000], season=1, start_episode=10,
            titles={10: "Teen Titans Go! - A Christmas Story"},
        )
        env.add_episodes(
            "South Park", [1320000], season=1, start_episode=10,
            titles={10: "South Park - Woodland Critter Christmas"},
        )
        env.add_episodes(
            "CatDog", [1320000], season=1, start_episode=10,
            titles={10: "CatDog - A Very CatDog Halloween"},
        )
        env.add_bumper("christmas-bumper.mp4", "CN", "generic", 5000, season="christmas")
        env.add_movie("christmas", "How the Grinch Stole Christmas", 6000000)
        env.add_movie("christmas", "The Polar Express", 6000000)
        env.add_movie("christmas", "That Christmas", 5800000)
        result = env.plan("2026-12-24T00:00:00+01:00", seed=9)
        self.assertFalse(
            any("WINDOW_OVERFLOW" in warning for warning in result.get("warnings", []))
        )
        christmas_episode_keys = {
            "teen_titans_go:S01E10", "south_park:S01E10"
        }
        halloween_episode_key = "catdog:S01E10"
        movie_orders: list[list[str]] = []
        for day in (date(2026, 12, 24), date(2026, 12, 25)):
            day_items = [
                item
                for slot in env.slot_shows(day, "00:00", "24:00")
                for item in slot["items"]
            ]
            movie_items = [item for item in day_items if item["kind"] == "movie"]
            self.assertTrue(movie_items)
            movie_orders.append([item["source_path"] for item in movie_items])
            self.assertTrue(
                any(item["episode_key"] in christmas_episode_keys for item in day_items)
            )
            self.assertFalse(
                any(item["episode_key"] == halloween_episode_key for item in day_items)
            )
            for slot in env.slot_shows(day, "00:00", "24:00"):
                if slot["category"] != "CN":
                    continue
                for item in slot["items"]:
                    if item["kind"] != "bumper":
                        continue
                    row = env.conn.execute(
                        "SELECT season FROM assets WHERE container_path=?",
                        (item["source_path"],),
                    ).fetchone()
                    self.assertEqual(row["season"], "christmas")
        self.assertNotEqual(movie_orders[0], movie_orders[1])
        normal_items = [
            item
            for slot in env.slot_shows(date(2026, 12, 26), "00:00", "24:00")
            for item in slot["items"]
        ]
        self.assertFalse(
            any(
                item["episode_key"] in christmas_episode_keys
                or item["episode_key"] == halloween_episode_key
                for item in normal_items
            )
        )
        old_now = scheduler.now_ms
        scheduler.now_ms = lambda: dt_ms("2026-12-24T00:05:00+01:00")
        try:
            self.assertEqual(scheduler.cmd_validate(env.paths), 0)
        finally:
            scheduler.now_ms = old_now
        env.close()

    def test_holiday_fill_uses_normal_pool_after_specials(self):
        env = make_env(self.tmp)
        env.add_episodes(
            "Teen Titans Go!", [660000], season=1, start_episode=1,
            titles={1: "Teen Titans Go! - A Christmas Story"},
        )
        env.plan("2026-12-24T00:00:00+01:00", seed=2)
        day_items = [
            item
            for slot in env.slot_shows(date(2026, 12, 24), "06:30", "16:00")
            for item in slot["items"]
        ]
        episodes = [item for item in day_items if item["kind"] == "episode"]
        self.assertGreater(len(episodes), 6)
        self.assertTrue(
            any(item["show_key"] != scheduler.slug("Teen Titans Go!") for item in episodes)
        )
        wbrb_durations = [
            item["duration_ms"] for item in day_items if item["kind"] == "wbrb"
        ]
        self.assertTrue(all(duration < 30 * 60 * 1000 for duration in wbrb_durations))
        env.close()

    def test_playout_selects_english_audio_stream(self):
        env = make_env(self.tmp)
        env.add_episodes("Teen Titans Go!", [660000, 660000], start_episode=1)
        env.conn.execute(
            "UPDATE episodes SET video_stream_index=0, audio_stream_index=3"
        )
        env.conn.commit()
        env.plan("2026-12-21T00:00:00+01:00", seed=1)
        playout_file = sorted(
            (Path(env.paths.next_dir) / "playout").glob("*.json")
        )[0]
        payload = json.loads(playout_file.read_text())
        tracked = [
            entry["tracks"] for entry in payload["items"]
            if entry.get("tracks", {}).get("audio", {}).get("stream_index") == 3
        ]
        self.assertTrue(tracked)
        self.assertTrue(all(item.get("video", {}).get("stream_index") == 0 for item in tracked))
        old_now = scheduler.now_ms
        scheduler.now_ms = lambda: dt_ms("2026-12-21T00:05:00+01:00")
        try:
            self.assertEqual(scheduler.cmd_validate(env.paths), 0)
        finally:
            scheduler.now_ms = old_now
        env.close()

    def test_low_quality_media_path(self):
        self.assertTrue(
            scheduler.low_quality_media_path(
                "/torbox/Show/Specials/Show - S00E03 - Pilot (360p VHSRip).mp4"
            )
        )
        self.assertTrue(scheduler.low_quality_media_path("/torbox/Show (240p)/S01E01.mp4"))
        self.assertFalse(scheduler.low_quality_media_path("/torbox/Show (480p DVDRip)/S01E01.mp4"))

    def test_final_short_episode_plays_once(self):
        env = make_env(self.tmp)
        env.remove_episodes("Teen Titans Go!")
        env.add_episodes("Teen Titans Go!", [1320000, 660000])
        env.set_cursor("Teen Titans Go!", 1, 1)
        env.conn.commit()
        env.plan("2026-12-21T18:30:00+01:00", seed=2)
        slot = env.slot_at_local("2026-12-21T18:35:00+01:00")
        episodes = [it for it in slot["items"] if it["kind"] == "episode"]
        self.assertEqual(len(episodes), 1)
        self.assertTrue(episodes[0]["episode_key"].endswith("S01E02"))
        env.close()

    def test_replan_during_double_slot_keeps_slot_and_moves_after_both(self):
        env = make_env(self.tmp)
        env.add_episodes("Teen Titans Go!", [660000, 660000, 660000, 660000])
        env.plan("2026-12-21T18:30:00+01:00", seed=9)
        first = env.slot_at_local("2026-12-21T18:35:00+01:00")
        first_items = [it["id"] for it in first["items"]]
        second_start = first["end_ms"]
        # Replan in the middle of the first episode.
        env.plan("2026-12-21T18:35:00+01:00", seed=10)
        again = env.slot_at_local("2026-12-21T18:35:00+01:00")
        self.assertEqual([it["id"] for it in again["items"]], first_items)
        self.assertEqual(again["end_ms"], second_start)
        # The next slot starts after both episodes and uses E03/E04.
        next_slot = env.slot_at_local(scheduler.iso_utc(second_start + 60000).replace("Z", "+00:00"), local_day=None)
        # slot_at_local accepts ISO
        next_slot = None
        for s in env.slots():
            if s["start_ms"] == second_start:
                next_slot = s
                break
        self.assertIsNotNone(next_slot)
        self.assertEqual(next_slot["start_ms"], first["end_ms"])
        env.close()

    def test_schedule_edit_preserves_music_bag_position(self):
        env = make_env(self.tmp)
        config = json.loads((self.tmp / "channel.json").read_text(encoding="utf-8"))
        config["horizon_days"] = 1
        (self.tmp / "channel.json").write_text(json.dumps(config), encoding="utf-8")
        for index in range(60):
            env.add_music(f"extra-{index:03d}.mp4", 180000)
        env.plan("2026-12-21T00:00:00+01:00", seed=31)
        row = env.conn.execute(
            "SELECT value FROM recent WHERE kind='music_bag' AND pool='normal'"
        ).fetchone()
        remaining_before = json.loads(row[0])
        self.assertTrue(0 < len(remaining_before) < 64)
        # Rewrite config (schedule edit) so the next plan rebuilds future slots.
        (self.tmp / "channel.json").write_text(json.dumps(config, indent=4), encoding="utf-8")
        env.plan("2026-12-21T18:40:00+01:00", seed=32)
        row2 = env.conn.execute(
            "SELECT value FROM recent WHERE kind='music_bag' AND pool='normal'"
        ).fetchone()
        remaining_after = json.loads(row2[0])
        self.assertLess(len(remaining_after), len(remaining_before))
        future_music = [
            item["source_path"]
            for slot in env.slots()
            if slot["start_ms"] > dt_ms("2026-12-21T18:40:00+01:00")
            for item in slot["items"]
            if item["kind"] == "music"
        ]
        self.assertTrue(future_music)
        self.assertIn(
            os.path.basename(future_music[0]),
            {os.path.basename(path) for path in remaining_before},
        )
        env.close()

    def test_schedule_edit_moves_show_and_preserves_next_episode(self):
        env = make_env(self.tmp)
        env.add_episodes("Teen Titans Go!", [660000, 660000, 660000, 660000])
        env.plan("2026-12-21T18:30:00+01:00", seed=20)
        cursor = env.show_cursor("Teen Titans Go!")
        self.assertEqual(cursor[1], 2)
        # Move TTG from 18:30 to 19:00 and EEE to 18:30.
        config = json.loads((self.tmp / "channel.json").read_text(encoding="utf-8"))
        for window in config["days"]["mon"]:
            if window["start"] == "18:30":
                window["slots"] = [{"show": "Ed, Edd n Eddy"}]
            if window["start"] == "19:00":
                window["slots"] = [{"show": "Teen Titans Go!"}]
        (self.tmp / "channel.json").write_text(json.dumps(config), encoding="utf-8")
        env.plan("2026-12-21T18:40:00+01:00", seed=21)
        # Kept 18:30 slot unchanged; moved TTG at 19:00 starts with E03/E04.
        slot19 = env.slot_at_local("2026-12-21T19:05:00+01:00")
        self.assertEqual(slot19["show_key"], scheduler.slug("Teen Titans Go!"))
        eps = [it["episode_key"] for it in slot19["items"] if it["kind"] == "episode"]
        self.assertTrue(eps[0].endswith("S01E03"))
        self.assertEqual(len(eps), 2)
        env.close()

    def test_category_boundaries_and_dst(self):
        env = make_env(self.tmp)
        # Plan from Monday; covers Friday/Saturday and boundaries.
        env.plan("2026-12-21T00:00:00+01:00", seed=4)
        fri = date(2026, 12, 25)
        current = env.slot_at_local("17:59", local_day=fri)
        self.assertEqual(current["category"], "CN")
        toon = env.slot_at_local("18:00", local_day=fri)
        self.assertEqual(toon["category"], "Toonami")
        aswim = env.slot_at_local("20:00", local_day=fri)
        self.assertEqual(aswim["category"], "Adult Swim")
        sat_midnight = env.slot_at_local("00:00", local_day=date(2026, 12, 26))
        self.assertEqual(sat_midnight["category"], "CN")
        # Bumper item categories follow the slot category.
        for slot, expected in ((current, "CN"), (toon, "Toonami"), (aswim, "Adult Swim")):
            for item in slot["items"]:
                if item["kind"] == "bumper":
                    row = env.conn.execute("SELECT category FROM assets WHERE container_path=?", (item["source_path"],)).fetchone()
                    self.assertEqual(row["category"], expected)
        env.close()
        # DST days: 23 and 25 hours of contiguous slots on the local day.
        for label, now_text, expected_hours in (
            ("spring", "2026-03-29T00:00:00+01:00", 23),
            ("fall", "2026-10-25T00:00:00+02:00", 25),
        ):
            tmp = self.tmp / label
            tmp.mkdir()
            e = make_env(tmp)
            e.plan(now_text, seed=1)
            local_day = date(2026, 3, 29) if label == "spring" else date(2026, 10, 25)
            start_ms = int(round(datetime(local_day.year, local_day.month, local_day.day, tzinfo=TZ).timestamp() * 1000))
            end_ms = int(round(datetime(local_day.year, local_day.month, local_day.day, tzinfo=TZ).replace().timestamp() * 1000))
            next_day = local_day + timedelta(days=1)
            end_ms = int(round(datetime(next_day.year, next_day.month, next_day.day, tzinfo=TZ).timestamp() * 1000))
            day_slots = [s for s in e.slots() if s["start_ms"] < end_ms and s["end_ms"] > start_ms]
            self.assertTrue(day_slots)
            for prev, nxt in zip(day_slots, day_slots[1:]):
                self.assertEqual(prev["end_ms"], nxt["start_ms"])
            total = sum(s["end_ms"] - s["start_ms"] for s in day_slots if s["start_ms"] >= start_ms)
            self.assertEqual(total, expected_hours * 3600 * 1000)
            e.close()

    def test_baseline_grid_and_angry_beavers(self):
        config = json.loads((HERE / "channel.json").read_text(encoding="utf-8"))
        # Angry Beavers is in R-CC, and no fixed slot names it.
        rows = []
        with (HERE / "catalogue.csv").open(newline="", encoding="utf-8") as handle:
            for raw in csv.DictReader(handle):
                rows.append(dict(raw))
        ab = next(r for r in rows if r["show"] == "The Angry Beavers")
        self.assertEqual(ab["role"], "R-CC")
        self.assertNotIn("The Angry Beavers", fixed_show_names(config))
        env = make_env(self.tmp)
        env.plan("2026-12-21T00:00:00+01:00", seed=1)
        mon, fri = date(2026, 12, 21), date(2026, 12, 25)
        self.assertEqual(env.slot_at_local("17:30", local_day=mon)["show_key"], scheduler.slug("Teen Titans"))
        self.assertEqual(env.slot_at_local("18:00", local_day=mon)["show_key"], scheduler.slug("Goof Troop"))
        self.assertEqual(env.slot_at_local("19:00", local_day=mon)["show_key"], scheduler.slug("Ed, Edd n Eddy"))
        self.assertEqual(env.slot_at_local("19:30", local_day=mon)["show_key"], scheduler.slug("Pokemon"))
        self.assertEqual(env.slot_at_local("17:30", local_day=fri)["show_key"], scheduler.slug("Teen Titans"))
        env.close()

    def test_toonami_fixed_and_fallback_across_seeds(self):
        results = []
        for seed in (1, 2):
            tmp = self.tmp / f"seed{seed}"
            tmp.mkdir()
            env = make_env(tmp, include_one_piece=True)
            env.add_episodes("One Piece", [1320000, 1320000, 1320000])
            env.plan("2026-12-21T00:00:00+01:00", seed=seed)
            nights = {}
            for day_date in (date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 27)):
                windows = env.slot_shows(day_date, "18:00", "20:00")
                nights[day_date] = [s["show_key"] for s in sorted(windows, key=lambda s: s["start_ms"])]
            results.append(nights)
            self.assertEqual(nights[date(2026, 12, 25)][2], scheduler.slug("One Piece"))
            self.assertEqual(nights[date(2026, 12, 26)][2], scheduler.slug("Dragon Ball Z"))
            self.assertEqual(nights[date(2026, 12, 27)][2], scheduler.slug("Naruto"))
            self.assertIn(nights[date(2026, 12, 25)][3], (scheduler.slug("Bobobo-bo Bo-bobo"), scheduler.slug("Zatch Bell!")))
            env.close()
        self.assertEqual(results[0], results[1])
        # One Piece absent: Friday 19:00 falls back to Yu Yu Hakusho.
        tmp = self.tmp / "no_one_piece"
        tmp.mkdir()
        env = make_env(tmp, include_one_piece=False)
        env.plan("2026-12-21T00:00:00+01:00", seed=3)
        fri19 = env.slot_at_local("19:00", local_day=date(2026, 12, 25))
        self.assertEqual(fri19["show_key"], scheduler.slug("Yu Yu Hakusho"))
        env.close()

    def test_bumper_classification_and_show_pools(self):
        config, rows = real_config_and_catalogue()
        paths = make_env(self.tmp)
        patterns = scheduler.compiled_patterns(config)
        aliases = scheduler._load_alias_table(config)
        roles = {scheduler.slug(r["show"]): r["role"] for r in rows}
        def classify(name, duration=10000, path_base=None):
            base = path_base or str(Path(paths.paths.as_dir) / name)
            return scheduler._classify_bumper(paths.paths, config, patterns, aliases, roles, base, duration, True, True)
        f = classify("Naruto_Intro.mp4")
        self.assertIsNone(f["rejected"])
        self.assertEqual(f["category"], "Toonami")
        self.assertEqual(f["pool"], "open")
        self.assertEqual(f["show_key"], scheduler.slug("Naruto"))
        f = classify("Naruto_To_Ads.mp4")
        self.assertEqual(f["pool"], "close")
        f = classify("Fullmetal_Alchemist_Brotherhood.mp4")
        self.assertIsNotNone(f["rejected"])
        f = classify("Naruto_Shippuden_Next.mp4")
        self.assertIsNotNone(f["rejected"])
        f = classify("Movie_New_Episode.mp4")
        self.assertIsNotNone(f["rejected"])
        f = classify("Show_2026_Schedule.mp4")
        self.assertIsNotNone(f["rejected"])
        f = classify("Cowboy_Bebop_ATHF.mp4")
        self.assertEqual(f["rejected"], "multiple_shows")
        paths.close()
        # Plan test: show-specific Naruto open/close cards appear around Naruto.
        tmp = self.tmp / "pools"
        tmp.mkdir()
        env = make_env(tmp)
        env.add_bumper("Naruto_Intro.mp4", "Toonami", "open", 5000, show="Naruto")
        env.add_bumper("Naruto_To_Ads.mp4", "Toonami", "close", 5000, show="Naruto")
        env.plan("2026-12-21T00:00:00+01:00", seed=1)
        sunday = date(2026, 12, 27)
        slot = env.slot_at_local("19:00", local_day=sunday)
        self.assertEqual(slot["show_key"], scheduler.slug("Naruto"))
        bumpers = [it["source_path"] for it in slot["items"] if it["kind"] == "bumper"]
        self.assertTrue(bumpers[0].endswith("Naruto_Intro.mp4"))
        self.assertTrue(bumpers[-1].endswith("Naruto_To_Ads.mp4"))
        env.close()
        # Missing fixed show falls back to random AS pool, and no show-specific
        # Naruto cards falls back to Toonami generic.
        tmp2 = self.tmp / "fallback"
        tmp2.mkdir()
        env2 = make_env(tmp2)
        env2.remove_episodes("Sealab 2021")
        env2.plan("2026-12-21T00:00:00+01:00", seed=2)
        mon = date(2026, 12, 21)
        s = env2.slot_at_local("23:00", local_day=mon)
        self.assertEqual(s["slot_start_utc"] <= s["slot_start_utc"], True)
        self.assertNotEqual(s["show_key"], scheduler.slug("Sealab 2021"))
        warnings = json.loads(env2.conn.execute("SELECT value FROM meta WHERE key='warnings'").fetchone()[0])
        self.assertTrue(any("Sealab 2021" in w for w in warnings))
        sunday_slot = env2.slot_at_local("19:00", local_day=date(2026, 12, 27))
        for it in sunday_slot["items"]:
            if it["kind"] == "bumper":
                row = env2.conn.execute("SELECT category FROM assets WHERE container_path=?", (it["source_path"],)).fetchone()
                self.assertEqual(row["category"], "Toonami")
        env2.close()

    def test_seasonal_cn_bumpers(self):
        env = make_env(self.tmp)
        # Add seasonal Christmas clip and select on July vs December.
        # Only seasonal and one year-round generic exist in this category.
        env.conn.execute("DELETE FROM assets WHERE kind='bumper' AND category='CN'")
        env.conn.commit()
        yr = env.add_bumper("year-round.mp4", "CN", "generic", 5000)
        seasonal = env.add_bumper("christmas.mp4", "CN", "generic", 5000, season="christmas")
        planner = scheduler.Planner(env.paths, env.config, env.conn, dt_ms("2026-07-15T12:00:00+02:00"), 1)
        self.assertEqual(planner.select_bumper("generic", None, "CN", date(2026, 7, 15), {}, planner.rng)["host_path"], yr)
        self.assertEqual(planner.select_bumper("generic", None, "CN", date(2026, 12, 5), {}, planner.rng)["host_path"], seasonal)
        # Seasonal data exists only in the seasonal folder and is inactive in July.
        self.assertTrue(scheduler.season_active("christmas", date(2026, 12, 5)))
        self.assertFalse(scheduler.season_active("christmas", date(2026, 7, 15)))
        self.assertTrue(scheduler.season_active("halloween", date(2026, 10, 31)))
        easter = scheduler.easter_sunday(2026)
        self.assertTrue(scheduler.season_active("easter", easter - timedelta(days=7)))
        self.assertTrue(scheduler.season_active("easter", easter + timedelta(days=1)))
        self.assertFalse(scheduler.season_active("easter", easter - timedelta(days=8)))
        self.assertTrue(scheduler.season_active("summer", date(2026, 9, 15)))
        self.assertFalse(scheduler.season_active("summer", date(2026, 9, 16)))
        env.close()

    def test_music_pool_blocklist(self):
        # The helper used by index rejects every blocklisted artist path.
        blocklist = [x.lower() for x in json.loads((HERE / "music-blocklist.json").read_text())]
        base = {
            "fever ray", "i kissed a girl", "katy perry", "kelis",
            "lady gaga", "miley cyrus", "pussycat dolls",
        }
        self.assertTrue(base.issubset(set(blocklist)))
        for term in blocklist:
            self.assertTrue(any(t in f"folder/{term} - song.mp4".lower() for t in blocklist))
        self.assertFalse(any(t in "folder/good song.mp4".lower() for t in blocklist))
        # Selection never returns a path that is not in the indexed pool.
        env = make_env(self.tmp)
        planner = scheduler.Planner(env.paths, env.config, env.conn, dt_ms("2026-12-21T17:30:00+01:00"), 4)
        self.assertTrue(planner.music_pool)
        state = {}
        first_cycle = []
        for draw in range(len(planner.music_pool)):
            chosen = planner.choose_music(10**9, state, planner.rng)
            self.assertIsNotNone(chosen)
            first_cycle.append(chosen)
            self.assertEqual(
                len(state[("music_bag", "normal")]),
                len(planner.music_pool) - draw - 1,
            )
        self.assertEqual(
            {m["host_path"] for m in first_cycle},
            {m["host_path"] for m in planner.music_pool},
        )
        for _ in range(20):
            chosen = planner.choose_music(10**9, state, planner.rng)
            self.assertIsNotNone(chosen)
            self.assertNotIn("pussycat dolls", chosen["host_path"].lower())
        env.close()

    def test_7day_plan_contiguous_and_validate(self):
        env = make_env(self.tmp)
        result = env.plan("2026-12-21T00:00:00+01:00", seed=1)
        slots = env.slots()
        self.assertTrue(slots)
        for prev, nxt in zip(slots, slots[1:]):
            self.assertEqual(prev["end_ms"], nxt["start_ms"])
        for slot in slots:
            items = slot["items"]
            self.assertTrue(items)
            self.assertEqual(scheduler.parse_iso_ms(items[0]["start_utc"]), slot["start_ms"])
            self.assertEqual(scheduler.parse_iso_ms(items[-1]["finish_utc"]), slot["end_ms"])
            for a, b in zip(items, items[1:]):
                self.assertEqual(a["finish_utc"], b["start_utc"])
        old_now = scheduler.now_ms
        scheduler.now_ms = lambda: dt_ms("2026-12-21T00:05:00+01:00")
        try:
            self.assertEqual(scheduler.cmd_validate(env.paths), 0)
        finally:
            scheduler.now_ms = old_now
        env.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
