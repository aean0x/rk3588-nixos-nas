#!/usr/bin/env python3
"""ErsatzTV Next scheduler for the Cartoon Network Classic channel.

Commands:
  fetch-assets   download missing CN and Adult Swim archive files
  index          refresh shows, music, bumpers and offair assets
  import-legacy  import episodes and cursors from the legacy SQLite database
  plan           write Next config, playout files and XMLTV
  show           print one slot and its exact item order
  status         print pool counts, current slot, next items and warnings
  validate       check config, coverage, pools, sources, timing and schema
  reset-cursor   move one show (or all shows) back to the first episode
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

PLAYOUT_VERSION = "https://ersatztv.org/playout/version/0.0.8"
LINEUP_VERSION = "https://ersatztv.org/lineup/version/0.0.1"
CHANNEL_VERSION = "https://ersatztv.org/channel/version/0.1.8"

ARCHIVE_CN_ROOT = "cartoonnetworkcitybumpers"
ARCHIVE_CN_ITEMS = [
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
ARCHIVE_AS = "AdultswimBumps"
SEASONAL_FOLDER_WORDS = ("easter", "halloween", "christmas", "summer")
RANDOM_POOLS = (
    "R-BOOM",
    "R-BOOM-HV",
    "R-CC",
    "R-CC-HV",
    "R-SERIOUS",
    "R-AS",
)
POOL_FALLBACKS = ("R-CC", "R-BOOM")
DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
MIN_EPISODE_HEIGHT = 480
LOW_QUALITY_EPISODE_RE = re.compile(
    r"(?i)(?<![0-9])(?:144|240|288|320|360|400)p(?![0-9])"
    r"|vhsrip|camrip|hdcam|telesync|hdts"
)
HOLIDAY_TAGS = ("easter", "halloween", "christmas", "thanksgiving", "valentine")
HOLIDAY_EPISODE_PATTERNS = {
    "christmas": re.compile(
        r"(?i)(?<![a-z])(?:christmas|xmas|x mas|santa|grinch|noel|jingle|"
        r"nutcracker|polar express|mistletoe|reindeer|12 days of christmas)(?![a-z])"
    ),
    "halloween": re.compile(
        r"(?i)(?<![a-z])(?:halloween|jack o lantern|trick or treat|pumpkin|"
        r"spooky spoots)(?![a-z])"
    ),
    "easter": re.compile(r"(?i)(?<![a-z])easter(?![a-z])"),
    "thanksgiving": re.compile(r"(?i)(?<![a-z])(?:thanksgiving|turkey)(?![a-z])"),
    "valentine": re.compile(r"(?i)(?<![a-z])valentines?(?![a-z])"),
}
HOLIDAY_EPISODE_EXCLUDE_KEYS = {
    "easter": {"space_ghost_coast_to_coast:S00E17"},
    "valentine": {
        "cowboy_bebop:S01E15",
        "yu_gi_oh:S04E08",
        "yu_gi_oh:S04E09",
        "yu_gi_oh:S04E10",
    },
}


@dataclass
class Paths:
    config_file: str = "/etc/cartoon-channel/channel.json"
    catalogue_file: str = "/etc/cartoon-channel/catalogue.csv"
    blocklist_file: str = "/etc/cartoon-channel/music-blocklist.json"
    state_dir: str = "/var/lib/cartoon-channel"
    db: str = "/var/lib/cartoon-channel/scheduler.sqlite3"
    next_dir: str = "/var/lib/cartoon-channel/next"
    cloud_dir: str = "/var/lib/cartoon-channel/cloud"
    torbox_link: str = "/media/torbox"
    torbox_host: str = "/mnt/torbox"
    music_dir: str = "/media/Videos/Music Videos"
    other_dir: str = "/media/Videos/Other Videos"
    source_root: str = "/media/.cartoon-src"
    cn_dir: str = "/media/.cartoon-src/cn-city"
    cn_seasonal_dir: str = "/media/.cartoon-src/cn-city-seasonal"
    as_dir: str = "/media/.cartoon-src/as-bumps-full/AdultswimBumps"
    legacy_db: str = "/var/lib/ersatztv/ersatztv.sqlite3"
    prefix: str = ""


class PlanError(Exception):
    pass


# ---------------------------------------------------------------------------
# time helpers


def parse_iso_ms(text: str) -> int:
    if text.strip().lower() == "now":
        return int(datetime.now(timezone.utc).timestamp() * 1000)
    raw = text.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(round(dt.timestamp() * 1000))


def now_ms() -> int:
    return int(time.time() * 1000)


def iso_utc(ms: int) -> str:
    dt = datetime.fromtimestamp(ms / 1000, timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def parse_iso_utc_ms(text: str) -> int:
    return parse_iso_ms(text)


def local_dt(ms: int, tz: ZoneInfo) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz)


def rfc3339_local(ms: int, tz: ZoneInfo) -> str:
    dt = local_dt(ms, tz)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}" + dt.strftime("%z")[:3] + ":" + dt.strftime("%z")[3:]


def compact_local(ms: int, tz: ZoneInfo) -> str:
    dt = local_dt(ms, tz)
    return dt.strftime("%Y%m%dT%H%M%S") + f".{ms % 1000:03d}000" + dt.strftime("%z")


def xmltv_local(ms: int, tz: ZoneInfo) -> str:
    dt = local_dt(ms, tz)
    return dt.strftime("%Y%m%d%H%M%S") + " " + dt.strftime("%z")


def local_boundary_ms(day: date, hm: str, tz: ZoneInfo) -> int:
    if hm == "24:00":
        day = day + timedelta(days=1)
        hm = "00:00"
    hour, minute = (int(part) for part in hm.split(":"))
    dt = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
    return int(round(dt.timestamp() * 1000))


def local_date_of(ms: int, tz: ZoneInfo) -> date:
    return local_dt(ms, tz).date()


def category_for_local(dt: datetime) -> str:
    p = dt.hour * 60 + dt.minute
    if p >= 20 * 60:
        return "Adult Swim"
    if dt.weekday() in (4, 5, 6) and 18 * 60 <= p < 20 * 60:
        return "Toonami"
    return "CN"


# ---------------------------------------------------------------------------
# normalization and matching


def norm_tokens(text: str) -> str:
    lowered = unicodedata.normalize("NFKD", (text or "").lower())
    stripped = "".join(ch for ch in lowered if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9]+", "_", stripped).strip("_")
    return cleaned


def slug(text: str) -> str:
    return norm_tokens(text)


def folder_name(show: str, year: int | str) -> str:
    result = show.replace(":", " -").replace("?", "").replace("/", "-")
    if re.search(r"\(\d{4}\)", result):
        return result
    return f"{result} ({year})"


def parse_timespan_ms(text: str | None) -> int | None:
    if not text:
        return None
    raw = str(text).strip()
    days = 0
    if "." in raw and raw.split(".")[0].isdigit() and ":" in raw.split(".", 1)[1]:
        day_part, raw = raw.split(".", 1)
        days = int(day_part)
    match = re.match(r"^(\d+):(\d+):(\d+(?:\.\d+)?)$", raw)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    total = days * 86400 + int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    return int(round(total * 1000))


def token_sequence_match(padded: str, phrase: str) -> bool:
    key = norm_tokens(phrase)
    if not key:
        return False
    return f"_{key}_" in padded


def matches_any_token(padded: str, phrases: Iterable[str]) -> bool:
    return any(token_sequence_match(padded, phrase) for phrase in phrases)


def compiled_patterns(config: dict[str, Any]) -> list[re.Pattern[str]]:
    raw = config.get("schedule_reject_patterns")
    if raw is None:
        raw = [
            "new[_ -]?episode", "new[_ -]?ep", "new[_ -]?series", "premiere",
            "tonight", "this[_ -]?week", "next[_ -]?week", "weeknight",
            "monday|tuesday|wednesday|thursday|friday|saturday|sunday",
            "schedule", "timeslot", "_at_[0-9]", "[0-9](am|pm)",
            "january|february|march|april|may|june|july|august|september|october|november|december",
            "date", "countdown", "days[_ -]?until", "marathon", "daily",
        ]
    return [re.compile(p, re.IGNORECASE) for p in raw]


def matches_schedule_filter(text: str, patterns: list[re.Pattern[str]]) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def thanksgiving_day(year: int) -> date:
    first = date(year, 11, 1)
    return first + timedelta(days=(3 - first.weekday()) % 7 + 21)


def holiday_for_day(local_day: date) -> str | None:
    if local_day == easter_sunday(local_day.year):
        return "easter"
    if local_day.month == 10 and local_day.day == 31:
        return "halloween"
    if local_day.month == 12 and local_day.day in (24, 25):
        return "christmas"
    if local_day == thanksgiving_day(local_day.year):
        return "thanksgiving"
    if local_day.month == 2 and local_day.day == 14:
        return "valentine"
    return None


HOLIDAY_MUSIC_FOLDER = "Cartoon Channel Holiday Lofi"
HOLIDAY_MUSIC_ALIASES = {
    "christmas": "christmas",
    "xmas": "christmas",
    "halloween": "halloween",
    "easter": "easter",
    "thanksgiving": "thanksgiving",
    "valentine": "valentine",
    "valentines": "valentine",
}


def music_holiday_for_relpath(rel: str | None) -> str | None:
    parts = (rel or "").replace("\\", "/").strip("/").split("/")
    if len(parts) < 2:
        return None
    if parts[0].casefold() != HOLIDAY_MUSIC_FOLDER.casefold():
        return None
    return HOLIDAY_MUSIC_ALIASES.get(parts[1].strip().casefold())


def _holiday_text(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower())


def episode_holiday_tags(paths: Paths, episode: dict[str, Any]) -> list[str]:
    host_path = episode.get("host_path") or ""
    target = resolve_symlink_for_host(paths, host_path) if host_path else ""
    text = _holiday_text(
        " ".join(
            [
                os.path.basename(target),
                str(episode.get("title") or ""),
                os.path.basename(host_path),
            ]
        )
    )
    key = str(episode.get("episode_key") or "")
    tags = []
    for holiday in HOLIDAY_TAGS:
        if key in HOLIDAY_EPISODE_EXCLUDE_KEYS.get(holiday, set()):
            continue
        if HOLIDAY_EPISODE_PATTERNS[holiday].search(text):
            tags.append(holiday)
    return tags


def season_active(season: str | None, local_day: date) -> bool:
    if not season:
        return True
    name = season.lower()
    if name == "easter":
        easter = easter_sunday(local_day.year)
        return easter - timedelta(days=7) <= local_day <= easter + timedelta(days=1)
    if name == "halloween":
        return local_day.month == 10
    if name == "christmas":
        return (local_day.month == 12 and local_day.day >= 1) or (
            local_day.month == 1 and local_day.day <= 6
        )
    if name == "summer":
        return (local_day.month == 6) or (
            local_day.month == 7
        ) or (local_day.month == 8) or (
            local_day.month == 9 and local_day.day <= 15
        )
    return True


def cn_season_from_path(rel: str) -> str | None:
    low = rel.lower()
    if "easter" in low:
        return "easter"
    if "christmas" in low or "xmas" in low:
        return "christmas"
    if "halloween" in low or "jack_o_lantern" in low or "jack-o-lantern" in low or "jack o lantern" in low:
        return "halloween"
    if "summer" in low:
        return "summer"
    return None


# ---------------------------------------------------------------------------
# database


SCHEMA = """
CREATE TABLE IF NOT EXISTS shows(
  show_key TEXT PRIMARY KEY,
  display_name TEXT,
  folder TEXT,
  cursor_season INTEGER,
  cursor_episode INTEGER,
  cursor_path TEXT
);
CREATE TABLE IF NOT EXISTS episodes(
  show_key TEXT,
  season INTEGER,
  episode INTEGER,
  episode_key TEXT,
  title TEXT,
  host_path TEXT,
  container_path TEXT,
  duration_ms INTEGER,
  size INTEGER,
  mtime INTEGER,
  video_stream_index INTEGER,
  audio_stream_index INTEGER,
  PRIMARY KEY(show_key, season, episode, episode_key)
);
CREATE TABLE IF NOT EXISTS assets(
  kind TEXT,
  category TEXT,
  show_key TEXT,
  pool TEXT,
  source TEXT,
  host_path TEXT,
  container_path TEXT,
  duration_ms INTEGER,
  sha256 TEXT,
  season TEXT,
  title TEXT,
  video_stream_index INTEGER,
  audio_stream_index INTEGER,
  PRIMARY KEY(host_path)
);
CREATE TABLE IF NOT EXISTS slots(
  slot_id TEXT PRIMARY KEY,
  generation TEXT,
  window_id TEXT,
  spec_index INTEGER,
  slot_start_utc TEXT,
  slot_end_utc TEXT,
  category TEXT,
  show_key TEXT,
  episode_keys_json TEXT
);
CREATE TABLE IF NOT EXISTS items(
  id TEXT PRIMARY KEY,
  slot_id TEXT,
  sequence INTEGER,
  kind TEXT,
  source_path TEXT,
  start_utc TEXT,
  finish_utc TEXT,
  duration_ms INTEGER,
  show_key TEXT,
  episode_key TEXT
);
CREATE TABLE IF NOT EXISTS recent(
  kind TEXT,
  pool TEXT,
  value TEXT,
  chosen_at TEXT
);
CREATE TABLE IF NOT EXISTS meta(
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS probe_cache(
  host_path TEXT PRIMARY KEY,
  kind TEXT,
  size INTEGER,
  mtime INTEGER
);
"""


def connect_db(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    asset_cols = {row["name"] for row in conn.execute("PRAGMA table_info(assets)")}
    if "title" not in asset_cols:
        conn.execute("ALTER TABLE assets ADD COLUMN title TEXT")
    for column in ("video_stream_index", "audio_stream_index"):
        if column not in asset_cols:
            conn.execute(f"ALTER TABLE assets ADD COLUMN {column} INTEGER")
    episode_cols = {row["name"] for row in conn.execute("PRAGMA table_info(episodes)")}
    for column in ("video_stream_index", "audio_stream_index"):
        if column not in episode_cols:
            conn.execute(f"ALTER TABLE episodes ADD COLUMN {column} INTEGER")
    return conn


def load_meta(conn: sqlite3.Connection) -> dict[str, str]:
    return {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")}


def set_meta(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def load_catalogue(paths: Paths) -> list[dict[str, Any]]:
    with open(paths.catalogue_file, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = []
        for raw in reader:
            show = (raw.get("show") or "").strip()
            if not show:
                continue
            year_text = (raw.get("year") or "").strip()
            rows.append(
                {
                    "show": show,
                    "year": int(year_text) if year_text.isdigit() else "",
                    "role": (raw.get("role") or "").strip(),
                    "row": raw,
                }
            )
    return rows


def load_config(paths: Paths) -> dict[str, Any]:
    with open(paths.config_file, encoding="utf-8") as handle:
        return json.load(handle)


def load_blocklist(paths: Paths) -> list[str]:
    with open(paths.blocklist_file, encoding="utf-8") as handle:
        data = json.load(handle)
    return [str(item).lower() for item in data]


# ---------------------------------------------------------------------------
# configuration validation


def validate_config_shape(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if config.get("version") != 1:
        errors.append(f"channel config version must be 1, got {config.get('version')!r}")
    for key in (
        "timezone", "horizon_days", "target_slot_ms", "min_slot_ms",
        "min_wbrb_ms", "bumper_min_ms", "bumper_max_ms", "days",
    ):
        if key not in config:
            errors.append(f"channel config missing {key}")
    if errors:
        return errors
    if config["bumper_min_ms"] < 0 or config["bumper_max_ms"] < config["bumper_min_ms"]:
        errors.append("bumper min/max bounds are invalid")
    if config["min_slot_ms"] < config["min_wbrb_ms"]:
        errors.append("min_slot_ms must be at least min_wbrb_ms")
    days = config["days"]
    for day in DAY_KEYS:
        if day not in days:
            errors.append(f"channel config missing day {day}")
            continue
        windows = days[day]
        if not windows:
            errors.append(f"{day}: no windows")
            continue
        prev_end = "00:00"
        for index, window in enumerate(windows):
            start = window.get("start")
            end = window.get("end")
            if start != prev_end:
                errors.append(f"{day} window {index}: gap or overlap at {start!r} (expected {prev_end!r})")
            if start is None or end is None or not re.match(r"^\d{2}:\d{2}$", start) or not (
                end == "24:00" or re.match(r"^\d{2}:\d{2}$", end)
            ):
                errors.append(f"{day} window {index}: bad start/end {start!r}/{end!r}")
                prev_end = end or ""
                continue
            if _hm(end) <= _hm(start):
                errors.append(f"{day} window {index}: end {end} is not after start {start}")
            category = window.get("category")
            if category not in ("CN", "Toonami", "Adult Swim"):
                errors.append(f"{day} window {index}: bad category {category!r}")
            expected = expected_category_for_hm(DAY_KEYS.index(day), _hm(start))
            if category != expected:
                errors.append(
                    f"{day} window {index} {start}-{end}: category {category!r} != fixed rule {expected!r}"
                )
            # check the whole interval against the fixed clock rule (no minute crossing a category boundary)
            for minute in range(_hm(start), _hm(end)):
                exp = expected_category_for_hm(DAY_KEYS.index(day), minute)
                if exp != category:
                    errors.append(
                        f"{day} window {index} {start}-{end}: crosses fixed boundary at minute {minute}"
                    )
                    break
            has_fill = "fill_pool" in window
            has_slots = "slots" in window
            if has_fill == has_slots:
                errors.append(f"{day} window {index}: must have exactly one of fill_pool or slots")
            if has_fill:
                pool = window["fill_pool"]
                if pool not in RANDOM_POOLS:
                    errors.append(f"{day} window {index}: fill_pool {pool!r} is not a random pool")
            if "fallback_pool" in window and window["fallback_pool"] not in RANDOM_POOLS:
                errors.append(f"{day} window {index}: bad fallback_pool {window['fallback_pool']!r}")
            if has_slots:
                entries = window.get("slots")
                if not isinstance(entries, list) or not entries:
                    errors.append(f"{day} window {index}: slots must be a non-empty list")
                else:
                    for entry in entries:
                        if not isinstance(entry, dict):
                            errors.append(f"{day} window {index}: slot entry is not an object")
                            continue
                        if "pool" in entry:
                            if entry["pool"] not in RANDOM_POOLS:
                                errors.append(f"{day} window {index}: bad slot pool {entry['pool']!r}")
                            if "show" in entry:
                                errors.append(f"{day} window {index}: slot has both show and pool")
                        elif "show" not in entry:
                            errors.append(f"{day} window {index}: slot needs show or pool")
            prev_end = end
        if prev_end != "24:00":
            errors.append(f"{day}: last window ends at {prev_end}, expected 24:00")
    holiday_movies = config.get("holiday_movies") or {}
    if not isinstance(holiday_movies, dict):
        errors.append("holiday_movies must be an object")
    else:
        for holiday, entries in holiday_movies.items():
            if holiday not in HOLIDAY_TAGS:
                errors.append(f"holiday_movies has unknown holiday {holiday!r}")
                continue
            if not isinstance(entries, list):
                errors.append(f"holiday_movies.{holiday} must be a list")
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    errors.append(f"holiday_movies.{holiday} entry must be an object")
                    continue
                path = str(entry.get("path") or "")
                if not path.startswith("/media/torbox/"):
                    errors.append(f"holiday_movies.{holiday} path must be under /media/torbox/: {path!r}")
                if not str(entry.get("title") or "").strip():
                    errors.append(f"holiday_movies.{holiday} entry needs a title")
    return errors


def _hm(hm: str) -> int:
    if hm == "24:00":
        return 24 * 60
    hour, minute = hm.split(":")
    return int(hour) * 60 + int(minute)


def expected_category_for_hm(weekday: int, minute_of_day: int) -> str:
    if minute_of_day >= 20 * 60:
        return "Adult Swim"
    if weekday in (4, 5, 6) and 18 * 60 <= minute_of_day < 20 * 60:
        return "Toonami"
    return "CN"


# ---------------------------------------------------------------------------
# source path mapping


def cloud_host_path(paths: Paths, container_path: str) -> str:
    rel = container_path[len("/media/cloud/"):]
    return os.path.join(paths.cloud_dir, rel)


def container_to_host(paths: Paths, container_path: str) -> str:
    if container_path.startswith("/media/cloud/"):
        return cloud_host_path(paths, container_path)
    if container_path.startswith("/media/library/Music Videos/"):
        rel = container_path[len("/media/library/Music Videos/"):]
        return os.path.join(paths.music_dir, rel)
    if container_path.startswith("/media/library/Other Videos/"):
        rel = container_path[len("/media/library/Other Videos/"):]
        return os.path.join(paths.other_dir, rel)
    if container_path.startswith("/media/library/"):
        rel = container_path[len("/media/library/"):]
        library_root = os.path.dirname(paths.music_dir)
        return os.path.join(library_root, rel)
    if container_path.startswith("/media/bumpers/"):
        rel = container_path[len("/media/bumpers/"):]
        return os.path.join(paths.source_root, rel)
    if container_path.startswith("/media/torbox/"):
        rel = container_path[len("/media/torbox/"):]
        return os.path.join(paths.torbox_host, rel)
    return container_path


def resolve_symlink_for_host(paths: Paths, host_path: str) -> str:
    if not os.path.islink(host_path):
        return host_path
    target = os.readlink(host_path)
    if not os.path.isabs(target):
        target = os.path.join(os.path.dirname(host_path), target)
    if target == paths.torbox_link or target.startswith(paths.torbox_link + os.sep):
        target = paths.torbox_host + target[len(paths.torbox_link):]
    return target


def host_path_exists(paths: Paths, host_path: str, is_cloud: bool = False) -> bool:
    if is_cloud or host_path.startswith(paths.cloud_dir.rstrip("/") + os.sep):
        resolved = resolve_symlink_for_host(paths, host_path)
        return os.path.exists(resolved)
    return os.path.exists(host_path)


EPISODE_CHECK_TTL_MS = 24 * 60 * 60 * 1000


def check_cloud_targets_batch(paths: Paths, host_paths: Iterable[str], jobs: int = 32) -> dict[str, bool]:
    """Check cloud symlink targets in parallel, one directory listing per target dir."""
    wanted = sorted(set(host_paths))
    result: dict[str, bool] = {}
    groups: dict[str, dict[str, list[str]]] = {}
    for hp in wanted:
        if not os.path.lexists(hp):
            result[hp] = False
            continue
        resolved = resolve_symlink_for_host(paths, hp)
        parent = os.path.dirname(resolved) or "."
        groups.setdefault(parent, {}).setdefault(os.path.basename(resolved), []).append(hp)
    if groups:
        def list_dir(parent: str) -> tuple[str, set[str]]:
            try:
                return parent, set(os.listdir(parent))
            except OSError:
                return parent, set()

        with ThreadPoolExecutor(max_workers=min(jobs, max(1, len(groups)))) as pool:
            listings = dict(pool.map(list_dir, list(groups.keys())))
        for parent, bases in groups.items():
            names = listings.get(parent, set())
            for base, hps in bases.items():
                ok = base in names
                for hp in hps:
                    result[hp] = ok
    return result


def check_source_paths(
    paths: Paths,
    conn: sqlite3.Connection,
    source_paths: Iterable[str],
    now: int,
    jobs: int = 32,
) -> dict[str, bool]:
    wanted = sorted(set(source_paths))
    result: dict[str, bool] = {}
    pending: set[str] = set()
    host_to_sources: dict[str, list[str]] = {}
    cache: dict[str, tuple[int, int]] = {}
    try:
        for row in conn.execute("SELECT host_path, size, mtime FROM probe_cache WHERE kind='episode_check'"):
            cache[row["host_path"]] = (int(row["size"]), int(row["mtime"]))
    except sqlite3.Error:
        cache = {}
    cloud_prefix = paths.cloud_dir.rstrip("/") + os.sep
    for source_path in wanted:
        host = container_to_host(paths, source_path)
        is_cloud = source_path.startswith("/media/cloud/") or host.startswith(cloud_prefix)
        if not is_cloud:
            result[source_path] = os.path.exists(host)
            continue
        if not os.path.lexists(host):
            result[source_path] = False
            continue
        cached = cache.get(host)
        if cached and 0 <= now - cached[1] < EPISODE_CHECK_TTL_MS:
            result[source_path] = bool(cached[0])
            continue
        pending.add(host)
        host_to_sources.setdefault(host, []).append(source_path)
        result[source_path] = True
    if pending:
        checked = check_cloud_targets_batch(paths, pending, jobs=jobs)
        _ensure_probe_cache(conn)
        for hp, ok in checked.items():
            _save_probe_cache(conn, hp, "episode_check", 1 if ok else 0, now)
        conn.commit()
        for hp, ok in checked.items():
            for source_path in host_to_sources.get(hp, []):
                result[source_path] = ok
    return result


# ---------------------------------------------------------------------------
# media probing


def low_quality_media_path(path: str | None) -> bool:
    return bool(LOW_QUALITY_EPISODE_RE.search(path or ""))


def probe_media(path: str) -> dict[str, Any] | None:
    try:
        proc = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries",
                "format=duration:stream=index,codec_type,codec_name,duration,width,height:stream_tags=language,title",
                "-of", "json", path,
            ],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    try:
        payload = json.loads(proc.stdout or "{}")
    except ValueError:
        return None
    streams = payload.get("streams") or []
    videos = [s for s in streams if s.get("codec_type") == "video"]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    has_video = bool(videos)
    has_audio = bool(audios)
    english_audio = [
        s for s in audios
        if str((s.get("tags") or {}).get("language") or "").lower() in ("eng", "en")
    ]
    selected_audio = english_audio[0] if english_audio else (audios[0] if audios else None)
    video_stream_index = videos[0].get("index") if videos else None
    audio_stream_index = selected_audio.get("index") if selected_audio else None
    duration = None
    fmt = payload.get("format") or {}
    if fmt.get("duration") not in (None, "N/A"):
        try:
            duration = float(fmt["duration"])
        except (TypeError, ValueError):
            duration = None
    if duration is None:
        candidates = []
        for stream in streams:
            value = stream.get("duration")
            if value not in (None, "N/A"):
                try:
                    candidates.append(float(value))
                except (TypeError, ValueError):
                    pass
        if candidates:
            duration = max(candidates)
    if duration is None or duration <= 0:
        return None
    width = max((int(s.get("width") or 0) for s in videos), default=0)
    height = max((int(s.get("height") or 0) for s in videos), default=0)
    return {
        "has_video": has_video,
        "has_audio": has_audio,
        "duration_ms": int(round(duration * 1000)),
        "width": width,
        "height": height,
        "video_stream_index": video_stream_index,
        "audio_stream_index": audio_stream_index,
    }


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# archive fetching


def _http_get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def _download_file(url: str, destination: str, expected_size: int | None = None) -> bool:
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    if os.path.exists(destination):
        if expected_size is None or os.path.getsize(destination) == expected_size:
            return False
    temp = destination + ".part"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120) as response, open(temp, "wb") as handle:
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            handle.write(chunk)
    os.replace(temp, destination)
    return True


def _archive_metadata(item: str) -> list[dict[str, Any]]:
    payload = json.loads(_http_get(f"https://archive.org/metadata/{item}"))
    return payload.get("files", [])


def _archive_length(entry: dict[str, Any]) -> float | None:
    value = entry.get("length")
    if value in (None, "", "N/A"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _metadata_video_entries(item: str, extensions: tuple[str, ...]) -> list[dict[str, Any]]:
    files = []
    for entry in _archive_metadata(item):
        name = str(entry.get("name") or "")
        if not name or "/" in name:
            continue
        low = name.lower()
        if not low.endswith(extensions):
            continue
        if low.endswith(".ia.mp4"):
            continue
        files.append(entry)
    return files


def fetch_assets(paths: Paths) -> int:
    jobs = 12

    def metadata_pool(items: list[str]) -> dict[str, list[dict[str, Any]]]:
        result: dict[str, list[dict[str, Any]]] = {}
        with ThreadPoolExecutor(max_workers=min(jobs, max(1, len(items)))) as pool:
            for item, entries in zip(items, pool.map(_archive_metadata, items)):
                result[item] = entries
        return result

    item_ids = [ARCHIVE_CN_ROOT, ARCHIVE_AS] + ARCHIVE_CN_ITEMS
    metadata_cache = metadata_pool(item_ids)

    def video_entries(item: str, extensions: tuple[str, ...]) -> list[dict[str, Any]]:
        files = []
        for entry in metadata_cache.get(item, []):
            name = str(entry.get("name") or "")
            if not name or "/" in name:
                continue
            low = name.lower()
            if not low.endswith(extensions):
                continue
            if low.endswith(".ia.mp4"):
                continue
            files.append(entry)
        return files

    tasks: list[tuple[str, str, int | None, str]] = []
    root_target = os.path.join(paths.cn_dir, ARCHIVE_CN_ROOT)
    for entry in video_entries(ARCHIVE_CN_ROOT, (".mp4",)):
        name = str(entry["name"])
        if "compilation" in name.lower():
            continue
        length = _archive_length(entry)
        if length is not None and not (3.0 <= length <= 30.0):
            continue
        size_text = entry.get("size")
        size = int(size_text) if str(size_text).isdigit() else None
        url = f"https://archive.org/download/{ARCHIVE_CN_ROOT}/{urllib.parse.quote(name)}"
        tasks.append((url, os.path.join(root_target, os.path.basename(name)), size, f"cn-root {name}"))
    for item in ARCHIVE_CN_ITEMS:
        seasonal = any(word in item.lower() for word in SEASONAL_FOLDER_WORDS)
        folder = "cn-city-seasonal" if seasonal else "cn-city"
        target = os.path.join(paths.source_root, folder, item.replace("cn-city-bumpers-", ""))
        for entry in video_entries(item, (".mp4",)):
            name = str(entry["name"])
            if "compilation" in name.lower():
                continue
            length = _archive_length(entry)
            if length is not None and not (3.0 <= length <= 30.0):
                continue
            size_text = entry.get("size")
            size = int(size_text) if str(size_text).isdigit() else None
            url = f"https://archive.org/download/{item}/{urllib.parse.quote(name)}"
            tasks.append((url, os.path.join(target, os.path.basename(name)), size, f"cn-item {item}/{name}"))
    for entry in video_entries(ARCHIVE_AS, (".mp4", ".webm")):
        name = str(entry["name"])
        if name.lower().startswith(".") or name.startswith("__"):
            continue
        size_text = entry.get("size")
        size = int(size_text) if str(size_text).isdigit() else None
        target = os.path.join(paths.as_dir, os.path.basename(name))
        if os.path.exists(target) and (size is None or os.path.getsize(target) == size):
            continue
        url = f"https://archive.org/download/{ARCHIVE_AS}/{urllib.parse.quote(name)}"
        tasks.append((url, target, size, f"as {name}"))

    def download(task: tuple[str, str, int | None, str]) -> tuple[str, bool, str | None]:
        url, target, size, label = task
        try:
            changed = _download_file(url, target, size)
            return label, changed, None
        except Exception as exc:
            return label, False, str(exc)

    total = 0
    failures = 0
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for label, changed, error in pool.map(download, tasks):
            if changed:
                total += 1
                print(f"downloaded {label}", flush=True)
            if error:
                failures += 1
                print(f"failed {label}: {error}", flush=True)
    print(f"downloaded {total} new file(s), {failures} failure(s)")
    if failures:
        raise PlanError(f"fetch-assets failed for {failures} file(s)")
    return total


# ---------------------------------------------------------------------------
# index


def _iter_files(root: str) -> Iterable[str]:
    if not os.path.isdir(root):
        return
    for base, _dirs, names in os.walk(root):
        for name in names:
            yield os.path.join(base, name)


def _bumper_container_path(paths: Paths, host_path: str) -> str:
    rel = os.path.relpath(host_path, paths.source_root)
    return "/media/bumpers/" + rel.replace(os.sep, "/")


def _show_key_for_catalogue(paths: Paths, row: dict[str, Any]) -> str:
    return slug(row["show"])


def _load_alias_table(config: dict[str, Any]) -> list[dict[str, Any]]:
    entries = []
    for show_name, spec in (config.get("show_aliases") or {}).items():
        aliases = [show_name] + list(spec.get("aliases") or [])
        aliases_norm = []
        for alias in aliases:
            key = norm_tokens(str(alias))
            if key and key not in aliases_norm:
                aliases_norm.append(key)
        rejects = [norm_tokens(str(item)) for item in (spec.get("reject") or []) if norm_tokens(str(item))]
        entries.append({"show": show_name, "show_key": slug(show_name), "aliases": aliases_norm, "rejects": rejects})
    return entries


def _classify_bumper(
    paths: Paths,
    config: dict[str, Any],
    patterns: list[re.Pattern[str]],
    alias_entries: list[dict[str, Any]],
    role_by_show_key: dict[str, str],
    host_path: str,
    duration_ms: int,
    has_video: bool,
    has_audio: bool,
) -> dict[str, Any]:
    """Return the classification fields for one bumper, or rejection information."""
    if not has_video or not has_audio:
        return {"rejected": "no_stream"}
    if duration_ms < config["bumper_min_ms"] or duration_ms > config["bumper_max_ms"]:
        return {"rejected": "duration"}
    is_cn = host_path.startswith(paths.cn_dir.rstrip("/") + os.sep) or host_path.startswith(
        paths.cn_seasonal_dir.rstrip("/") + os.sep
    )
    if is_cn:
        rel = os.path.relpath(host_path, paths.source_root)
        low = os.path.basename(host_path).lower()
        if low.endswith(".ia.mp4") or "compilation" in low:
            return {"rejected": "cn_skip"}
        if matches_schedule_filter(rel, patterns):
            return {"rejected": "schedule_filter"}
        season = cn_season_from_path(rel)
        return {
            "rejected": None,
            "category": "CN",
            "show_key": None,
            "pool": "generic",
            "source": "cn-city-seasonal" if season else "cn-city",
            "season": season,
        }
    # Toonami and Adult Swim archive.
    rel = os.path.relpath(host_path, paths.as_dir)
    if matches_schedule_filter(rel, patterns):
        return {"rejected": "schedule_filter"}
    padded = f"_{norm_tokens(rel)}_"
    seasonal_reject = config.get("seasonal_reject_tokens") or [
        "holiday", "christmas", "halloween", "easter", "summer", "new"
    ]
    if matches_any_token(padded, seasonal_reject):
        return {"rejected": "seasonal_filter"}
    # Reject tokens guard spin-offs, adaptations and archives. Any match rejects
    # the card outright so FMA Brotherhood, Naruto Shippuden and similar files
    # cannot fall through into a generic pool.
    all_rejects = [token for entry in alias_entries for token in entry["rejects"]]
    if matches_any_token(padded, all_rejects):
        return {"rejected": "show_reject"}
    matched = []
    for entry in alias_entries:
        if any(token_sequence_match(padded, alias) for alias in entry["aliases"]):
            matched.append(entry)
    unique_keys = sorted({entry["show_key"] for entry in matched})
    if len(unique_keys) > 1:
        names = sorted({entry["show"] for entry in matched})
        return {"rejected": "multiple_shows", "matches": names}
    if unique_keys:
        entry = matched[0]
        show_key = entry["show_key"]
        role = role_by_show_key.get(show_key, "")
        category = "Toonami" if role == "R-TOONAMI" else "Adult Swim"
        if "_to_ads_" in padded:
            pool = "close"
        else:
            tokens = set(norm_tokens(rel).split("_"))
            if tokens & {"intro", "now", "next", "back", "return"}:
                pool = "open"
            else:
                pool = "open,close,between"
        return {
            "rejected": None,
            "category": category,
            "show_key": show_key,
            "pool": pool,
            "source": "adultswim",
            "season": None,
        }
    category = "Toonami" if "_toonami_" in padded else "Adult Swim"
    return {
        "rejected": None,
        "category": category,
        "show_key": None,
        "pool": "generic",
        "source": "adultswim",
        "season": None,
    }





def _rejected_asset(
    kind: str,
    host_path: str,
    reason: str,
    duration_ms: int,
    container_path: str | None = None,
    sha: str | None = None,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "category": "rejected",
        "show_key": None,
        "pool": "rejected",
        "source": f"rejected:{reason}",
        "host_path": host_path,
        "container_path": container_path or host_path,
        "duration_ms": duration_ms,
        "sha256": sha,
        "season": None,
        "title": None,
    }


def _index_clean(paths: Paths, jobs: int = 6) -> dict[str, Any]:
    config = load_config(paths)
    patterns = compiled_patterns(config)
    catalogue = load_catalogue(paths)
    alias_entries = _load_alias_table(config)
    role_by_show_key = {_show_key_for_catalogue(paths, row): row["role"] for row in catalogue}
    folder_by_show_key = {
        _show_key_for_catalogue(paths, row): folder_name(row["show"], row["year"]) for row in catalogue
    }
    show_by_key = {_show_key_for_catalogue(paths, row): row["show"] for row in catalogue}
    conn = connect_db(paths.db)
    _ensure_probe_cache(conn)
    cache = _load_probe_cache(conn)
    legacy_present = os.path.exists(paths.legacy_db)
    report: dict[str, Any] = {"multi_show": [], "missing": [], "rejected": {}, "low_quality": []}
    current_cache: dict[str, dict[str, Any]] = {}

    # Upsert shows, preserving cursor columns.
    for show_key, display_name in sorted(show_by_key.items()):
        folder = folder_by_show_key[show_key]
        conn.execute(
            """INSERT INTO shows(show_key, display_name, folder) VALUES(?, ?, ?)
               ON CONFLICT(show_key) DO UPDATE SET display_name = excluded.display_name, folder = excluded.folder""",
            (show_key, display_name, folder),
        )

    existing_episodes = {row["host_path"]: dict(row) for row in conn.execute("SELECT * FROM episodes")}
    episode_candidates: dict[str, dict[str, Any]] = {}
    for show_key, folder in sorted(folder_by_show_key.items()):
        show_dir = os.path.join(paths.cloud_dir, folder)
        if not os.path.isdir(show_dir):
            continue
        for season_dir in sorted(os.listdir(show_dir)):
            season_path = os.path.join(show_dir, season_dir)
            if not os.path.isdir(season_path):
                continue
            season_match = re.match(r"Season\s+(\d+)", season_dir, re.I)
            if not season_match:
                continue
            for name in sorted(os.listdir(season_path)):
                if name.startswith("."):
                    continue
                full = os.path.join(season_path, name)
                if not (os.path.islink(full) or os.path.isfile(full)):
                    continue
                ep_match = re.search(r"S(\d+)E(\d+)", name, re.I)
                if not ep_match:
                    continue
                season = int(ep_match.group(1))
                episode = int(ep_match.group(2))
                episode_key = f"{show_key}:S{season:02d}E{episode:02d}"
                target = resolve_symlink_for_host(paths, full)
                if low_quality_media_path(target):
                    report["low_quality"].append(f"{full} -> {target}")
                    continue
                rel = os.path.relpath(full, paths.cloud_dir)
                container = "/media/cloud/" + rel.replace(os.sep, "/")
                try:
                    link_stat = os.lstat(full)
                    size, mtime = link_stat.st_size, int(link_stat.st_mtime)
                except OSError:
                    size, mtime = 0, 0
                episode_candidates[full] = {
                    "show_key": show_key,
                    "season": season,
                    "episode": episode,
                    "episode_key": episode_key,
                    "title": os.path.splitext(name)[0],
                    "host_path": full,
                    "container_path": container,
                    "size": size,
                    "mtime": mtime,
                }

    episode_rows: list[dict[str, Any]] = []
    episode_tasks: list[dict[str, Any]] = []
    for full, cand in sorted(episode_candidates.items()):
        old = existing_episodes.get(full)
        if old and old["size"] == cand["size"] and old["mtime"] == cand["mtime"] and old["duration_ms"]:
            row = dict(cand)
            row["duration_ms"] = old["duration_ms"]
            row["title"] = old["title"] or cand["title"]
            row["video_stream_index"] = old.get("video_stream_index")
            row["audio_stream_index"] = old.get("audio_stream_index")
            episode_rows.append(row)
        else:
            episode_tasks.append(cand)

    def probe_episode(cand: dict[str, Any]) -> dict[str, Any] | None:
        resolved = resolve_symlink_for_host(paths, cand["host_path"])
        info = probe_media(resolved)
        if not info or not info["has_video"]:
            return None
        height = info.get("height") or 0
        if height and height < MIN_EPISODE_HEIGHT:
            return None
        row = dict(cand)
        row["duration_ms"] = info["duration_ms"]
        row["video_stream_index"] = info.get("video_stream_index")
        row["audio_stream_index"] = info.get("audio_stream_index")
        return row

    if episode_tasks:
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
            results = list(pool.map(probe_episode, episode_tasks))
        for task, result in zip(episode_tasks, results):
            if result is None:
                report["missing"].append(f"unplayable episode: {task['host_path']}")
            else:
                episode_rows.append(result)

    conn.execute("DELETE FROM episodes")
    for row in sorted(episode_rows, key=lambda r: (r["show_key"], r["season"], r["episode"], r["container_path"])):
        conn.execute(
            """INSERT OR IGNORE INTO episodes(show_key, season, episode, episode_key, title, host_path,
                                                container_path, duration_ms, size, mtime,
                                                video_stream_index, audio_stream_index)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                row["show_key"], row["season"], row["episode"], row["episode_key"],
                row["title"], row["host_path"], row["container_path"],
                row["duration_ms"], row["size"], row["mtime"],
                row.get("video_stream_index"), row.get("audio_stream_index"),
            ),
        )
    known_folders = set(folder_by_show_key.values())
    if os.path.isdir(paths.cloud_dir):
        for entry in sorted(os.listdir(paths.cloud_dir)):
            if entry not in known_folders and os.path.isdir(os.path.join(paths.cloud_dir, entry)):
                report["missing"].append(f"uncatalogued cloud folder: {entry}")

    existing_assets = {row["host_path"]: dict(row) for row in conn.execute("SELECT * FROM assets")}
    asset_rows: list[dict[str, Any]] = []

    # Music library.
    blocklist = load_blocklist(paths)
    music_probe_tasks: list[dict[str, Any]] = []
    if os.path.isdir(paths.music_dir):
        for full in sorted(_iter_files(paths.music_dir)):
            rel = os.path.relpath(full, paths.music_dir).replace(os.sep, "/")
            music_holiday = music_holiday_for_relpath(rel)
            if any(term in rel.lower() for term in blocklist):
                continue
            if os.path.splitext(full)[1].lower() in (".jpg", ".jpeg", ".png", ".nfo", ".txt", ".json", ".srt", ".db"):
                continue
            try:
                st = os.stat(full)
                size, mtime = st.st_size, int(st.st_mtime)
            except OSError:
                continue
            container = "/media/library/Music Videos/" + rel
            current_cache[full] = {"kind": "music", "size": size, "mtime": mtime}
            old = existing_assets.get(full)
            cached = cache.get(full)
            if (
                old and old["kind"] == "music" and cached and cached["kind"] == "music"
                and cached["size"] == size and cached["mtime"] == mtime
            ):
                if old["source"] == "rejected:no_video":
                    asset_rows.append(_rejected_asset("music", full, "no_video", old["duration_ms"], container))
                else:
                    asset_rows.append(
                        {
                            "kind": "music",
                            "category": "all",
                            "show_key": None,
                            "pool": "all",
                            "source": "music",
                            "host_path": full,
                            "container_path": container,
                            "duration_ms": old["duration_ms"],
                            "sha256": old.get("sha256"),
                            "season": music_holiday,
                        }
                    )
            else:
                music_probe_tasks.append(
                    {
                        "full": full,
                        "container": container,
                        "size": size,
                        "mtime": mtime,
                        "season": music_holiday,
                    }
                )

    def probe_music_entry(task: dict[str, Any]) -> dict[str, Any]:
        info = probe_media(task["full"])
        if not info or not info["has_video"]:
            return _rejected_asset(
                "music", task["full"], "no_video", info["duration_ms"] if info else 0, task["container"]
            )
        return {
            "kind": "music",
            "category": "all",
            "show_key": None,
            "pool": "all",
            "source": "music",
            "host_path": task["full"],
            "container_path": task["container"],
            "duration_ms": info["duration_ms"],
            "sha256": None,
            "season": task.get("season"),
        }

    if music_probe_tasks:
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
            asset_rows.extend(pool.map(probe_music_entry, music_probe_tasks))

    # Offair placeholders.
    offair_paths = [
        os.path.join(paths.other_dir, "cartoon-channel", "offair", f"offair-music-{i:02d}.mp4")
        for i in range(1, 6)
    ]
    offair_count = 0
    for offair_path in offair_paths:
        if not os.path.exists(offair_path):
            report["missing"].append(f"missing placeholder: {offair_path}")
            continue
        rel = os.path.relpath(offair_path, paths.other_dir).replace(os.sep, "/")
        container = "/media/library/Other Videos/" + rel
        try:
            st = os.stat(offair_path)
            current_cache[offair_path] = {"kind": "offair", "size": st.st_size, "mtime": int(st.st_mtime)}
        except OSError:
            continue
        old = existing_assets.get(offair_path)
        if old and old["kind"] == "offair" and old["duration_ms"]:
            duration = old["duration_ms"]
        else:
            info = probe_media(offair_path)
            if not info:
                report["missing"].append(f"unplayable placeholder: {offair_path}")
                continue
            duration = info["duration_ms"]
        offair_count += 1
        asset_rows.append(
            {
                "kind": "offair",
                "category": "all",
                "show_key": None,
                "pool": "all",
                "source": "offair",
                "host_path": offair_path,
                "container_path": container,
                "duration_ms": duration,
                "sha256": None,
                "season": None,
            }
        )

    # Curated holiday movies and short seasonal features (TorBox mount).
    holiday_movie_count = 0
    for holiday, entries in sorted((config.get("holiday_movies") or {}).items()):
        for entry in entries or []:
            container = str(entry.get("path") or "")
            title = str(entry.get("title") or "").strip() or os.path.splitext(
                os.path.basename(container)
            )[0]
            host = container_to_host(paths, container)
            if not container or not os.path.exists(host):
                report["missing"].append(f"missing holiday movie: {container}")
                continue
            try:
                st = os.stat(host)
                size, mtime = st.st_size, int(st.st_mtime)
            except OSError:
                report["missing"].append(f"unreadable holiday movie: {container}")
                continue
            current_cache[host] = {"kind": "movie", "size": size, "mtime": mtime}
            old = existing_assets.get(host)
            cached = cache.get(host)
            video_stream_index = None
            audio_stream_index = None
            if (
                old and old["kind"] == "movie" and old.get("duration_ms")
                and old.get("audio_stream_index") is not None
                and cached and cached["kind"] == "movie"
                and cached["size"] == size and cached["mtime"] == mtime
            ):
                duration = old["duration_ms"]
                video_stream_index = old.get("video_stream_index")
                audio_stream_index = old.get("audio_stream_index")
            else:
                info = probe_media(host)
                if not info or not info["has_video"]:
                    report["missing"].append(f"unplayable holiday movie: {container}")
                    continue
                duration = info["duration_ms"]
                video_stream_index = info.get("video_stream_index")
                audio_stream_index = info.get("audio_stream_index")
            holiday_movie_count += 1
            asset_rows.append(
                {
                    "kind": "movie",
                    "category": "CN",
                    "show_key": None,
                    "pool": holiday,
                    "source": "torbox-movie",
                    "host_path": host,
                    "container_path": container,
                    "duration_ms": duration,
                    "sha256": None,
                    "season": holiday,
                    "title": title,
                    "video_stream_index": video_stream_index,
                    "audio_stream_index": audio_stream_index,
                }
            )

    # Bumpers.
    bumper_files: dict[str, str] = {}
    for root, label in (
        (paths.cn_dir, "cn-city"),
        (paths.cn_seasonal_dir, "cn-city-seasonal"),
        (paths.as_dir, "adultswim"),
    ):
        if not os.path.isdir(root):
            continue
        for full in _iter_files(root):
            base = os.path.basename(full)
            low = base.lower()
            if not low.endswith((".mp4", ".webm", ".mkv", ".mov")):
                continue
            if low.endswith(".ia.mp4") or base.startswith(".") or base.startswith("__"):
                continue
            if label.startswith("cn-") and "compilation" in low:
                continue
            bumper_files[full] = label

    bumper_probe_tasks: list[dict[str, Any]] = []

    def accept_bumper_fields(full: str, fields: dict[str, Any], duration: int, sha: str | None) -> dict[str, Any]:
        if fields["category"] == "CN" and not sha:
            try:
                sha = sha256_file(full)
            except OSError:
                sha = None
        return {
            "kind": "bumper",
            "category": fields["category"],
            "show_key": fields["show_key"],
            "pool": fields["pool"],
            "source": fields["source"],
            "host_path": full,
            "container_path": _bumper_container_path(paths, full),
            "duration_ms": duration,
            "sha256": sha,
            "season": fields["season"],
        }

    def handle_rejection(full: str, info: dict[str, Any] | None, kind_fields: dict[str, Any], duration: int, container: str) -> dict[str, Any]:
        reason = kind_fields.get("rejected") or "unknown"
        if reason == "multiple_shows":
            report["multi_show"].append({"path": full, "matches": kind_fields.get("matches", [])})
        report["rejected"][reason] = report["rejected"].get(reason, 0) + 1
        return _rejected_asset("bumper", full, reason, duration, container)

    for full, label in sorted(bumper_files.items()):
        try:
            st = os.stat(full)
            size, mtime = st.st_size, int(st.st_mtime)
        except OSError:
            continue
        container = _bumper_container_path(paths, full)
        current_cache[full] = {"kind": "bumper", "size": size, "mtime": mtime}
        old = existing_assets.get(full)
        cached = cache.get(full)
        if (
            old and old["kind"] == "bumper" and cached and cached["kind"] == "bumper"
            and cached["size"] == size and cached["mtime"] == mtime and old["duration_ms"] is not None
        ):
            if old["source"] == "rejected:no_stream":
                report["rejected"]["no_stream"] = report["rejected"].get("no_stream", 0) + 1
                asset_rows.append(_rejected_asset("bumper", full, "no_stream", 0, container))
                continue
            duration = old["duration_ms"]
            fields = _classify_bumper(
                paths, config, patterns, alias_entries, role_by_show_key,
                full, duration, True, True,
            )
            if fields["rejected"] is not None:
                asset_rows.append(handle_rejection(full, None, fields, duration, container))
            else:
                old_sha = old.get("sha256") if old["source"] in ("cn-city", "cn-city-seasonal", "adultswim") else None
                asset_rows.append(accept_bumper_fields(full, fields, duration, old_sha))
        else:
            bumper_probe_tasks.append({"full": full, "container": container, "size": size, "mtime": mtime})

    def probe_bumper_entry(task: dict[str, Any]) -> dict[str, Any]:
        info = probe_media(task["full"])
        if info is None:
            fields = {"rejected": "no_stream"}
            return handle_rejection(task["full"], None, fields, 0, task["container"])
        fields = _classify_bumper(
            paths, config, patterns, alias_entries, role_by_show_key,
            task["full"], info["duration_ms"], info["has_video"], info["has_audio"],
        )
        if fields["rejected"] is not None:
            return handle_rejection(task["full"], info, fields, info["duration_ms"], task["container"])
        return accept_bumper_fields(task["full"], fields, info["duration_ms"], None)

    if bumper_probe_tasks:
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
            asset_rows.extend(pool.map(probe_bumper_entry, bumper_probe_tasks))

    # Deduplicate CN bumpers by SHA-256.
    seen_cn: set[str] = set()
    deduped_rows: list[dict[str, Any]] = []
    for entry in sorted(asset_rows, key=lambda e: (e["kind"], e["host_path"])):
        if entry["kind"] == "bumper" and entry["category"] == "CN" and entry.get("sha256"):
            digest = entry["sha256"]
            if digest in seen_cn:
                report["rejected"]["duplicate"] = report["rejected"].get("duplicate", 0) + 1
                deduped_rows.append(
                    _rejected_asset(
                        "bumper", entry["host_path"], "duplicate", entry["duration_ms"],
                        entry["container_path"], digest,
                    )
                )
                continue
            seen_cn.add(digest)
        deduped_rows.append(entry)
    asset_rows = deduped_rows

    conn.execute("DELETE FROM assets")
    for entry in asset_rows:
        conn.execute(
            """INSERT OR REPLACE INTO assets(kind, category, show_key, pool, source, host_path,
                                               container_path, duration_ms, sha256, season, title,
                                               video_stream_index, audio_stream_index)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                entry["kind"], entry["category"], entry.get("show_key"), entry["pool"],
                entry["source"], entry["host_path"], entry.get("container_path"),
                entry.get("duration_ms"), entry.get("sha256"), entry.get("season"),
                entry.get("title"), entry.get("video_stream_index"), entry.get("audio_stream_index"),
            ),
        )
    conn.execute("DELETE FROM probe_cache WHERE kind IN ('music','bumper','offair','movie')")
    for host_path, meta in sorted(current_cache.items()):
        _save_probe_cache(conn, host_path, meta["kind"], meta["size"], meta["mtime"])
    conn.commit()

    report["legacy_bootstrap"] = legacy_present
    report["shows"] = len(show_by_key)
    report["episodes"] = len(episode_rows)
    report["music"] = sum(1 for e in asset_rows if e["kind"] == "music" and e["category"] != "rejected")
    report["offair"] = offair_count
    report["bumpers"] = sum(1 for e in asset_rows if e["kind"] == "bumper" and e["category"] != "rejected")
    report["movies"] = holiday_movie_count
    report["warnings"] = [m for m in report["missing"] if isinstance(m, str)]
    conn.close()
    print(json.dumps(report, indent=2, sort_keys=True))
    for item in report["multi_show"]:
        print(f"multi-show rejected: {item['path']} -> {', '.join(item['matches'])}")
    if offair_count < 5:
        print(f"WARNING: placeholder pool has {offair_count} of 5 files", file=sys.stderr)
    return report


def index(paths: Paths, jobs: int = 6) -> dict[str, Any]:
    return _index_clean(paths, jobs=jobs)


# The index function above keeps music source as "music" and does not have a
# size/mtime cache in the legacy schema. A small helper table makes incremental
# probing real without changing the required user-visible tables.
PROBE_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS probe_cache(
  host_path TEXT PRIMARY KEY,
  kind TEXT,
  size INTEGER,
  mtime INTEGER
);
"""


def _ensure_probe_cache(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS probe_cache(
             host_path TEXT PRIMARY KEY, kind TEXT, size INTEGER, mtime INTEGER)"""
    )


def _load_probe_cache(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    _ensure_probe_cache(conn)
    return {row["host_path"]: dict(row) for row in conn.execute("SELECT * FROM probe_cache")}


def _save_probe_cache(conn: sqlite3.Connection, host_path: str, kind: str, size: int, mtime: int) -> None:
    conn.execute(
        """INSERT INTO probe_cache(host_path, kind, size, mtime) VALUES(?, ?, ?, ?)
           ON CONFLICT(host_path) DO UPDATE SET kind = excluded.kind, size = excluded.size, mtime = excluded.mtime""",
        (host_path, kind, size, mtime),
    )


# ---------------------------------------------------------------------------
# legacy import


def import_legacy(paths: Paths, legacy_db: str | None = None) -> dict[str, Any]:
    legacy_path = legacy_db or paths.legacy_db
    if not os.path.exists(legacy_path):
        raise PlanError(f"legacy database not found: {legacy_path}")
    config = load_config(paths)
    catalogue = load_catalogue(paths)
    show_by_key = {_show_key_for_catalogue(paths, row): row["show"] for row in catalogue}
    folder_by_show_key = {
        _show_key_for_catalogue(paths, row): folder_name(row["show"], row["year"]) for row in catalogue
    }
    folder_to_show_key = {folder: key for key, folder in folder_by_show_key.items()}
    conn = connect_db(paths.db)
    for show_key, display_name in sorted(show_by_key.items()):
        conn.execute(
            """INSERT INTO shows(show_key, display_name, folder) VALUES(?, ?, ?)
               ON CONFLICT(show_key) DO UPDATE SET display_name = excluded.display_name, folder = excluded.folder""",
            (show_key, display_name, folder_by_show_key[show_key]),
        )
    legacy = sqlite3.connect(f"file:{legacy_path}?mode=ro", uri=True)
    legacy.row_factory = sqlite3.Row
    episode_rows: dict[tuple[str, int, int], dict[str, Any]] = {}
    query = """
        SELECT sm.Title AS show_title,
               se.SeasonNumber AS season_number,
               em.EpisodeNumber AS episode_number,
               em.Title AS episode_title,
               mv.Duration AS duration,
               mf.Path AS path
          FROM Episode e
          JOIN Season se ON se.Id = e.SeasonId
          JOIN Show s ON s.Id = se.ShowId
          JOIN ShowMetadata sm ON sm.ShowId = s.Id
          JOIN MediaVersion mv ON mv.EpisodeId = e.Id
          JOIN MediaFile mf ON mf.MediaVersionId = mv.Id
          LEFT JOIN EpisodeMetadata em ON em.EpisodeId = e.Id
         WHERE mf.Path LIKE '/media/cloud/%'
         GROUP BY e.Id
    """
    missing = 0
    for row in legacy.execute(query):
        container = row["path"]
        if not container or not container.startswith("/media/cloud/"):
            continue
        rel = container[len("/media/cloud/"):]
        parts = rel.split("/")
        if len(parts) < 3:
            continue
        folder = parts[0]
        show_key = folder_to_show_key.get(folder)
        if not show_key:
            continue
        filename = parts[-1]
        match = re.search(r"S(\d+)E(\d+)", filename, re.I)
        season = int(match.group(1)) if match else int(row["season_number"] or 0)
        episode = int(match.group(2)) if match else int(row["episode_number"] or 0)
        if season <= 0 or episode <= 0:
            continue
        episode_key = f"{show_key}:S{season:02d}E{episode:02d}"
        duration_ms = parse_timespan_ms(row["duration"])
        if not duration_ms:
            continue
        host_path = os.path.join(paths.cloud_dir, rel)
        if not os.path.lexists(host_path):
            missing += 1
            continue
        try:
            st = os.lstat(host_path)
            size, mtime = st.st_size, int(st.st_mtime)
        except OSError:
            size, mtime = 0, 0
        title = row["episode_title"] or os.path.splitext(filename)[0]
        episode_rows[(show_key, season, episode)] = {
            "show_key": show_key,
            "season": season,
            "episode": episode,
            "episode_key": episode_key,
            "title": title,
            "host_path": host_path,
            "container_path": container,
            "duration_ms": duration_ms,
            "size": size,
            "mtime": mtime,
        }
    for row in episode_rows.values():
        conn.execute(
            """INSERT OR REPLACE INTO episodes(show_key, season, episode, episode_key, title, host_path,
                                                container_path, duration_ms, size, mtime)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                row["show_key"], row["season"], row["episode"], row["episode_key"],
                row["title"], row["host_path"], row["container_path"],
                row["duration_ms"], row["size"], row["mtime"],
            ),
        )
    # Cursors from the last past legacy episode per show.
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    cursor_rows = legacy.execute(
        """
        SELECT COALESCE(sm.Title, '') AS show_title,
               se.SeasonNumber AS season_number,
               em.EpisodeNumber AS episode_number,
               mf.Path AS path,
               pi.Start AS start
          FROM PlayoutItem pi
          JOIN MediaVersion mv ON mv.Id = pi.MediaItemId
          JOIN Episode e ON e.Id = mv.EpisodeId
          JOIN Season se ON se.Id = e.SeasonId
          JOIN Show s ON s.Id = se.ShowId
          JOIN ShowMetadata sm ON sm.ShowId = s.Id
          JOIN MediaFile mf ON mf.MediaVersionId = mv.Id
          LEFT JOIN EpisodeMetadata em ON em.EpisodeId = e.Id
         WHERE mf.Path LIKE '/media/cloud/%'
         ORDER BY pi.Start DESC, pi.Id DESC
        """
    )
    applied_cursors = 0
    seen_shows = set()
    for row in cursor_rows:
        container = row["path"]
        rel = container[len("/media/cloud/"):] if container and container.startswith("/media/cloud/") else ""
        parts = rel.split("/")
        if len(parts) < 3:
            continue
        show_key = folder_to_show_key.get(parts[0])
        if not show_key or show_key in seen_shows:
            continue
        try:
            start_naive = datetime.fromisoformat(str(row["start"]).replace(" ", "T", 1)).replace(tzinfo=None)
        except ValueError:
            continue
        if start_naive > now_utc:
            continue
        filename = parts[-1]
        match = re.search(r"S(\d+)E(\d+)", filename, re.I)
        season = int(match.group(1)) if match else int(row["season_number"] or 0)
        episode = int(match.group(2)) if match else int(row["episode_number"] or 0)
        ep = conn.execute(
            "SELECT season, episode, container_path FROM episodes WHERE show_key=? AND season=? AND episode=? LIMIT 1",
            (show_key, season, episode),
        ).fetchone()
        if not ep:
            continue
        conn.execute(
            "UPDATE shows SET cursor_season=?, cursor_episode=?, cursor_path=? WHERE show_key=?",
            (ep["season"], ep["episode"], ep["container_path"], show_key),
        )
        seen_shows.add(show_key)
        applied_cursors += 1
    import_time = now_ms()
    set_meta(conn, "commit_watermark_ms", import_time)
    set_meta(conn, "legacy_import_at", iso_utc(import_time))
    conn.commit()
    legacy.close()
    result = {
        "episodes": len(episode_rows),
        "cursors": applied_cursors,
        "missing": missing,
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    conn.close()
    return result


# ---------------------------------------------------------------------------
# plan engine


@dataclass
class WindowInstance:
    window_id: str
    day: str
    local_date: date
    start_ms: int
    end_ms: int
    spec: dict[str, Any]

    def then(self, start_ms: int) -> "WindowInstance":
        return WindowInstance(self.window_id, self.day, self.local_date, start_ms, self.end_ms, self.spec)


class Planner:
    def __init__(self, paths: Paths, config: dict[str, Any], conn: sqlite3.Connection, now: int, seed: int):
        self.paths = paths
        self.config = config
        self.conn = conn
        self.now = now
        self.seed = seed
        self.rng = random.Random(seed)
        self.tz = ZoneInfo(config["timezone"])
        self.generation = f"{iso_utc(now)}:{seed}"
        self.warnings: list[str] = []
        self.errors: list[str] = []
        self.catalogue = load_catalogue(paths)
        self.role_by_show_key = {_show_key_for_catalogue(paths, row): row["role"] for row in self.catalogue}
        self.shows = {row["show_key"]: dict(row) for row in conn.execute("SELECT * FROM shows")}
        self.show_key_by_name: dict[str, str] = {}
        for key, row in self.shows.items():
            self.show_key_by_name[row["display_name"]] = key
            self.show_key_by_name[norm_tokens(row["display_name"])] = key
        self.episodes_by_show: dict[str, list[dict[str, Any]]] = {}
        for row in conn.execute("SELECT * FROM episodes"):
            episode = dict(row)
            episode["holiday_tags"] = episode_holiday_tags(paths, episode)
            self.episodes_by_show.setdefault(row["show_key"], []).append(episode)
        for key in self.episodes_by_show:
            self.episodes_by_show[key].sort(key=lambda e: (e["season"], e["episode"], e["container_path"]))
        self.assets = [dict(row) for row in conn.execute("SELECT * FROM assets")]
        self.generic_by_cat: dict[str, list[dict[str, Any]]] = {}
        self.show_bumpers: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.music_pool: list[dict[str, Any]] = []
        self.holiday_music_pool: dict[str, list[dict[str, Any]]] = {}
        self.offair_pool: list[dict[str, Any]] = []
        self.holiday_movie_pool: dict[str, list[dict[str, Any]]] = {}
        for asset in self.assets:
            if asset["kind"] == "music" and asset["category"] != "rejected":
                holiday = asset.get("season")
                if holiday in HOLIDAY_TAGS:
                    self.holiday_music_pool.setdefault(holiday, []).append(asset)
                else:
                    self.music_pool.append(asset)
            elif asset["kind"] == "offair" and asset["category"] != "rejected":
                self.offair_pool.append(asset)
            elif asset["kind"] == "movie" and asset["category"] != "rejected":
                holiday = asset.get("season") or asset.get("pool")
                if holiday:
                    self.holiday_movie_pool.setdefault(holiday, []).append(asset)
            elif asset["kind"] == "bumper" and asset["category"] != "rejected" and asset["pool"] != "rejected":
                if asset["show_key"]:
                    self.show_bumpers.setdefault((asset["show_key"], asset["category"]), []).append(asset)
                else:
                    self.generic_by_cat.setdefault(asset["category"], []).append(asset)
        self.music_pool.sort(key=lambda a: a["host_path"])
        for holiday in self.holiday_music_pool:
            self.holiday_music_pool[holiday].sort(key=lambda a: a["host_path"])
        self.offair_pool.sort(key=lambda a: a["host_path"])
        for holiday in self.holiday_movie_pool:
            self.holiday_movie_pool[holiday].sort(key=lambda a: (a.get("title") or a["host_path"]))
        self.holiday_episode_pools: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for show_key, episodes in self.episodes_by_show.items():
            role = self.role_by_show_key.get(show_key) or ""
            if role == "BENCH":
                continue
            part = "Adult Swim" if role == "R-AS" else "CN"
            for episode in episodes:
                for tag in episode.get("holiday_tags") or []:
                    self.holiday_episode_pools.setdefault((tag, part), []).append(episode)
        for key in self.holiday_episode_pools:
            self.holiday_episode_pools[key].sort(
                key=lambda e: (e["show_key"], e["season"], e["episode"], e["container_path"])
            )
        self.used_holiday_episodes: set[tuple[str, str]] = set()
        self.used_holiday_movies: dict[str, set[str]] = {}
        self.pool_shows: dict[str, list[str]] = {}
        for show_key, row in self.shows.items():
            role = self.role_by_show_key.get(show_key)
            episodes = self.episodes_by_show.get(show_key) or []
            if role in RANDOM_POOLS and any(not ep.get("holiday_tags") for ep in episodes):
                self.pool_shows.setdefault(role, []).append(show_key)
        for pool in self.pool_shows:
            self.pool_shows[pool].sort()
        self.recent: dict[tuple[str, str], Any] = {}
        for row in conn.execute("SELECT kind, pool, value FROM recent ORDER BY rowid"):
            value: Any = row["value"]
            if row["kind"] == "music_bag":
                try:
                    value = tuple(json.loads(value))
                except (TypeError, ValueError):
                    continue
            self.recent[(row["kind"], row["pool"])] = value
        self.exist_cache: dict[str, bool] = {}
        self.episode_check_cache: dict[str, tuple[int, int]] = {}
        for row in conn.execute("SELECT host_path, size, mtime FROM probe_cache WHERE kind='episode_check'"):
            self.episode_check_cache[row["host_path"]] = (int(row["size"]), int(row["mtime"]))
        self.pending_checks: set[str] = set()
        # cursors
        self.db_cursors: dict[str, tuple[int, int, str] | None] = {}
        for show_key, row in self.shows.items():
            if row["cursor_season"] is not None and row["cursor_episode"] is not None and row["cursor_path"]:
                self.db_cursors[show_key] = (int(row["cursor_season"]), int(row["cursor_episode"]), row["cursor_path"])
            else:
                self.db_cursors[show_key] = None
        self.working_cursors = dict(self.db_cursors)
        self.kept_slots: list[dict[str, Any]] = []
        self.new_slots: list[dict[str, Any]] = []
        self.fixed_show_names_cache: dict[str, str] = {}
        self._build_show_name_map()

    def _build_show_name_map(self) -> None:
        for key, row in self.shows.items():
            name = row["display_name"]
            self.show_key_by_name[name] = key
            self.show_key_by_name[norm_tokens(name)] = key
        # Catalogue names can resolve even when a show row is absent.
        for row in self.catalogue:
            key = _show_key_for_catalogue(self.paths, row)
            self.show_key_by_name[row["show"]] = key
            self.show_key_by_name[norm_tokens(row["show"])] = key

    def resolve_show(self, name: str | None) -> str | None:
        if not name:
            return None
        if name in self.show_key_by_name:
            return self.show_key_by_name[name]
        return self.show_key_by_name.get(norm_tokens(name))

    def episode_available(self, ep: dict[str, Any]) -> bool:
        hp = ep["host_path"]
        if hp in self.exist_cache:
            return self.exist_cache[hp]
        if not os.path.lexists(hp):
            self.exist_cache[hp] = False
            return False
        cached = self.episode_check_cache.get(hp)
        if cached and 0 <= self.now - cached[1] < EPISODE_CHECK_TTL_MS:
            ok = bool(cached[0])
            self.exist_cache[hp] = ok
            return ok
        self.pending_checks.add(hp)
        self.exist_cache[hp] = True
        return True

    def iter_available_episodes(
        self, show_key: str, cursor: tuple[int, int, str] | None
    ) -> Iterable[dict[str, Any]]:
        """Yield the playable episode sequence starting at the next cursor.

        The first episode wraps to the start of the show. Later episodes stay
        in order to the end of the series so a final short episode is played
        once, never duplicated in one slot.
        """
        seq = self.episodes_by_show.get(show_key) or []
        if not seq:
            return
        start_index = 0
        if cursor is not None:
            found = None
            for idx, ep in enumerate(seq):
                if (ep["season"], ep["episode"], ep["container_path"]) > cursor:
                    found = idx
                    break
            start_index = found if found is not None else 0
        for offset in range(len(seq)):
            idx = (start_index + offset) % len(seq)
            ep = seq[idx]
            if ep.get("holiday_tags"):
                continue
            if not self.episode_available(ep):
                continue
            yield ep
            for later in range(idx + 1, len(seq)):
                ep2 = seq[later]
                if ep2.get("holiday_tags"):
                    continue
                if self.episode_available(ep2):
                    yield ep2
            return

    def show_available(self, show_key: str, cursor: tuple[int, int, str] | None) -> bool:
        return next(iter(self.iter_available_episodes(show_key, cursor)), None) is not None

    def resolve_pool(self, requested: str) -> str:
        if self.pool_shows.get(requested):
            return requested
        for candidate in POOL_FALLBACKS:
            if self.pool_shows.get(candidate):
                self.warnings.append(f"FALLBACK_POOL: {requested} empty, using {candidate}")
                return candidate
        raise PlanError(f"pool {requested} is empty and no fallback pool is available")

    def pick_pool_show(
        self,
        requested: str,
        recent: dict[tuple[str, str], str],
        exclude_keys: set[str],
        rng: random.Random,
    ) -> tuple[str, str]:
        pool = self.resolve_pool(requested)
        options = [key for key in self.pool_shows.get(pool, []) if key not in exclude_keys]
        if not options:
            options = list(self.pool_shows.get(pool, []))
        if not options:
            raise PlanError(f"pool {pool} has no shows")
        prev = recent.get(("show", pool))
        if len(options) > 1 and prev in options:
            filtered = [key for key in options if key != prev]
            if filtered:
                options = filtered
        options.sort()
        choice = rng.choice(options)
        recent[("show", pool)] = choice
        return choice, pool

    def select_bumper(
        self,
        pool_req: str,
        show_key: str | None,
        category: str,
        local_day: date,
        recent: dict[tuple[str, str], str],
        rng: random.Random,
    ) -> dict[str, Any]:
        def eligible(asset: dict[str, Any]) -> bool:
            duration = asset["duration_ms"] or 0
            if duration < self.config["bumper_min_ms"] or duration > self.config["bumper_max_ms"]:
                return False
            if category == "CN" and asset.get("season"):
                return season_active(asset["season"], local_day)
            return True

        def pool_has(asset: dict[str, Any], wanted: str) -> bool:
            return wanted in (asset.get("pool") or "").split(",")

        candidates: list[dict[str, Any]] = []
        if show_key:
            candidates = [
                a for a in self.show_bumpers.get((show_key, category), [])
                if pool_has(a, pool_req) and eligible(a)
            ]
        if not candidates:
            candidates = [
                a for a in self.generic_by_cat.get(category, [])
                if pool_has(a, "generic") and eligible(a)
            ]
        if not candidates and category != "CN":
            candidates = [
                a for a in self.generic_by_cat.get("CN", [])
                if pool_has(a, "generic") and eligible(a)
            ]
        if not candidates:
            raise PlanError(f"no bumper available for category {category} show {show_key} pool {pool_req}")
        holiday = holiday_for_day(local_day)
        if holiday and category == "CN":
            matching = [a for a in candidates if (a.get("season") or "") == holiday]
            if matching:
                candidates = matching
            else:
                candidates = [a for a in candidates if not a.get("season")] or candidates
        candidates.sort(key=lambda a: a["host_path"])
        prev = recent.get(("bumper", category))
        if len(candidates) > 1 and prev:
            filtered = [a for a in candidates if a["host_path"] != prev]
            if filtered:
                candidates = filtered
        choice = rng.choice(candidates)
        recent[("bumper", category)] = choice["host_path"]
        return choice

    def music_pool_for_day(self, local_day: date | None) -> list[dict[str, Any]]:
        if local_day is not None:
            holiday = holiday_for_day(local_day)
            if holiday:
                pool = self.holiday_music_pool.get(holiday) or []
                if pool:
                    return pool
        return self.music_pool

    def music_bag_key(self, local_day: date | None) -> str:
        if local_day is not None:
            holiday = holiday_for_day(local_day)
            if holiday and self.holiday_music_pool.get(holiday):
                return holiday
        return "normal"

    def choose_music(
        self,
        max_duration_ms: int,
        recent: dict[tuple[str, str], Any],
        rng: random.Random,
        local_day: date | None = None,
    ) -> dict[str, Any] | None:
        pool = self.music_pool_for_day(local_day)
        if not pool:
            raise PlanError("music pool is empty")
        by_path = {m["host_path"]: m for m in pool}
        bag_key = ("music_bag", self.music_bag_key(local_day))
        raw_bag = recent.get(bag_key, ())
        if isinstance(raw_bag, str):
            try:
                raw_bag = json.loads(raw_bag)
            except ValueError:
                raw_bag = ()
        bag = list(raw_bag) if raw_bag else []
        if bag:
            bag = [path for path in bag if path in by_path]
        if not bag:
            bag = list(by_path)
            rng.shuffle(bag)
        for index, path in enumerate(bag):
            asset = by_path[path]
            if (asset["duration_ms"] or 0) <= max_duration_ms:
                bag.pop(index)
                recent[bag_key] = tuple(bag)
                recent[("music", "all")] = path
                return asset
        recent[bag_key] = tuple(bag)
        return None

    def shortest_music(
        self, recent: dict[tuple[str, str], str], local_day: date | None = None
    ) -> dict[str, Any]:
        pool = self.music_pool_for_day(local_day)
        if not pool:
            raise PlanError("music pool is empty")
        ordered = sorted(pool, key=lambda a: (a["duration_ms"] or 0, a["host_path"]))
        prev = recent.get(("music", "all"))
        if len(ordered) > 1 and prev:
            filtered = [m for m in ordered if m["host_path"] != prev]
            if filtered:
                ordered = filtered
        return ordered[0]

    def build_candidate(
        self,
        show_key: str,
        category: str,
        local_day: date,
        cursor: tuple[int, int, str] | None,
        target_len_ms: int,
        max_len_ms: int,
        recent: dict[tuple[str, str], str],
        fixed_mode: bool,
    ) -> dict[str, Any] | None:
        stream = self.iter_available_episodes(show_key, cursor)
        skipped_long: list[dict[str, Any]] = []
        first = None
        if fixed_mode:
            shortest_ms = self.shortest_music(recent, local_day)["duration_ms"] or 0
            fixed_floor = (
                2 * self.config["bumper_min_ms"]
                + shortest_ms
                + self.config["min_wbrb_ms"]
            )
            while True:
                candidate_episode = next(stream, None)
                if candidate_episode is None:
                    break
                if candidate_episode["duration_ms"] + fixed_floor > target_len_ms:
                    skipped_long.append(candidate_episode)
                    continue
                first = candidate_episode
                break
        else:
            first = next(stream, None)
        if first is None:
            if skipped_long:
                first = skipped_long[0]
            else:
                return None
        episodes = [first]
        trial_recent = dict(recent)
        bumper1 = self.select_bumper("open", show_key, category, local_day, trial_recent, self.rng)
        bumper3 = self.select_bumper("close", show_key, category, local_day, trial_recent, self.rng)
        min_wbrb = self.config["min_wbrb_ms"]
        shortest_music = self.shortest_music(trial_recent, local_day)
        min_music_ms = shortest_music["duration_ms"] or 0
        between: list[dict[str, Any]] = []
        elapsed = bumper1["duration_ms"] + bumper3["duration_ms"] + first["duration_ms"]
        # Pack consecutive episodes until the next one would no longer leave
        # room for the shortest music video and minimum WBRB. This is purely
        # duration-driven: a lone 22-minute episode fits alone; 7-minute
        # episodes pack as many as the target allows.
        while True:
            nxt = next(stream, None)
            if nxt is None:
                break
            attempt_recent = dict(trial_recent)
            between_bumper = self.select_bumper(
                "between", show_key, category, local_day, attempt_recent, self.rng
            )
            candidate_elapsed = elapsed + between_bumper["duration_ms"] + nxt["duration_ms"]
            if candidate_elapsed + min_music_ms + min_wbrb > target_len_ms:
                break
            between.append(between_bumper)
            episodes.append(nxt)
            trial_recent = attempt_recent
            elapsed = candidate_elapsed
        last = episodes[-1]
        new_cursor = (last["season"], last["episode"], last["container_path"])
        allowed = target_len_ms - elapsed - min_wbrb
        music = None
        if allowed >= 0:
            music = self.choose_music(allowed, trial_recent, self.rng, local_day)
        if music is None:
            if fixed_mode:
                music = self.shortest_music(trial_recent, local_day)
                trial_recent[("music", "all")] = music["host_path"]
            else:
                allowed2 = max_len_ms - elapsed - min_wbrb
                if allowed2 < 0:
                    return None
                music = self.choose_music(allowed2, trial_recent, self.rng, local_day)
                if music is None:
                    return None
        p_ms = elapsed + music["duration_ms"]
        if not fixed_mode and p_ms + min_wbrb > max_len_ms:
            return None
        return {
            "show_key": show_key,
            "category": category,
            "episodes": episodes,
            "new_cursor": new_cursor,
            "bumper1": bumper1,
            "between": between,
            "bumper3": bumper3,
            "music": music,
            "P_ms": p_ms,
            "recent": trial_recent,
            "local_date": local_day,
        }

    def build_episode_candidate(
        self,
        episodes: list[dict[str, Any]],
        show_key: str,
        category: str,
        local_day: date,
        target_len_ms: int,
        max_len_ms: int,
        recent: dict[tuple[str, str], str],
        *,
        fixed_mode: bool = False,
        holiday_slot: bool = False,
    ) -> dict[str, Any] | None:
        if not episodes:
            return None
        trial_recent = dict(recent)
        bumper1 = self.select_bumper("open", show_key, category, local_day, trial_recent, self.rng)
        bumper3 = self.select_bumper("close", show_key, category, local_day, trial_recent, self.rng)
        min_wbrb = self.config["min_wbrb_ms"]
        elapsed = bumper1["duration_ms"] + bumper3["duration_ms"]
        elapsed += sum(ep["duration_ms"] for ep in episodes)
        allowed = target_len_ms - elapsed - min_wbrb
        music = self.choose_music(allowed, trial_recent, self.rng, local_day) if allowed >= 0 else None
        if music is None:
            if fixed_mode:
                music = self.shortest_music(trial_recent, local_day)
                trial_recent[("music", "all")] = music["host_path"]
            else:
                allowed2 = max_len_ms - elapsed - min_wbrb
                if allowed2 < 0:
                    return None
                music = self.choose_music(allowed2, trial_recent, self.rng, local_day)
                if music is None:
                    return None
        p_ms = elapsed + music["duration_ms"]
        if not fixed_mode and p_ms + min_wbrb > max_len_ms:
            return None
        last = episodes[-1]
        return {
            "show_key": show_key,
            "category": category,
            "episodes": episodes,
            "new_cursor": (last["season"], last["episode"], last["container_path"]),
            "bumper1": bumper1,
            "between": [],
            "bumper3": bumper3,
            "music": music,
            "P_ms": p_ms,
            "recent": trial_recent,
            "local_date": local_day,
            "holiday_slot": holiday_slot,
        }

    def build_movie_candidate(
        self,
        movie: dict[str, Any],
        category: str,
        local_day: date,
        recent: dict[tuple[str, str], str],
        max_len_ms: int,
    ) -> dict[str, Any] | None:
        trial_recent = dict(recent)
        bumper1 = self.select_bumper("open", None, category, local_day, trial_recent, self.rng)
        bumper3 = self.select_bumper("close", None, category, local_day, trial_recent, self.rng)
        min_wbrb = self.config["min_wbrb_ms"]
        elapsed = bumper1["duration_ms"] + bumper3["duration_ms"] + (movie["duration_ms"] or 0)
        allowed = max_len_ms - elapsed - min_wbrb
        if allowed < 0:
            return None
        music = self.choose_music(allowed, trial_recent, self.rng, local_day)
        if music is None:
            return None
        p_ms = elapsed + music["duration_ms"]
        if p_ms + min_wbrb > max_len_ms:
            return None
        return {
            "show_key": None,
            "category": category,
            "movie": movie,
            "episodes": [],
            "new_cursor": None,
            "bumper1": bumper1,
            "between": [],
            "bumper3": bumper3,
            "music": music,
            "P_ms": p_ms,
            "recent": trial_recent,
            "local_date": local_day,
            "holiday_slot": True,
        }

    def holiday_has_movie_block(self, holiday: str) -> bool:
        movies = self.holiday_movie_pool.get(holiday) or []
        return sum(m["duration_ms"] or 0 for m in movies) >= 90 * 60 * 1000

    def holiday_is_active(self, holiday: str) -> bool:
        return bool(
            self.holiday_episode_pools.get((holiday, "CN"))
            or self.holiday_episode_pools.get((holiday, "Adult Swim"))
            or self.holiday_movie_pool.get(holiday)
        )

    def holiday_movie_candidates(self, holiday: str, local_day: date) -> list[dict[str, Any]]:
        movies = sorted(
            self.holiday_movie_pool.get(holiday) or [],
            key=lambda a: (a.get("title") or a["host_path"]),
        )
        if not movies:
            return []
        offset = local_day.toordinal() % len(movies)
        return movies[offset:] + movies[:offset]

    def build_holiday_fill_window(
        self,
        window: WindowInstance,
        eff_start: int,
        holiday: str,
        part: str,
        *,
        include_movies: bool | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        window_end = window.end_ms
        category = window.spec["category"]
        target_slot = self.config["target_slot_ms"]
        min_slot = self.config["min_slot_ms"]
        min_wbrb = self.config["min_wbrb_ms"]
        if include_movies is None:
            include_movies = part == "CN" and not self.holiday_has_movie_block(holiday)
        episodes = [
            ep for ep in self.holiday_episode_pools.get((holiday, part), [])
            if self.episode_available(ep)
        ]
        movie_candidates = (
            self.holiday_movie_candidates(holiday, window.local_date) if include_movies else []
        )
        day_key = window.local_date.isoformat()
        slots: list[dict[str, Any]] = []
        slot_start = eff_start
        spec_index = 0
        while slot_start < window_end:
            budget = window_end - slot_start
            options: list[tuple[str, dict[str, Any]]] = []
            for episode in episodes:
                if (day_key, episode["episode_key"]) in self.used_holiday_episodes:
                    continue
                options.append(("episode", episode))
            for movie in movie_candidates:
                if movie["host_path"] in self.used_holiday_movies.get(day_key, set()):
                    continue
                if not os.path.exists(movie["host_path"]):
                    continue
                options.append(("movie", movie))
            if not options:
                break
            self.rng.shuffle(options)
            accepted = None
            for kind, item in options:
                trial_recent = dict(self.recent)
                if kind == "episode":
                    candidate = self.build_episode_candidate(
                        [item], item["show_key"], category, window.local_date,
                        target_slot, budget, trial_recent, fixed_mode=False, holiday_slot=True,
                    )
                else:
                    candidate = self.build_movie_candidate(
                        item, category, window.local_date, trial_recent, budget
                    )
                if candidate is None:
                    continue
                slot_end = max(
                    slot_start + min(target_slot, budget),
                    slot_start + candidate["P_ms"] + min_wbrb,
                )
                if slot_end > window_end:
                    continue
                if window_end - slot_end < min_slot:
                    slot_end = window_end
                accepted = (kind, item, candidate, slot_end)
                break
            if accepted is None:
                break
            kind, item, candidate, slot_end = accepted
            if kind == "episode":
                self.used_holiday_episodes.add((day_key, item["episode_key"]))
            else:
                self.used_holiday_movies.setdefault(day_key, set()).add(item["host_path"])
            self.recent = candidate["recent"]
            slots.append(self.make_slot(window, spec_index, slot_start, slot_end, candidate))
            spec_index += 1
            slot_start = slot_end
        if slot_start < window_end:
            remaining = window_end - slot_start
            if slots and remaining < min_slot:
                slots[-1]["slot_end_ms"] = window_end
                return slots, window_end
            if eff_start > window.start_ms and remaining < min_slot:
                return [], slot_start
            fallback_slots, finish = self.build_fill_window(
                window,
                slot_start,
                spec_index,
                set(),
                allow_overflow=eff_start <= window.start_ms and not slots,
            )
            slots.extend(fallback_slots)
            if slots and finish < window_end:
                slots[-1]["slot_end_ms"] = window_end
                finish = window_end
            return slots, finish
        return slots, window_end

    def build_holiday_movie_window(
        self,
        window: WindowInstance,
        eff_start: int,
        holiday: str,
    ) -> tuple[list[dict[str, Any]], int]:
        window_end = window.end_ms
        category = "CN"
        target_slot = self.config["target_slot_ms"]
        min_slot = self.config["min_slot_ms"]
        min_wbrb = self.config["min_wbrb_ms"]
        movies = self.holiday_movie_candidates(holiday, window.local_date)
        day_key = window.local_date.isoformat()
        slots: list[dict[str, Any]] = []
        slot_start = eff_start
        spec_index = 0
        while slot_start < window_end:
            budget = window_end - slot_start
            chosen = None
            for movie in movies:
                if movie["host_path"] in self.used_holiday_movies.get(day_key, set()):
                    continue
                if not os.path.exists(movie["host_path"]):
                    continue
                trial_recent = dict(self.recent)
                candidate = self.build_movie_candidate(
                    movie, category, window.local_date, trial_recent, budget
                )
                if candidate is None:
                    continue
                slot_end = max(
                    slot_start + min(target_slot, budget),
                    slot_start + candidate["P_ms"] + min_wbrb,
                )
                if slot_end > window_end:
                    continue
                if window_end - slot_end < min_slot:
                    slot_end = window_end
                chosen = (movie, candidate, slot_end)
                break
            if chosen is None:
                break
            movie, candidate, slot_end = chosen
            self.used_holiday_movies.setdefault(day_key, set()).add(movie["host_path"])
            self.recent = candidate["recent"]
            slots.append(self.make_slot(window, spec_index, slot_start, slot_end, candidate))
            spec_index += 1
            slot_start = slot_end
        if slot_start < window_end:
            fallback_slots, finish = self.build_holiday_fill_window(
                window, slot_start, holiday, "CN", include_movies=False
            )
            slots.extend(fallback_slots)
            if slots and finish < window_end:
                slots[-1]["slot_end_ms"] = window_end
                finish = window_end
            return slots, finish
        return slots, window_end

    def holiday_windows(self, day_date: date, holiday: str) -> list[WindowInstance]:
        day_key = DAY_KEYS[day_date.weekday()]

        def add(start: str, end: str, category: str, spec_extra: dict[str, Any], label: str) -> None:
            spec = {"category": category, **spec_extra}
            windows.append(
                WindowInstance(
                    f"{day_date.isoformat()}:holiday:{holiday}:{label}",
                    day_key,
                    day_date,
                    local_boundary_ms(day_date, start, self.tz),
                    local_boundary_ms(day_date, end, self.tz),
                    spec,
                )
            )

        windows: list[WindowInstance] = []
        add("00:00", "06:30", "CN", {"fill_pool": "R-BOOM"}, "overnight")
        if self.holiday_has_movie_block(holiday):
            add(
                "06:30", "16:00", "CN",
                {"fill_pool": "R-CC", "holiday": holiday, "holiday_part": "CN", "holiday_fill": True},
                "day",
            )
            add(
                "16:00", "21:00", "CN",
                {"fill_pool": "R-CC", "holiday": holiday, "holiday_part": "CN", "holiday_movie": True},
                "movies",
            )
            add(
                "21:00", "24:00", "Adult Swim",
                {"fill_pool": "R-AS", "holiday": holiday, "holiday_part": "Adult Swim", "holiday_fill": True},
                "night",
            )
        else:
            add(
                "06:30", "20:00", "CN",
                {"fill_pool": "R-CC", "holiday": holiday, "holiday_part": "CN", "holiday_fill": True},
                "day",
            )
            add(
                "20:00", "24:00", "Adult Swim",
                {"fill_pool": "R-AS", "holiday": holiday, "holiday_part": "Adult Swim", "holiday_fill": True},
                "night",
            )
        return windows

    def make_slot(
        self,
        window: WindowInstance,
        spec_index: int,
        slot_start: int,
        slot_end: int,
        candidate: dict[str, Any],
    ) -> dict[str, Any]:
        slot_id = f"slot-{slot_start}"
        slot = {
            "slot_id": slot_id,
            "generation": self.generation,
            "window_id": window.window_id,
            "spec_index": spec_index,
            "slot_start_ms": slot_start,
            "slot_end_ms": slot_end,
            "category": candidate["category"],
            "show_key": candidate["show_key"],
            "episode_keys": [ep["episode_key"] for ep in candidate["episodes"]],
            "candidate": candidate,
        }
        if (
            slot_start <= self.now
            and candidate.get("show_key")
            and not candidate.get("holiday_slot")
        ):
            self.db_cursors[candidate["show_key"]] = candidate["new_cursor"]
        return slot

    def choose_fixed_toonami_show(
        self,
        entry: dict[str, Any],
        reserved_primaries: set[str],
        used_selected: set[str],
        cursor_map: dict[str, tuple[int, int, str] | None],
    ) -> str | None:
        primary = self.resolve_show(entry.get("show"))
        if primary and primary not in used_selected and self.show_available(primary, cursor_map.get(primary)):
            return primary
        backup = self.resolve_show(entry.get("fallback_show"))
        if backup and backup not in used_selected and self.show_available(backup, cursor_map.get(backup)):
            self.warnings.append(
                f"FALLBACK_SHOW: {entry.get('show')} missing, using backup {entry.get('fallback_show')}"
            )
            return backup
        for name in self.config.get("toonami_fallback_order") or []:
            key = self.resolve_show(name)
            if not key or key in reserved_primaries or key in used_selected:
                continue
            if self.show_available(key, cursor_map.get(key)):
                self.warnings.append(
                    f"FALLBACK_SHOW: {entry.get('show')} and backup missing, using ordered fallback {name}"
                )
                return key
        return None

    def build_fixed_window(
        self,
        window: WindowInstance,
        eff_start: int,
        start_index: int,
        fixed_keys: set[str],
    ) -> tuple[list[dict[str, Any]], int]:
        window_end = window.end_ms
        entries = window.spec.get("slots") or []
        if start_index >= len(entries):
            return [], window_end
        target_slot = self.config["target_slot_ms"]
        min_wbrb = self.config["min_wbrb_ms"]
        category = window.spec["category"]
        local_day = window.local_date
        is_toonami = category == "Toonami"
        reserved_primaries = set()
        if is_toonami:
            for entry in entries:
                key = self.resolve_show(entry.get("show"))
                if key:
                    reserved_primaries.add(key)
        used_selected: set[str] = set()
        selected_candidates: list[tuple[int, dict[str, Any]]] = []

        for offset, entry in enumerate(entries[start_index:]):
            spec_index = start_index + offset
            category = window.spec["category"]
            candidate = None
            chosen_show_key = None
            if "pool" in entry:
                # Random pool slot inside an ordered window (Adult Swim).
                exclude = set(fixed_keys)
                last_exc: Exception | None = None
                for _attempt in range(200):
                    trial_recent = dict(self.recent)
                    show_key, _pool = self.pick_pool_show(entry["pool"], trial_recent, exclude, self.rng)
                    if show_key in used_selected:
                        continue
                    candidate = self.build_candidate(
                        show_key, category, local_day, self.working_cursors.get(show_key),
                        target_slot, max(target_slot, window_end - eff_start),
                        trial_recent, fixed_mode=True,
                    )
                    if candidate is not None:
                        chosen_show_key = show_key
                        break
                if candidate is None:
                    raise PlanError(f"window {window.window_id}: pool slot {entry['pool']} found no show")
                self.recent = candidate["recent"]
                used_selected.add(chosen_show_key)
                self.working_cursors[chosen_show_key] = candidate["new_cursor"]
            elif is_toonami:
                show_key = self.choose_fixed_toonami_show(entry, reserved_primaries, used_selected, self.working_cursors)
                if not show_key:
                    raise PlanError(f"window {window.window_id}: no Toonami show available for {entry}")
                candidate = self.build_candidate(
                    show_key, category, local_day, self.working_cursors.get(show_key),
                    target_slot, max(target_slot, window_end - eff_start),
                    dict(self.recent), fixed_mode=True,
                )
                if candidate is None:
                    raise PlanError(f"window {window.window_id}: Toonami show {show_key} unavailable")
                self.recent = candidate["recent"]
                chosen_show_key = show_key
                used_selected.add(show_key)
                self.working_cursors[show_key] = candidate["new_cursor"]
            else:
                show_name = entry.get("show")
                show_key = self.resolve_show(show_name)
                if show_key:
                    candidate = self.build_candidate(
                        show_key, category, local_day, self.working_cursors.get(show_key),
                        target_slot, max(target_slot, window_end - eff_start),
                        dict(self.recent), fixed_mode=True,
                    )
                if candidate is None:
                    # Fixed CN / Adult Swim show missing: replace with one
                    # random slot from fallback pool.
                    fallback_pool = window.spec.get("fallback_pool") or (
                        "R-AS" if category == "Adult Swim" else "R-CC"
                    )
                    if not self.pool_shows.get(fallback_pool):
                        for alt in POOL_FALLBACKS:
                            if self.pool_shows.get(alt):
                                fallback_pool = alt
                                break
                    if not self.pool_shows.get(fallback_pool):
                        raise PlanError(f"window {window.window_id}: fixed show {show_name} missing and no fallback pool")
                    self.warnings.append(
                        f"FALLBACK: {show_name} missing in {window.window_id}, using random slot from {fallback_pool}"
                    )
                    exclude = set(fixed_keys)
                    for _attempt in range(200):
                        trial_recent = dict(self.recent)
                        chosen_key, _pool = self.pick_pool_show(fallback_pool, trial_recent, exclude, self.rng)
                        candidate = self.build_candidate(
                            chosen_key, category, local_day, self.working_cursors.get(chosen_key),
                            target_slot, max(target_slot, window_end - eff_start),
                            trial_recent, fixed_mode=True,
                        )
                        if candidate is not None:
                            show_key = chosen_key
                            chosen_show_key = chosen_key
                            break
                    if candidate is None:
                        raise PlanError(f"window {window.window_id}: fallback pool {fallback_pool} produced no slot")
                    self.recent = candidate["recent"]
                    self.working_cursors[chosen_key] = candidate["new_cursor"]
                else:
                    self.recent = candidate["recent"]
                    chosen_show_key = show_key
                    self.working_cursors[show_key] = candidate["new_cursor"]
            if chosen_show_key:
                used_selected.add(chosen_show_key)
            selected_candidates.append((spec_index, candidate))

        budget = window_end - eff_start
        required = sum(c["P_ms"] + min_wbrb for _, c in selected_candidates)
        effective_min_wbrb = min_wbrb
        if required > budget:
            # Reduce every chosen music video to the shortest eligible track.
            for _, cand in selected_candidates:
                shortest = self.shortest_music(cand["recent"], cand["local_date"])
                cand["music"] = shortest
                cand["recent"][("music", "all")] = shortest["host_path"]
                elapsed = cand["bumper1"]["duration_ms"] + cand["bumper3"]["duration_ms"]
                elapsed += sum(b["duration_ms"] for b in cand["between"])
                elapsed += sum(ep["duration_ms"] for ep in cand["episodes"])
                cand["P_ms"] = elapsed + shortest["duration_ms"]
            if selected_candidates:
                self.recent[("music", "all")] = selected_candidates[-1][1]["recent"].get(("music", "all"), self.recent.get(("music", "all"), ""))
            required = sum(c["P_ms"] + effective_min_wbrb for _, c in selected_candidates)
            if required > budget:
                effective_min_wbrb = 1000
                required = sum(c["P_ms"] + effective_min_wbrb for _, c in selected_candidates)

        slots: list[dict[str, Any]] = []
        if required <= budget:
            slot_start = eff_start
            for idx, (spec_index, cand) in enumerate(selected_candidates):
                min_len = cand["P_ms"] + effective_min_wbrb
                if idx == len(selected_candidates) - 1:
                    slot_end = window_end
                else:
                    rem_min = sum(c["P_ms"] + effective_min_wbrb for _, c in selected_candidates[idx + 1:])
                    available_end = window_end - rem_min
                    desired = max(slot_start + target_slot, slot_start + min_len)
                    slot_end = min(desired, available_end)
                    if slot_end < slot_start + min_len:
                        slot_end = slot_start + min_len
                if slot_end > window_end:
                    slot_end = window_end
                slots.append(self.make_slot(window, spec_index, slot_start, slot_end, cand))
                slot_start = slot_end
            return slots, window_end
        # Minimum still exceeds the window: keep every episode in order and
        # overflow the window end. The next window start shifts by the deficit.
        slot_start = eff_start
        for spec_index, cand in selected_candidates:
            slot_end = slot_start + cand["P_ms"] + 1000
            slots.append(self.make_slot(window, spec_index, slot_start, slot_end, cand))
            slot_start = slot_end
        real_finish = slot_start
        self.warnings.append(
            f"WINDOW_OVERFLOW: {window.window_id} overran {iso_utc(window_end)} by {real_finish - window_end}ms"
        )
        return slots, real_finish

    def build_fill_window(
        self,
        window: WindowInstance,
        eff_start: int,
        base_spec_index: int,
        fixed_keys: set[str],
        *,
        allow_overflow: bool = True,
    ) -> tuple[list[dict[str, Any]], int]:
        window_end = window.end_ms
        category = window.spec["category"]
        local_day = window.local_date
        pool = window.spec["fill_pool"]
        target_slot = self.config["target_slot_ms"]
        min_slot = self.config["min_slot_ms"]
        min_wbrb = self.config["min_wbrb_ms"]
        slots: list[dict[str, Any]] = []
        slot_start = eff_start
        spec_index = base_spec_index
        if self.recent is not None:
            pass
        while slot_start < window_end:
            budget = window_end - slot_start
            if budget <= 0:
                break
            max_attempts = max(100, 20 * max(1, len(self.pool_shows.get(self.resolve_pool(pool), []))))
            accepted = None
            accepted_show = None
            accepted_recent = None
            for _attempt in range(max_attempts):
                trial_recent = dict(self.recent)
                try:
                    show_key, _pool = self.pick_pool_show(pool, trial_recent, fixed_keys, self.rng)
                except PlanError:
                    raise
                cand = self.build_candidate(
                    show_key, category, local_day, self.working_cursors.get(show_key),
                    min(target_slot, budget), budget, trial_recent, fixed_mode=False,
                )
                if cand is None:
                    continue
                if cand["P_ms"] + min_wbrb > budget:
                    continue
                slot_end = max(slot_start + min(target_slot, budget), slot_start + cand["P_ms"] + min_wbrb)
                if slot_end > window_end:
                    continue
                accepted = cand
                accepted_show = show_key
                accepted_recent = cand["recent"]
                break
            if accepted is None:
                if slots:
                    # Extend the prior slot's WBRB to the window end.
                    slots[-1]["slot_end_ms"] = window_end
                    return slots, window_end
                if not allow_overflow:
                    return [], slot_start
                # No prior slot: emit one slot and report WINDOW_OVERFLOW.
                trial_recent = dict(self.recent)
                show_key, _pool = self.pick_pool_show(pool, trial_recent, fixed_keys, self.rng)
                cand = self.build_candidate(
                    show_key, category, local_day, self.working_cursors.get(show_key),
                    target_slot, 10**12, trial_recent, fixed_mode=True,
                )
                if cand is None:
                    raise PlanError(f"window {window.window_id}: cannot build a slot from pool {pool}")
                slot_end = slot_start + cand["P_ms"] + min_wbrb
                self.warnings.append(
                    f"WINDOW_OVERFLOW: {window.window_id} overran {iso_utc(window_end)} by {slot_end - window_end}ms"
                )
                slot = self.make_slot(window, spec_index, slot_start, slot_end, cand)
                slots.append(slot)
                self.working_cursors[show_key] = cand["new_cursor"]
                self.recent = cand["recent"]
                return slots, slot_end
            # Accept candidate.
            self.recent = accepted_recent
            self.working_cursors[accepted_show] = accepted["new_cursor"]
            slot_end = max(slot_start + min(target_slot, budget), slot_start + accepted["P_ms"] + min_wbrb)
            remaining_after = window_end - slot_end
            if remaining_after < min_slot:
                slot_end = window_end
            slot = self.make_slot(window, spec_index, slot_start, slot_end, accepted)
            slots.append(slot)
            spec_index += 1
            slot_start = slot_end
        return slots, window_end

    def build_windows(self, new_start: int, horizon_end: int, last_kept: dict[str, Any] | None, covers_now: bool) -> int:
        today_local = local_date_of(self.now, self.tz)
        dates = [today_local + timedelta(days=i) for i in range(self.config["horizon_days"])]
        windows: list[WindowInstance] = []
        for day_date in dates:
            holiday = holiday_for_day(day_date)
            if holiday and self.holiday_is_active(holiday):
                windows.extend(self.holiday_windows(day_date, holiday))
                continue
            day_key = DAY_KEYS[day_date.weekday()]
            specs = self.config["days"][day_key]
            for w_index, spec in enumerate(specs):
                start_ms = local_boundary_ms(day_date, spec["start"], self.tz)
                end_ms = local_boundary_ms(day_date, spec["end"], self.tz)
                window_id = f"{day_date.isoformat()}:{day_key}:{w_index}:{spec['start']}-{spec['end']}:{spec['category']}"
                windows.append(WindowInstance(window_id, day_key, day_date, start_ms, end_ms, spec))
        timeline = new_start
        first_window = True
        for window in windows:
            if window.end_ms <= timeline:
                continue
            eff_start = max(window.start_ms, timeline)
            if eff_start >= window.end_ms:
                timeline = max(timeline, window.end_ms)
                continue
            spec = window.spec
            fixed_keys: set[str] = set()
            if "slots" in spec:
                for entry in spec["slots"]:
                    if "show" in entry:
                        key = self.resolve_show(entry["show"])
                        if key:
                            fixed_keys.add(key)
            if spec.get("holiday_movie"):
                slots, real_finish = self.build_holiday_movie_window(
                    window, eff_start, spec["holiday"]
                )
                self.new_slots.extend(slots)
                timeline = real_finish
            elif spec.get("holiday_fill"):
                slots, real_finish = self.build_holiday_fill_window(
                    window, eff_start, spec["holiday"], spec["holiday_part"]
                )
                self.new_slots.extend(slots)
                timeline = real_finish
            elif "fill_pool" in spec:
                base_index = 0
                if last_kept and covers_now and last_kept.get("window_id") == window.window_id:
                    base_index = (last_kept.get("spec_index") or 0) + 1
                slots, real_finish = self.build_fill_window(window, eff_start, base_index, fixed_keys)
                self.new_slots.extend(slots)
                timeline = real_finish
            else:
                start_index = 0
                if last_kept and covers_now and last_kept.get("window_id") == window.window_id:
                    start_index = (last_kept.get("spec_index") or 0) + 1
                elif last_kept and covers_now:
                    start_index = 0
                elif first_window and new_start > window.start_ms and eff_start == new_start and not (
                    last_kept and covers_now
                ):
                    nominal = (new_start - window.start_ms) // self.config["target_slot_ms"]
                    start_index = max(0, min(len(spec["slots"]) - 1, int(nominal)))
                elif eff_start > window.start_ms:
                    start_index = 0
                slots, real_finish = self.build_fixed_window(window, eff_start, start_index, fixed_keys)
                self.new_slots.extend(slots)
                timeline = real_finish
            first_window = False
            if timeline >= horizon_end and window.end_ms >= horizon_end:
                break
        return timeline

    def load_kept_and_apply_watermark(
        self, keep_future: bool
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None, bool, bool]:
        rows = [dict(row) for row in self.conn.execute("SELECT * FROM slots ORDER BY slot_start_utc")]
        committed: list[dict[str, Any]] = []
        future: list[dict[str, Any]] = []
        for row in rows:
            start_ms = parse_iso_utc_ms(row["slot_start_utc"])
            end_ms = parse_iso_utc_ms(row["slot_end_utc"])
            row["slot_start_ms"] = start_ms
            row["slot_end_ms"] = end_ms
            if start_ms <= self.now:
                committed.append(row)
            elif keep_future:
                future.append(row)
        kept = committed + future
        meta = load_meta(self.conn)
        watermark_text = meta.get("commit_watermark_ms")
        watermark = int(watermark_text) if watermark_text is not None else None
        for slot in committed:
            if watermark is not None and slot["slot_start_ms"] <= watermark:
                continue
            show_key = slot.get("show_key")
            if not show_key:
                continue
            try:
                keys = json.loads(slot.get("episode_keys_json") or "[]")
            except ValueError:
                keys = []
            for ep_key in reversed(keys):
                found = None
                for ep in self.episodes_by_show.get(show_key, []):
                    if ep["episode_key"] == ep_key:
                        found = ep
                        break
                if found:
                    self.db_cursors[show_key] = (
                        found["season"], found["episode"], found["container_path"]
                    )
                    break
        self.working_cursors = dict(self.db_cursors)
        # Future slots already exist in the database. Continue new horizon
        # slots after their last episode for each show without marking those
        # episodes committed yet.
        for slot in future:
            show_key = slot.get("show_key")
            if not show_key:
                continue
            try:
                keys = json.loads(slot.get("episode_keys_json") or "[]")
            except ValueError:
                keys = []
            for ep_key in reversed(keys):
                found = None
                for ep in self.episodes_by_show.get(show_key, []):
                    if ep["episode_key"] == ep_key:
                        found = ep
                        break
                if found:
                    self.working_cursors[show_key] = (
                        found["season"], found["episode"], found["container_path"]
                    )
                    break
        self.kept_slots = kept
        last_kept = kept[-1] if kept else None
        covers_now = bool(committed and committed[-1]["slot_end_ms"] > self.now)
        return kept, last_kept, covers_now, bool(future)

    def slot_items(self, slot: dict[str, Any]) -> list[dict[str, Any]]:
        cand = slot["candidate"]
        slot_start = slot["slot_start_ms"]
        slot_end = slot["slot_end_ms"]
        entries: list[tuple[str, dict[str, Any] | None, int, str | None, str | None]] = []
        entries.append(("bumper", cand["bumper1"], cand["bumper1"]["duration_ms"], None, None))
        if cand.get("movie"):
            movie = cand["movie"]
            entries.append(("movie", movie, movie["duration_ms"], None, None))
        else:
            for idx, ep in enumerate(cand["episodes"]):
                if idx > 0:
                    bumper = cand["between"][idx - 1]
                    entries.append(("bumper", bumper, bumper["duration_ms"], None, None))
                entries.append(("episode", ep, ep["duration_ms"], ep["show_key"], ep["episode_key"]))
        entries.append(("bumper", cand["bumper3"], cand["bumper3"]["duration_ms"], None, None))
        entries.append(("music", cand["music"], cand["music"]["duration_ms"], None, None))
        t = slot_start
        items = []
        seq = 0
        for kind, source, duration, show_key, episode_key in entries:
            if kind == "episode":
                path = source["container_path"]
            else:
                path = source["container_path"]
            items.append(
                {
                    "id": f"{slot['slot_id']}-{seq}",
                    "slot_id": slot["slot_id"],
                    "sequence": seq,
                    "kind": kind,
                    "source_path": path,
                    "start_ms": t,
                    "finish_ms": t + duration,
                    "duration_ms": duration,
                    "show_key": show_key,
                    "episode_key": episode_key,
                }
            )
            t += duration
            seq += 1
        bed = self.choose_offair()
        residual = slot_end - t
        if residual <= 0:
            raise PlanError(f"slot {slot['slot_id']} has no room for WBRB (residual {residual}ms)")
        bed_duration = bed["duration_ms"] or 600000
        remaining = residual
        while remaining > 0:
            chunk = min(bed_duration, remaining)
            items.append(
                {
                    "id": f"{slot['slot_id']}-{seq}",
                    "slot_id": slot["slot_id"],
                    "sequence": seq,
                    "kind": "wbrb",
                    "source_path": bed["container_path"],
                    "start_ms": t,
                    "finish_ms": t + chunk,
                    "duration_ms": chunk,
                    "show_key": None,
                    "episode_key": None,
                }
            )
            t += chunk
            remaining -= chunk
            seq += 1
        if t != slot_end:
            raise PlanError(f"slot {slot['slot_id']} items finish {t}, expected {slot_end}")
        return items

    def choose_offair(self) -> dict[str, Any]:
        if not self.offair_pool:
            raise PlanError("placeholder (offair) pool is empty")
        return self.rng.choice(self.offair_pool)


def build_playout_files(
    paths: Paths,
    config: dict[str, Any],
    conn: sqlite3.Connection,
    now: int,
) -> list[str]:
    tz = ZoneInfo(config["timezone"])
    slots = [dict(row) for row in conn.execute("SELECT * FROM slots ORDER BY slot_start_utc")]
    items = [dict(row) for row in conn.execute("SELECT * FROM items ORDER BY start_utc, sequence")]
    for slot in slots:
        slot["start_ms"] = parse_iso_utc_ms(slot["slot_start_utc"])
        slot["end_ms"] = parse_iso_utc_ms(slot["slot_end_utc"])
    for item in items:
        item["start_ms"] = parse_iso_utc_ms(item["start_utc"])
        item["finish_ms"] = parse_iso_utc_ms(item["finish_utc"])
    episode_tracks = {
        (row["show_key"], row["episode_key"]): (
            row["video_stream_index"], row["audio_stream_index"]
        )
        for row in conn.execute(
            "SELECT show_key, episode_key, video_stream_index, audio_stream_index FROM episodes"
        )
    }
    movie_tracks = {
        row["container_path"]: (row["video_stream_index"], row["audio_stream_index"])
        for row in conn.execute(
            "SELECT container_path, video_stream_index, audio_stream_index FROM assets WHERE kind='movie'"
        )
    }
    playout_dir = os.path.join(paths.next_dir, "playout")
    os.makedirs(playout_dir, exist_ok=True)
    today_local = local_date_of(now, tz)
    desired: dict[str, str] = {}
    written: list[str] = []
    for i in range(int(config["horizon_days"])):
        day = today_local + timedelta(days=i)
        day_start = local_boundary_ms(day, "00:00", tz)
        day_end = local_boundary_ms(day + timedelta(days=1), "00:00", tz)
        filename = f"{compact_local(day_start, tz)}_{compact_local(day_end, tz)}.json"
        day_items = [it for it in items if it["start_ms"] < day_end and it["finish_ms"] > day_start]
        payload_items = []
        for it in day_items:
            source: dict[str, Any] = {"source_type": "local", "path": it["source_path"]}
            if it["kind"] == "wbrb":
                source["out_point_ms"] = it["duration_ms"]
            tracks: dict[str, Any] = {}
            indexes = None
            if it["kind"] == "episode":
                indexes = episode_tracks.get((it["show_key"], it["episode_key"]))
            elif it["kind"] == "movie":
                indexes = movie_tracks.get(it["source_path"])
            if indexes:
                video_index, audio_index = indexes
                if video_index is not None:
                    tracks["video"] = {"stream_index": int(video_index)}
                if audio_index is not None:
                    tracks["audio"] = {"stream_index": int(audio_index)}
            entry: dict[str, Any] = {
                "id": it["id"],
                "start": rfc3339_local(it["start_ms"], tz),
                "finish": rfc3339_local(it["finish_ms"], tz),
                "source": source,
            }
            if tracks:
                entry["tracks"] = tracks
            payload_items.append(entry)
        payload = {"version": PLAYOUT_VERSION, "items": payload_items}
        content = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        target = os.path.join(playout_dir, filename)
        _atomic_write(target, content)
        desired[filename] = target
        written.append(filename)
    for name in sorted(os.listdir(playout_dir)):
        if name.endswith(".json") and name not in desired:
            os.unlink(os.path.join(playout_dir, name))
    return written


def build_xmltv(paths: Paths, config: dict[str, Any], conn: sqlite3.Connection, now: int) -> None:
    tz = ZoneInfo(config["timezone"])
    shows = {row["show_key"]: row["display_name"] for row in conn.execute("SELECT show_key, display_name FROM shows")}
    episodes_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for row in conn.execute("SELECT show_key, episode_key, season, episode, title FROM episodes"):
        episodes_by_key[(row["show_key"], row["episode_key"])] = dict(row)
    movie_titles = {
        row["container_path"]: row["title"]
        for row in conn.execute("SELECT container_path, title FROM assets WHERE kind='movie'")
    }
    slots = {}
    for row in conn.execute("SELECT * FROM slots ORDER BY slot_start_utc"):
        slot = dict(row)
        slot["start_ms"] = parse_iso_utc_ms(slot["slot_start_utc"])
        slot["end_ms"] = parse_iso_utc_ms(slot["slot_end_utc"])
        slots[slot["slot_id"]] = slot
    items = [dict(row) for row in conn.execute("SELECT * FROM items ORDER BY start_utc, sequence")]
    today_local = local_date_of(now, tz)
    horizon_start = local_boundary_ms(today_local, "00:00", tz)
    horizon_end = local_boundary_ms(today_local + timedelta(days=int(config["horizon_days"])), "00:00", tz)
    by_slot: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        item["start_ms"] = parse_iso_utc_ms(item["start_utc"])
        item["finish_ms"] = parse_iso_utc_ms(item["finish_utc"])
        slot = slots.get(item["slot_id"])
        if not slot:
            continue
        if slot["end_ms"] <= horizon_start or slot["start_ms"] >= horizon_end:
            continue
        by_slot.setdefault(item["slot_id"], []).append(item)
    tv = ET.Element("tv", {"generator-info-name": "cartoon-channel"})
    ch = ET.SubElement(tv, "channel", {"id": "ersatztv.2"})
    ET.SubElement(ch, "display-name").text = "Cartoon Network Classic"
    for slot in sorted(slots.values(), key=lambda s: s["start_ms"]):
        if slot["end_ms"] <= horizon_start or slot["start_ms"] >= horizon_end:
            continue
        slot_items = sorted(by_slot.get(slot["slot_id"], []), key=lambda i: i["sequence"])
        content_items = [it for it in slot_items if it["kind"] in ("episode", "movie")]
        last_content_finish = None
        for it in content_items:
            programme = ET.SubElement(
                tv,
                "programme",
                {
                    "start": xmltv_local(it["start_ms"], tz),
                    "stop": xmltv_local(it["finish_ms"], tz),
                    "channel": "ersatztv.2",
                },
            )
            if it["kind"] == "movie":
                title = movie_titles.get(it["source_path"]) or os.path.splitext(
                    os.path.basename(it["source_path"])
                )[0]
                ET.SubElement(programme, "title", {"lang": "en"}).text = title
                last_content_finish = it["finish_ms"]
                continue
            ep = episodes_by_key.get((it["show_key"], it["episode_key"]), {})
            show_title = shows.get(it["show_key"], it["show_key"] or "")
            ep_title = ep.get("title") or it["episode_key"] or ""
            season = ep.get("season")
            episode = ep.get("episode")
            if season is None and it.get("episode_key") and ":" in it["episode_key"]:
                suffix = it["episode_key"].split(":", 1)[1]
                match = re.match(r"S(\d+)E(\d+)", suffix)
                if match:
                    season, episode = int(match.group(1)), int(match.group(2))
            ET.SubElement(programme, "title", {"lang": "en"}).text = show_title
            ET.SubElement(programme, "sub-title", {"lang": "en"}).text = ep_title
            if season is not None and episode is not None:
                ET.SubElement(programme, "episode-num", {"system": "onscreen"}).text = (
                    f"S{int(season):02d}E{int(episode):02d}"
                )
            last_content_finish = it["finish_ms"]
        if last_content_finish is not None and slot["end_ms"] > last_content_finish:
            programme = ET.SubElement(
                tv,
                "programme",
                {
                    "start": xmltv_local(last_content_finish, tz),
                    "stop": xmltv_local(slot["end_ms"], tz),
                    "channel": "ersatztv.2",
                },
            )
            ET.SubElement(programme, "title", {"lang": "en"}).text = "Break"
    xmltv_dir = os.path.join(paths.next_dir, "xmltv")
    os.makedirs(xmltv_dir, exist_ok=True)
    xml_bytes = ET.tostring(tv, encoding="utf-8", xml_declaration=True)
    _atomic_write(os.path.join(xmltv_dir, "ersatztv.2.xml"), xml_bytes.decode("utf-8"))


def write_next_config(paths: Paths) -> None:
    lineup = {
        "version": LINEUP_VERSION,
        "server": {"bind_address": "127.0.0.1", "port": 8410},
        "output": {"folder": "/config/hls"},
        "xmltv": {"folder": "/config/xmltv"},
        "channels": [
            {
                "number": "2",
                "name": "Cartoon Network Classic",
                "group": "Cartoon",
                "tvg_id": "ersatztv.2",
                "config": "/config/channels/2/channel.json",
            }
        ],
    }
    channel = {
        "version": CHANNEL_VERSION,
        "playout": {"folder": "/config/playout"},
        "ffmpeg": {},
        "normalization": {
            "video": {
                "mode": "copy",
                "copy_formats": ["h264", "hevc"],
                "format": "h264",
            },
            "audio": {
                "mode": "transcode",
                "format": "aac",
                "channels": 2,
                "bitrate_kbps": 160,
                "sample_rate_hz": 48000,
                "normalize_loudness": True,
                "loudness": {
                    "integrated_target": -21.5,
                    "range_target": 11,
                    "true_peak": -2,
                },
            },
        },
    }
    _atomic_write(os.path.join(paths.next_dir, "lineup.json"), json.dumps(lineup, indent=2) + "\n")
    channel_dir = os.path.join(paths.next_dir, "channels", "2")
    os.makedirs(channel_dir, exist_ok=True)
    _atomic_write(os.path.join(channel_dir, "channel.json"), json.dumps(channel, indent=2) + "\n")


def _atomic_write(path: str, content: str | bytes) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    directory = os.path.dirname(path) or "."
    fd, temp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        mode = "wb" if isinstance(content, bytes) else "w"
        with os.fdopen(fd, mode, encoding=None if isinstance(content, bytes) else "utf-8") as handle:
            os.fchmod(handle.fileno(), 0o644)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def ensure_next_dirs(paths: Paths) -> None:
    dirs = [
        paths.next_dir,
        os.path.join(paths.next_dir, "playout"),
        os.path.join(paths.next_dir, "xmltv"),
        os.path.join(paths.next_dir, "channels"),
        os.path.join(paths.next_dir, "channels", "2"),
        os.path.join(paths.next_dir, "hls"),
    ]
    for directory in dirs:
        if not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
            try:
                os.chown(directory, 1000, 1000)
            except OSError:
                pass


def schedule_fingerprint(paths: Paths) -> str:
    digest = hashlib.sha256()
    for path in (paths.config_file, paths.catalogue_file):
        try:
            with open(path, "rb") as handle:
                digest.update(handle.read())
        except OSError:
            digest.update(b"|missing|")
    return digest.hexdigest()


def run_plan(
    paths: Paths, now: int | None = None, seed: int | None = None, force: bool = False
) -> dict[str, Any]:
    config = load_config(paths)
    errors = validate_config_shape(config)
    if errors:
        raise PlanError("invalid channel config: " + "; ".join(errors))
    now = now if now is not None else now_ms()
    seed = seed if seed is not None else secrets.randbits(128)
    conn = connect_db(paths.db)
    _ensure_probe_cache(conn)
    tz = ZoneInfo(config["timezone"])
    horizon_end = local_boundary_ms(
        local_date_of(now, tz) + timedelta(days=int(config["horizon_days"])), "00:00", tz
    )
    fingerprint = schedule_fingerprint(paths)
    meta = load_meta(conn)
    keep_future = (not force) and meta.get("schedule_hash") == fingerprint
    missing_targets: set[str] = set()
    attempt = 0
    while True:
        planner = Planner(paths, config, conn, now, seed)
        if not planner.music_pool:
            conn.close()
            raise PlanError("music pool is empty; run index")
        if not planner.offair_pool:
            conn.close()
            raise PlanError("placeholder (offair) pool is empty; run index")
        kept, last_kept, covers_now, future_kept = planner.load_kept_and_apply_watermark(
            keep_future
        )
        if future_kept:
            new_start = kept[-1]["slot_end_ms"]
            resume_slot = None
            resume_covers = False
        else:
            new_start = last_kept["slot_end_ms"] if last_kept and covers_now else now
            resume_slot = last_kept
            resume_covers = covers_now
        planner.build_windows(new_start, horizon_end, resume_slot, resume_covers)
        if planner.pending_checks:
            checked = check_cloud_targets_batch(paths, planner.pending_checks)
            for hp, ok in checked.items():
                _save_probe_cache(conn, hp, "episode_check", 1 if ok else 0, now)
            conn.commit()
            missing = sorted(hp for hp, ok in checked.items() if not ok)
            missing_targets.update(missing)
            if missing:
                attempt += 1
                if attempt > 6:
                    conn.close()
                    raise PlanError(f"episode targets missing: {missing[:3]}")
                continue
        break
    if missing_targets:
        planner.warnings.extend(f"MISSING_SOURCE: {hp}" for hp in sorted(missing_targets))
    # Generate items for new slots.
    new_items: list[dict[str, Any]] = []
    for slot in planner.new_slots:
        new_items.extend(planner.slot_items(slot))
    # Transaction: delete uncommitted slots/items, insert new slots/items, cursors, recent, meta.
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not keep_future:
            future_rows = [
                row["slot_id"]
                for row in conn.execute("SELECT slot_id, slot_start_utc FROM slots")
                if parse_iso_utc_ms(row["slot_start_utc"]) > now
            ]
            for slot_id in future_rows:
                conn.execute("DELETE FROM items WHERE slot_id = ?", (slot_id,))
                conn.execute("DELETE FROM slots WHERE slot_id = ?", (slot_id,))
        # Also drop items of kept slots? kept unchanged.
        for slot in planner.new_slots:
            conn.execute(
                """INSERT OR REPLACE INTO slots(slot_id, generation, window_id, spec_index, slot_start_utc,
                                                 slot_end_utc, category, show_key, episode_keys_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    slot["slot_id"], slot["generation"], slot["window_id"], slot["spec_index"],
                    iso_utc(slot["slot_start_ms"]), iso_utc(slot["slot_end_ms"]),
                    slot["category"], slot["show_key"], json.dumps(slot["episode_keys"]),
                ),
            )
        for item in new_items:
            conn.execute(
                """INSERT OR REPLACE INTO items(id, slot_id, sequence, kind, source_path, start_utc,
                                                 finish_utc, duration_ms, show_key, episode_key)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item["id"], item["slot_id"], item["sequence"], item["kind"], item["source_path"],
                    iso_utc(item["start_ms"]), iso_utc(item["finish_ms"]), item["duration_ms"],
                    item["show_key"], item["episode_key"],
                ),
            )
        # Persist cursors (only committed slots advanced db_cursors).
        for show_key, cursor in planner.db_cursors.items():
            if cursor is None:
                continue
            conn.execute(
                "UPDATE shows SET cursor_season=?, cursor_episode=?, cursor_path=? WHERE show_key=?",
                (cursor[0], cursor[1], cursor[2], show_key),
            )
        conn.execute("DELETE FROM recent")
        for (kind, pool), value in sorted(planner.recent.items()):
            stored = json.dumps(list(value)) if isinstance(value, (list, tuple)) else value
            conn.execute(
                "INSERT INTO recent(kind, pool, value, chosen_at) VALUES(?, ?, ?, ?)",
                (kind, pool, stored, iso_utc(now)),
            )
        set_meta(conn, "seed", seed)
        set_meta(conn, "last_plan_at", iso_utc(now))
        set_meta(conn, "generation", planner.generation)
        set_meta(conn, "warnings", json.dumps(planner.warnings))
        set_meta(conn, "commit_watermark_ms", now)
        set_meta(conn, "schedule_hash", fingerprint)
        conn.commit()
    except BaseException:
        conn.rollback()
        conn.close()
        raise
    # Write files after the DB transaction.
    ensure_next_dirs(paths)
    write_next_config(paths)
    written = build_playout_files(paths, config, conn, now)
    build_xmltv(paths, config, conn, now)
    conn.close()
    result = {
        "now": iso_utc(now),
        "seed": seed,
        "slots_new": len(planner.new_slots),
        "slots_kept": len(kept),
        "files": written,
        "warnings": planner.warnings,
    }
    return result


# ---------------------------------------------------------------------------
# commands: status, show, validate, reset-cursor


def _load_db(paths: Paths) -> sqlite3.Connection:
    if not os.path.exists(paths.db):
        raise PlanError(f"state database not found: {paths.db}")
    conn = sqlite3.connect(paths.db)
    conn.row_factory = sqlite3.Row
    return conn


def _db_slots_items(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    slots = []
    for row in conn.execute("SELECT * FROM slots ORDER BY slot_start_utc"):
        slot = dict(row)
        slot["start_ms"] = parse_iso_utc_ms(slot["slot_start_utc"])
        slot["end_ms"] = parse_iso_utc_ms(slot["slot_end_utc"])
        slots.append(slot)
    items_by_slot: dict[str, list[dict[str, Any]]] = {}
    for row in conn.execute("SELECT * FROM items ORDER BY start_utc, sequence"):
        item = dict(row)
        item["start_ms"] = parse_iso_utc_ms(item["start_utc"])
        item["finish_ms"] = parse_iso_utc_ms(item["finish_utc"])
        items_by_slot.setdefault(item["slot_id"], []).append(item)
    return slots, items_by_slot


def _print_slot(slot: dict[str, Any], items: list[dict[str, Any]], tz: ZoneInfo, show_names: dict[str, str], episodes: dict[tuple[str, str], dict[str, Any]]) -> None:
    show = show_names.get(slot["show_key"], slot["show_key"]) if slot.get("show_key") else "(no show)"
    print(f"slot {slot['slot_id']} {slot['category']} {show}")
    print(f"  window: {slot['window_id']} spec={slot['spec_index']}")
    print(f"  start: {rfc3339_local(slot['start_ms'], tz)}")
    print(f"  end:   {rfc3339_local(slot['end_ms'], tz)}")
    try:
        keys = json.loads(slot.get("episode_keys_json") or "[]")
    except ValueError:
        keys = []
    ep_key = slot.get("show_key")
    for key in keys:
        ep = episodes.get((ep_key or "", key), {})
        print(f"  episode: {key} {ep.get('title', '')}")
    for item in items:
        t = rfc3339_local(item["start_ms"], tz)
        print(
            f"  {item['sequence']:2d} {item['kind']:7s} {t} {item['duration_ms']:7d}ms {item['source_path']}"
        )


def cmd_show(paths: Paths, at: int | None) -> int:
    config = load_config(paths)
    tz = ZoneInfo(config["timezone"])
    at = at if at is not None else now_ms()
    conn = _load_db(paths)
    slots, items_by_slot = _db_slots_items(conn)
    show_names = {r["show_key"]: r["display_name"] for r in conn.execute("SELECT show_key, display_name FROM shows")}
    episodes = {
        (r["show_key"], r["episode_key"]): dict(r)
        for r in conn.execute("SELECT show_key, episode_key, title, season, episode FROM episodes")
    }
    target = None
    for slot in slots:
        if slot["start_ms"] <= at < slot["end_ms"]:
            target = slot
            break
    if target is None:
        upcoming = [s for s in slots if s["start_ms"] >= at]
        if upcoming:
            target = upcoming[0]
            print(f"no slot contains {rfc3339_local(at, tz)}; showing next slot")
    if target is None:
        print("no slot found at or after the requested time", file=sys.stderr)
        conn.close()
        return 1
    _print_slot(target, items_by_slot.get(target["slot_id"], []), tz, show_names, episodes)
    conn.close()
    return 0


def cmd_status(paths: Paths) -> int:
    config = load_config(paths)
    patterns = compiled_patterns(config)
    tz = ZoneInfo(config["timezone"])
    conn = _load_db(paths)
    now = now_ms()
    meta = load_meta(conn)
    print(f"last plan: {meta.get('last_plan_at', 'never')}")
    print(f"seed: {meta.get('seed', 'unset')}")
    try:
        warnings = json.loads(meta.get("warnings") or "[]")
    except ValueError:
        warnings = []
    print(f"warnings: {len(warnings)}")
    for warning in warnings:
        print(f"  {warning}")
    # Pool counts.
    episodes_count: dict[str, int] = {}
    for row in conn.execute("SELECT show_key, COUNT(*) AS n FROM episodes GROUP BY show_key"):
        episodes_count[row["show_key"]] = row["n"]
    role_by_show_key = {_show_key_for_catalogue(paths, row): row["role"] for row in load_catalogue(paths)}
    print("random pools (shows with episodes):")
    pool_counts: dict[str, int] = {}
    for show_key, role in role_by_show_key.items():
        if role in RANDOM_POOLS and episodes_count.get(show_key):
            pool_counts[role] = pool_counts.get(role, 0) + 1
    for pool in RANDOM_POOLS:
        print(f"  {pool}: {pool_counts.get(pool, 0)}")
    # Bumper counts.
    bumper_rows = [
        dict(row) for row in conn.execute(
            "SELECT * FROM assets WHERE kind='bumper' AND category != 'rejected' AND pool != 'rejected'"
        )
    ]
    cn_yearround = [
        a for a in bumper_rows
        if a["category"] == "CN" and not a["show_key"] and not a["season"]
    ]
    cn_seasonal = [a for a in bumper_rows if a["category"] == "CN" and a["season"]]
    current_day = local_date_of(now, tz)
    cn_active = [a for a in cn_seasonal if season_active(a["season"], current_day)]
    print(f"CN bumper pool: {len(cn_yearround)} year-round + {len(cn_active)} active seasonal ({len(cn_seasonal)} seasonal total)")
    category_generic: dict[str, int] = {}
    show_counts: dict[str, int] = {}
    for asset in bumper_rows:
        if asset["show_key"]:
            show_counts[asset["show_key"]] = show_counts.get(asset["show_key"], 0) + 1
        else:
            category_generic[asset["category"]] = category_generic.get(asset["category"], 0) + 1
    print(f"generic bumpers: CN={category_generic.get('CN', 0)} Toonami={category_generic.get('Toonami', 0)} Adult Swim={category_generic.get('Adult Swim', 0)}")
    print("show-specific bumpers:")
    show_names = {r["show_key"]: r["display_name"] for r in conn.execute("SELECT show_key, display_name FROM shows")}
    for key in sorted(show_counts):
        print(f"  {show_names.get(key, key)}: {show_counts[key]}")
    music_count = conn.execute(
        "SELECT COUNT(*) FROM assets WHERE kind='music' AND category != 'rejected'"
    ).fetchone()[0]
    offair_count = conn.execute(
        "SELECT COUNT(*) FROM assets WHERE kind='offair' AND category != 'rejected'"
    ).fetchone()[0]
    print(f"music pool: {music_count}")
    print(f"placeholder pool: {offair_count}")
    empty = [p for p in RANDOM_POOLS if pool_counts.get(p, 0) == 0]
    print(f"empty pools: {len(empty)}" + (f" ({', '.join(empty)})" if empty else ""))
    # Current slot and next items.
    slots, items_by_slot = _db_slots_items(conn)
    episodes = {
        (r["show_key"], r["episode_key"]): dict(r)
        for r in conn.execute("SELECT show_key, episode_key, title, season, episode FROM episodes")
    }
    current = None
    for slot in slots:
        if slot["start_ms"] <= now < slot["end_ms"]:
            current = slot
            break
    if current:
        print("current slot:")
        _print_slot(current, items_by_slot.get(current["slot_id"], []), tz, show_names, episodes)
    else:
        print("current slot: none")
    upcoming_items = []
    for slot in slots:
        if slot["end_ms"] <= now:
            continue
        for item in items_by_slot.get(slot["slot_id"], []):
            if item["finish_ms"] > now:
                upcoming_items.append(item)
    upcoming_items.sort(key=lambda i: i["start_ms"])
    print("next items:")
    for item in upcoming_items[:10]:
        print(
            f"  {rfc3339_local(item['start_ms'], tz)} {item['kind']:7s} {item['duration_ms']:7d}ms {item['source_path']}"
        )
    conn.close()
    return 0


def cmd_validate(paths: Paths) -> int:
    errors: list[str] = []
    try:
        config = load_config(paths)
    except Exception as exc:
        print(f"FAIL: cannot read config: {exc}", file=sys.stderr)
        return 1
    errors.extend(validate_config_shape(config))
    tz = ZoneInfo(config["timezone"])
    try:
        conn = _load_db(paths)
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    now = now_ms()
    # Asset pools.
    music_count = conn.execute(
        "SELECT COUNT(*) FROM assets WHERE kind='music' AND category != 'rejected'"
    ).fetchone()[0]
    offair_count = conn.execute(
        "SELECT COUNT(*) FROM assets WHERE kind='offair' AND category != 'rejected'"
    ).fetchone()[0]
    if music_count <= 0:
        errors.append("music pool is empty")
    if offair_count <= 0:
        errors.append("placeholder pool is empty")
    cn_yearround = conn.execute(
        "SELECT COUNT(*) FROM assets WHERE kind='bumper' AND category='CN' AND show_key IS NULL AND (season IS NULL OR season='')"
    ).fetchone()[0]
    if cn_yearround <= 0:
        errors.append("CN year-round bumper pool is empty")
    bumper_rows = [
        dict(row) for row in conn.execute(
            "SELECT * FROM assets WHERE kind='bumper' AND category != 'rejected' AND pool != 'rejected'"
        )
    ]
    bumper_season_by_path = {
        row["container_path"]: row["season"] for row in bumper_rows
    }
    seasonal_holidays = {
        row["season"] for row in bumper_rows
        if row["category"] == "CN" and row.get("season")
    }
    movie_assets = [
        dict(row) for row in conn.execute(
            "SELECT * FROM assets WHERE kind='movie' AND category != 'rejected'"
        )
    ]
    episode_tags_by_key: dict[tuple[str, str], list[str]] = {}
    for row in conn.execute(
        "SELECT show_key, episode_key, title, host_path FROM episodes"
    ):
        episode = dict(row)
        episode_tags_by_key[(episode["show_key"], episode["episode_key"])] = episode_holiday_tags(
            paths, episode
        )
    active_holidays = {tag for tags in episode_tags_by_key.values() for tag in tags}
    active_holidays.update(
        asset.get("season") for asset in movie_assets if asset.get("season")
    )
    if not any(a["category"] == "CN" for a in bumper_rows):
        errors.append("no CN bumpers indexed")
    if not any(a["category"] == "Toonami" for a in bumper_rows):
        errors.append("no Toonami bumpers indexed")
    if not any(a["category"] == "Adult Swim" for a in bumper_rows):
        errors.append("no Adult Swim bumpers indexed")
    # Random pools referenced by config.
    episodes_count: dict[str, int] = {}
    for row in conn.execute("SELECT show_key, COUNT(*) AS n FROM episodes GROUP BY show_key"):
        episodes_count[row["show_key"]] = row["n"]
    role_by_show_key = {_show_key_for_catalogue(paths, row): row["role"] for row in load_catalogue(paths)}
    pool_counts: dict[str, int] = {}
    for show_key, role in role_by_show_key.items():
        if role in RANDOM_POOLS and episodes_count.get(show_key):
            pool_counts[role] = pool_counts.get(role, 0) + 1
    referenced_pools = set()
    for day in DAY_KEYS:
        for window in config["days"][day]:
            if "fill_pool" in window:
                referenced_pools.add(window["fill_pool"])
            if "fallback_pool" in window:
                referenced_pools.add(window["fallback_pool"])
            for entry in window.get("slots") or []:
                if "pool" in entry:
                    referenced_pools.add(entry["pool"])
    for pool in sorted(referenced_pools):
        if pool_counts.get(pool, 0) == 0:
            # A pool may be empty only if the normal fallback chain has data.
            if not any(pool_counts.get(alt, 0) > 0 for alt in POOL_FALLBACKS):
                errors.append(f"pool {pool} is empty and no fallback exists")
            else:
                errors.append(f"pool {pool} is empty")
    # Slots/items coverage and source existence.
    slots, items_by_slot = _db_slots_items(conn)
    current = None
    for slot in slots:
        if slot["start_ms"] <= now < slot["end_ms"]:
            current = slot
        slot_holiday = holiday_for_day(local_date_of(slot["start_ms"], tz))
        if slot_holiday not in active_holidays and slot["category"] != category_for_local(
            local_dt(slot["start_ms"], tz)
        ):
            errors.append(
                f"slot {slot['slot_id']} category {slot['category']} != clock rule "
                f"{category_for_local(local_dt(slot['start_ms'], tz))}"
            )
    for prev, nxt in zip(slots, slots[1:]):
        if prev["end_ms"] != nxt["start_ms"]:
            if prev["end_ms"] < nxt["start_ms"]:
                errors.append(f"gap between slots {prev['slot_start_utc']} and {nxt['slot_start_utc']}")
            else:
                errors.append(f"overlap between slots {prev['slot_start_utc']} and {nxt['slot_start_utc']}")
    horizon_start = local_boundary_ms(local_date_of(now, tz), "00:00", tz)
    horizon_end = local_boundary_ms(
        local_date_of(now, tz) + timedelta(days=int(config["horizon_days"])), "00:00", tz
    )
    if current:
        timeline = current["end_ms"]
        for slot in slots:
            if slot["start_ms"] < current["start_ms"]:
                continue
            if slot["start_ms"] < timeline:
                continue
            if slot["end_ms"] > horizon_end:
                break
            if slot["start_ms"] != timeline:
                errors.append(f"coverage gap at {slot['slot_start_utc']} (expected {iso_utc(timeline)})")
            timeline = slot["end_ms"]
        if timeline < horizon_end:
            errors.append(f"coverage ends at {iso_utc(timeline)} before horizon {iso_utc(horizon_end)}")
    else:
        errors.append("no slot covers now")
    source_paths = {
        item["source_path"]
        for slot in slots
        if slot["end_ms"] > now
        for item in items_by_slot.get(slot["slot_id"], [])
    }
    source_ok = check_source_paths(paths, conn, source_paths, now)
    for slot in slots:
        if slot["end_ms"] <= now:
            continue
        items = items_by_slot.get(slot["slot_id"], [])
        if not items:
            errors.append(f"slot {slot['slot_id']} has no items")
            continue
        if items[0]["start_ms"] != slot["start_ms"]:
            errors.append(f"slot {slot['slot_id']} first item does not start at slot start")
        if items[-1]["finish_ms"] != slot["end_ms"]:
            errors.append(f"slot {slot['slot_id']} last item does not finish at slot end")
        for prev_it, next_it in zip(items, items[1:]):
            if prev_it["finish_ms"] != next_it["start_ms"]:
                errors.append(f"slot {slot['slot_id']} items not contiguous at {prev_it['id']}")
        slot_holiday = holiday_for_day(local_date_of(slot["start_ms"], tz))
        validate_holiday_items = slot["start_ms"] >= now
        for item in items:
            if not source_ok.get(item["source_path"], False):
                errors.append(f"missing item source: {item['source_path']}")
            if slot["category"] == "CN" and item["kind"] == "bumper":
                bumper_path = item["source_path"]
                if not (
                    bumper_path.startswith("/media/bumpers/cn-city/")
                    or bumper_path.startswith("/media/bumpers/cn-city-seasonal/")
                ):
                    errors.append(f"non-City CN bumper scheduled: {bumper_path}")
                if (
                    validate_holiday_items
                    and slot_holiday in seasonal_holidays
                    and bumper_season_by_path.get(bumper_path) != slot_holiday
                ):
                    errors.append(
                        f"non-{slot_holiday} CN bumper scheduled on {slot_holiday}: {bumper_path}"
                    )
            if item["kind"] == "episode" and validate_holiday_items:
                tags = episode_tags_by_key.get(
                    (item["show_key"], item["episode_key"]), []
                )
                if tags and (not slot_holiday or slot_holiday not in tags):
                    errors.append(
                        f"holiday episode outside holiday: {item['episode_key']} tags={tags} "
                        f"slot_holiday={slot_holiday}"
                    )
            if item["kind"] == "episode" and item["source_path"].startswith("/media/cloud/"):
                host = container_to_host(paths, item["source_path"])
                target = resolve_symlink_for_host(paths, host)
                if low_quality_media_path(target):
                    errors.append(f"low-quality episode scheduled: {item['source_path']} -> {target}")
    # Holiday lineups: each active holiday in the horizon must use its own
    # specials, seasonal bumpers over the whole day, and the movie block.
    for offset in range(int(config["horizon_days"])):
        day = local_date_of(now, tz) + timedelta(days=offset)
        holiday = holiday_for_day(day)
        if holiday not in active_holidays:
            continue
        day_start = local_boundary_ms(day, "00:00", tz)
        day_end = local_boundary_ms(day + timedelta(days=1), "00:00", tz)
        day_slots = [s for s in slots if s["start_ms"] < day_end and s["end_ms"] > day_start]
        holiday_episode_items = [
            it
            for s in day_slots
            for it in items_by_slot.get(s["slot_id"], [])
            if it["kind"] == "episode"
            and holiday in episode_tags_by_key.get((it["show_key"], it["episode_key"]), [])
        ]
        any_holiday_episode = any(
            holiday in tags for tags in episode_tags_by_key.values()
        )
        if any_holiday_episode and not holiday_episode_items:
            errors.append(f"no {holiday} episodes scheduled on {day.isoformat()}")
        holiday_movies = [
            asset for asset in movie_assets
            if (asset.get("season") or asset.get("pool")) == holiday
        ]
        if sum(a.get("duration_ms") or 0 for a in holiday_movies) >= 90 * 60 * 1000:
            window_start = local_boundary_ms(day, "16:00", tz)
            window_end = local_boundary_ms(day, "21:00", tz)
            movie_items = [
                it
                for s in day_slots
                if s["start_ms"] < window_end and s["end_ms"] > window_start
                for it in items_by_slot.get(s["slot_id"], [])
                if it["kind"] == "movie"
                and it["start_ms"] < window_end
                and it["finish_ms"] > window_start
            ]
            if not movie_items:
                errors.append(f"no {holiday} movie scheduled 16:00-21:00 on {day.isoformat()}")
    # Schema files and playout files.
    try:
        with open(os.path.join(paths.next_dir, "lineup.json"), encoding="utf-8") as handle:
            lineup = json.load(handle)
        if lineup.get("version") != LINEUP_VERSION:
            errors.append(f"lineup version is {lineup.get('version')!r}")
        if not any(str(ch.get("number")) == "2" for ch in lineup.get("channels") or []):
            errors.append("lineup has no channel 2")
    except Exception as exc:
        errors.append(f"lineup.json invalid: {exc}")
    try:
        with open(os.path.join(paths.next_dir, "channels", "2", "channel.json"), encoding="utf-8") as handle:
            channel = json.load(handle)
        if channel.get("version") != CHANNEL_VERSION:
            errors.append(f"channel version is {channel.get('version')!r}")
    except Exception as exc:
        errors.append(f"channel.json invalid: {exc}")
    playout_dir = os.path.join(paths.next_dir, "playout")
    items_by_id = {
        row["id"]: dict(row) for row in conn.execute("SELECT * FROM items")
    }
    episode_track_indexes = {
        (row["show_key"], row["episode_key"]): (
            row["video_stream_index"], row["audio_stream_index"]
        )
        for row in conn.execute(
            "SELECT show_key, episode_key, video_stream_index, audio_stream_index FROM episodes"
        )
    }
    movie_track_indexes = {
        row["container_path"]: (row["video_stream_index"], row["audio_stream_index"])
        for row in conn.execute(
            "SELECT container_path, video_stream_index, audio_stream_index FROM assets WHERE kind='movie'"
        )
    }
    today_local = local_date_of(now, tz)
    expected_files = set()
    file_ranges: dict[str, tuple[int, int]] = {}
    for i in range(int(config["horizon_days"])):
        d = today_local + timedelta(days=i)
        day_start = local_boundary_ms(d, "00:00", tz)
        day_end = local_boundary_ms(d + timedelta(days=1), "00:00", tz)
        filename = f"{compact_local(day_start, tz)}_{compact_local(day_end, tz)}.json"
        expected_files.add(filename)
        file_ranges[filename] = (day_start, day_end)
    if os.path.isdir(playout_dir):
        for name in sorted(os.listdir(playout_dir)):
            if name.endswith(".json") and name not in expected_files:
                errors.append(f"stale playout file: {name}")
        file_edges: dict[str, tuple[Any, ...]] = {}
        for name in sorted(expected_files, key=lambda n: file_ranges[n][0]):
            path = os.path.join(playout_dir, name)
            if not os.path.exists(path):
                errors.append(f"missing playout file: {name}")
                continue
            try:
                match = re.match(
                    r"^(\d{8}T\d{6}\.\d+[+-]\d{4})_(\d{8}T\d{6}\.\d+[+-]\d{4})\.json$", name
                )
                if not match:
                    errors.append(f"bad playout filename: {name}")
                with open(path, encoding="utf-8") as handle:
                    payload = json.load(handle)
                if payload.get("version") != PLAYOUT_VERSION:
                    errors.append(f"{name}: bad version {payload.get('version')!r}")
                payload_items = payload.get("items") or []
                if not payload_items:
                    errors.append(f"{name}: no items")
                prev_finish = None
                first_edge = None
                last_edge = None
                for item in payload_items:
                    start = parse_iso_ms(item["start"])
                    finish = parse_iso_ms(item["finish"])
                    if finish <= start:
                        errors.append(f"{name}: item {item.get('id')} has non-positive duration")
                    if prev_finish is not None and start != prev_finish:
                        errors.append(f"{name}: items not contiguous at {item.get('id')}")
                    prev_finish = finish
                    edge = (item.get("id"), start, finish)
                    if first_edge is None:
                        first_edge = edge
                    last_edge = edge
                    source = item.get("source") or {}
                    if source.get("source_type") != "local" or not source.get("path"):
                        errors.append(f"{name}: item {item.get('id')} has invalid source")
                    elif finish > now and not source_ok.get(source["path"], False):
                        errors.append(f"{name}: missing source {source['path']}")
                    db_item = items_by_id.get(item.get("id"))
                    expected_tracks = None
                    if db_item and db_item["kind"] == "episode":
                        expected_tracks = episode_track_indexes.get(
                            (db_item["show_key"], db_item["episode_key"])
                        )
                    elif db_item and db_item["kind"] == "movie":
                        expected_tracks = movie_track_indexes.get(db_item["source_path"])
                    if expected_tracks:
                        expected_video, expected_audio = expected_tracks
                        tracks = item.get("tracks") or {}
                        for track_name, expected in (
                            ("video", expected_video),
                            ("audio", expected_audio),
                        ):
                            if expected is None:
                                continue
                            got = ((tracks.get(track_name) or {}).get("stream_index"))
                            if got != expected:
                                errors.append(
                                    f"{name}: item {item.get('id')} {track_name} stream {got} != {expected}"
                                )
                if first_edge is not None and last_edge is not None:
                    file_edges[name] = (first_edge, last_edge)
            except Exception as exc:
                errors.append(f"{name}: invalid: {exc}")
        ordered_names = sorted(expected_files, key=lambda n: file_ranges[n][0])
        for prev_name, next_name in zip(ordered_names, ordered_names[1:]):
            if prev_name not in file_edges or next_name not in file_edges:
                continue
            boundary = file_ranges[prev_name][1]
            prev_first, prev_last = file_edges[prev_name]
            next_first, next_last = file_edges[next_name]
            if prev_last[2] < boundary:
                errors.append(
                    f"playout gap before day boundary {prev_name}: {prev_name} ends {iso_utc(prev_last[2])} < {iso_utc(boundary)}"
                )
            if next_first[1] > boundary:
                errors.append(
                    f"playout gap after day boundary: {next_name} starts {iso_utc(next_first[1])} > {iso_utc(boundary)}"
                )
            same_crossing = prev_last == next_first
            if not same_crossing and next_first[1] != prev_last[2]:
                kind = "gap" if next_first[1] > prev_last[2] else "overlap"
                errors.append(
                    f"playout {kind} at {prev_name} -> {next_name}: "
                    f"{iso_utc(prev_last[2])} vs {iso_utc(next_first[1])}"
                )
    else:
        errors.append("playout folder missing")
    try:
        tree = ET.parse(os.path.join(paths.next_dir, "xmltv", "ersatztv.2.xml"))
        root = tree.getroot()
        if not root.findall("programme"):
            errors.append("XMLTV has no programmes")
        else:
            shows = {
                row["show_key"]: row["display_name"]
                for row in conn.execute("SELECT show_key, display_name FROM shows")
            }
            ep_rows = {
                (row["show_key"], row["episode_key"]): dict(row)
                for row in conn.execute("SELECT show_key, episode_key, season, episode, title FROM episodes")
            }
            movie_titles = {
                row["container_path"]: row["title"]
                for row in conn.execute("SELECT container_path, title FROM assets WHERE kind='movie'")
            }
            expected_episodes: list[tuple[str, str, str, str, str]] = []
            expected_breaks: list[tuple[str, str, str, str, str]] = []
            for slot in slots:
                if slot["end_ms"] <= horizon_start or slot["start_ms"] >= horizon_end:
                    continue
                slot_items = sorted(
                    items_by_slot.get(slot["slot_id"], []), key=lambda i: i["sequence"]
                )
                content_items = [it for it in slot_items if it["kind"] in ("episode", "movie")]
                last_finish = None
                for it in content_items:
                    if it["kind"] == "movie":
                        title = movie_titles.get(it["source_path"]) or os.path.splitext(
                            os.path.basename(it["source_path"])
                        )[0]
                        expected_episodes.append(
                            (
                                xmltv_local(it["start_ms"], tz),
                                xmltv_local(it["finish_ms"], tz),
                                "ersatztv.2",
                                title,
                                "",
                            )
                        )
                        last_finish = it["finish_ms"]
                        continue
                    ep = ep_rows.get((it["show_key"], it["episode_key"]), {})
                    show_title = shows.get(it["show_key"], it["show_key"] or "")
                    ep_title = ep.get("title") or it["episode_key"] or ""
                    expected_episodes.append(
                        (
                            xmltv_local(it["start_ms"], tz),
                            xmltv_local(it["finish_ms"], tz),
                            "ersatztv.2",
                            show_title,
                            ep_title,
                        )
                    )
                    last_finish = it["finish_ms"]
                if last_finish is not None and slot["end_ms"] > last_finish:
                    expected_breaks.append(
                        (
                            xmltv_local(last_finish, tz),
                            xmltv_local(slot["end_ms"], tz),
                            "ersatztv.2",
                            "Break",
                            "",
                        )
                    )
            actual_episodes: list[tuple[str, str, str, str, str]] = []
            actual_breaks: list[tuple[str, str, str, str, str]] = []
            for p in root.findall("programme"):
                row = (
                    p.get("start") or "",
                    p.get("stop") or "",
                    p.get("channel") or "",
                    p.findtext("title") or "",
                    p.findtext("sub-title") or "",
                )
                if row[3] == "Break":
                    actual_breaks.append(row)
                else:
                    actual_episodes.append(row)
            expected_episodes.sort()
            actual_episodes.sort()
            expected_breaks.sort()
            actual_breaks.sort()
            if expected_episodes != actual_episodes:
                errors.append(
                    "XMLTV episode programmes do not match schedule "
                    f"({len(expected_episodes)} expected, {len(actual_episodes)} found)"
                )
                for exp, act in zip(expected_episodes, actual_episodes):
                    if exp != act:
                        errors.append(f"XMLTV episode mismatch: expected {exp}, got {act}")
                        break
            if expected_breaks != actual_breaks:
                errors.append(
                    "XMLTV break programmes do not match schedule "
                    f"({len(expected_breaks)} expected, {len(actual_breaks)} found)"
                )
    except Exception as exc:
        errors.append(f"XMLTV invalid: {exc}")
    conn.close()
    if errors:
        for error in errors:
            print(f"FAIL: {error}")
        return 1
    print("RESULT: OK")
    return 0


def cmd_reset_cursor(paths: Paths, show: str | None, reset_all: bool) -> int:
    conn = connect_db(paths.db)
    if reset_all:
        conn.execute("UPDATE shows SET cursor_season=NULL, cursor_episode=NULL, cursor_path=NULL")
        conn.commit()
        print("reset all cursors")
        conn.close()
        return 0
    if not show:
        print("reset-cursor needs a show name or --all", file=sys.stderr)
        conn.close()
        return 2
    rows = [dict(row) for row in conn.execute("SELECT show_key, display_name FROM shows")]
    key = None
    for row in rows:
        if show == row["show_key"] or show == row["display_name"] or slug(show) == row["show_key"]:
            key = row["show_key"]
            break
    if key is None:
        print(f"show not found: {show}", file=sys.stderr)
        conn.close()
        return 1
    conn.execute(
        "UPDATE shows SET cursor_season=NULL, cursor_episode=NULL, cursor_path=NULL WHERE show_key=?",
        (key,),
    )
    conn.commit()
    print(f"reset cursor for {key}")
    conn.close()
    return 0


# ---------------------------------------------------------------------------
# CLI


def add_path_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=Paths.config_file)
    parser.add_argument("--catalogue", default=Paths.catalogue_file)
    parser.add_argument("--blocklist", default=Paths.blocklist_file)
    parser.add_argument("--state-dir", default=Paths.state_dir)
    parser.add_argument("--db", default=Paths.db)
    parser.add_argument("--next-dir", default=Paths.next_dir)
    parser.add_argument("--cloud-dir", default=Paths.cloud_dir)
    parser.add_argument("--torbox-link", default=Paths.torbox_link)
    parser.add_argument("--torbox-host", default=Paths.torbox_host)
    parser.add_argument("--music-dir", default=Paths.music_dir)
    parser.add_argument("--other-dir", default=Paths.other_dir)
    parser.add_argument("--source-root", default=Paths.source_root)
    parser.add_argument("--cn-dir", default=Paths.cn_dir)
    parser.add_argument("--cn-seasonal-dir", default=Paths.cn_seasonal_dir)
    parser.add_argument("--as-dir", default=Paths.as_dir)
    parser.add_argument("--legacy-db", default=Paths.legacy_db)


def paths_from_args(args: argparse.Namespace) -> Paths:
    return Paths(
        config_file=args.config,
        catalogue_file=args.catalogue,
        blocklist_file=args.blocklist,
        state_dir=args.state_dir,
        db=args.db,
        next_dir=args.next_dir,
        cloud_dir=args.cloud_dir,
        torbox_link=args.torbox_link,
        torbox_host=args.torbox_host,
        music_dir=args.music_dir,
        other_dir=args.other_dir,
        source_root=args.source_root,
        cn_dir=args.cn_dir,
        cn_seasonal_dir=args.cn_seasonal_dir,
        as_dir=args.as_dir,
        legacy_db=args.legacy_db,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cartoon-channel", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_fetch = sub.add_parser("fetch-assets", help="download missing archive files")
    add_path_options(p_fetch)
    p_index = sub.add_parser("index", help="refresh shows, music, bumpers and placeholders")
    add_path_options(p_index)
    p_index.add_argument("--jobs", type=int, default=6)
    p_import = sub.add_parser("import-legacy", help="import episodes and cursors from legacy SQLite")
    add_path_options(p_import)
    p_plan = sub.add_parser("plan", help="write Next config, playout and XMLTV")
    add_path_options(p_plan)
    p_plan.add_argument("--now", default=None)
    p_plan.add_argument("--seed", type=int, default=None)
    p_plan.add_argument("--force", action="store_true", help="rebuild future slots even if the config is unchanged")
    p_show = sub.add_parser("show", help="print one slot and its item order")
    add_path_options(p_show)
    p_show.add_argument("--at", default=None)
    p_status = sub.add_parser("status", help="print counts, current slot, next items and warnings")
    add_path_options(p_status)
    p_validate = sub.add_parser("validate", help="validate schedule, pools, sources and files")
    add_path_options(p_validate)
    p_reset = sub.add_parser("reset-cursor", help="reset one show or all cursors")
    add_path_options(p_reset)
    p_reset.add_argument("show", nargs="?")
    p_reset.add_argument("--all", dest="reset_all", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    paths = paths_from_args(args)
    try:
        if args.command == "fetch-assets":
            fetch_assets(paths)
            return 0
        if args.command == "index":
            index(paths, jobs=args.jobs)
            return 0
        if args.command == "import-legacy":
            import_legacy(paths, args.legacy_db)
            return 0
        if args.command == "plan":
            at = parse_iso_ms(args.now) if args.now else None
            result = run_plan(paths, now=at, seed=args.seed, force=args.force)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        if args.command == "show":
            at = parse_iso_ms(args.at) if args.at else None
            return cmd_show(paths, at)
        if args.command == "status":
            return cmd_status(paths)
        if args.command == "validate":
            return cmd_validate(paths)
        if args.command == "reset-cursor":
            return cmd_reset_cursor(paths, args.show, args.reset_all)
    except PlanError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
