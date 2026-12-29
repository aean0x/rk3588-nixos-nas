#!/usr/bin/env python3
# Fetch the cartoon channel's shows through the TorBox cloud API, with a
# YouTube fallback, and place them in the ErsatzTV Shows library as SxxExx
# episode files.
#
# Discovery uses metadata APIs only, so no torrent client and no .torrent file
# is ever used: Cinemeta turns the catalogue title into an IMDb id, Comet (with
# Torrentio as fallback) lists info hashes, and TorBox checkcached says which
# hashes are already cached. Torrents are then resolved inside TorBox's cloud.
# This script never opens a peer connection: it submits magnet strings to the
# TorBox HTTP API, polls the torrent list, and pulls finished files over HTTPS.
# Every file is checked with ffprobe (H.264/HEVC video, AAC/AC-3/E-AC-3/MP3
# audio) before it is moved into the library; staged downloads live outside
# Videos so ErsatzTV never scans a partial file. Nothing is transcoded: the
# channel stream-copies H.264 and HEVC, so the gate only rejects files it
# cannot stream-copy.
#
# Endpoints:
#   https://v3-cinemeta.strem.io/catalog/series/top/search=<query>.json
#   https://comet.feels.legal/stream/series/<tt>:<season>[:<episode>].json
#   https://torrentio.strem.fun/stream/series/<tt>:<season>.json
#   https://api.torbox.app/v1/api/torrents/...
#
# Safe to re-run: a JSON state file records which shows are done, failed or
# skipped for space, the resolved IMDb id, and existing destination files are
# skipped.
#
# Run on the NAS as root:
#   nix shell nixpkgs#python3 nixpkgs#ffmpeg-headless nixpkgs#yt-dlp nixpkgs#curl \
#     -c python3 /var/lib/cartoon-channel/cartoon_fetch.py \
#     --catalogue /var/lib/cartoon-channel/catalogue.csv
#
# Examples:
#   cartoon_fetch.py --catalogue catalogue.csv --dry-run
#   cartoon_fetch.py --catalogue catalogue.csv --report
#   cartoon_fetch.py --catalogue catalogue.csv --only 'Naruto' --max-active 1
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import unicodedata
import uuid
from pathlib import Path

DEFAULT_STATE = "/var/lib/cartoon-channel/fetch-state.json"
DEFAULT_KEY_FILE = "/run/secrets/torbox_api_key"
DEFAULT_SHOWS_ROOT = "/media/Videos/Shows"
DEFAULT_STAGING = "/media/.cartoon-staging"

CINEMETA_API = "https://v3-cinemeta.strem.io/catalog/series/top/search="
COMET_API = "https://comet.feels.legal/stream/series/"
TORRENTIO_API = "https://torrentio.strem.fun/stream/series/"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
TORBOX_API = "https://api.torbox.app/v1/api/torrents"
POLL_SECONDS = 60
STALL_LIMIT = 6 * 3600
TOTAL_LIMIT = 48 * 3600
KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB
VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".avi", ".ts"}
# Legacy containers are almost always Xvid/DivX, which the copy-only channel rejects.
LEGACY_VIDEO_EXTS = {".avi", ".wmv", ".mpg", ".mpeg", ".flv"}
MIN_FILE_SIZE = 20 * MIB
# A specials reel or a movie pack is not a season; skip it and try the next candidate.
MIN_TORRENT_FILES = 6
# Candidate sets explored per show before falling back to YouTube.
MAX_CANDIDATE_GROUPS = 5
MIN_TORRENT_SIZE = 200 * MIB
MAX_TORRENT_SIZE = 150 * GIB
TERMINAL = {"cloud", "done", "failed", "skipped_space"}
# Sony BRAVIA 7 (XR70) panel decodes 8-bit H.264 and Main/Main10 HEVC in
# 4:2:0 only. Hi10P and 4:2:2/4:4:4 would need a transcode the channel refuses.
TV_H264_PIX_FMTS = {"yuv420p", "yuvj420p"}
TV_HEVC_PIX_FMTS = {"yuv420p", "yuv420p10le"}

# 2160p/4k are a disk-space guard; the rest cannot be stream-copied as
# H.264/HEVC into the channel.
REJECT_TOKENS = {
    "2160p",
    "4k",
    "xvid",
    "divx",
    "mpeg2",
    "av1",
    "vc1",
    "ost",
    "soundtrack",
    "specials",
    "movie",
    "filme",
    "ova",
    "oad",
    "recap",
    "compilation",
}
# Filled from the catalogue: a pack that names another catalogued show is a
# multi-show bundle and must not land in this show's folder.
ALL_TITLES = set()
FOREIGN_TOKENS = {
    "ita", "italian", "french", "vf", "vostfr", "german", "ger", "deutsch",
    "spanish", "latino", "castellano", "rus", "russian", "portuguese",
    "polish", "hindi", "ukr", "ukrainian", "cze", "czech",
}
ENGLISH_TOKENS = {"eng", "english", "dual", "multi"}
FOREIGN_GROUP_RE = re.compile(
    r"(?i)(retro[._ -]?trio|dubbing|lektor|dublowanie|teamhd|tsundere|t3kashi|"
    r"\badn\b|\brus\b|\bukr\b|\bcz\b|\bpl\b)"
)

YT_FORMAT = (
    "bv*[vcodec^=avc1][height<=1080]+ba[acodec^=mp4a]"
    "/b[vcodec^=avc1][height<=1080]"
)
YOUTUBE_PLAYLIST_FILTER = "EgIQAw%253D%253D"

FFPROBE = "ffprobe"
YTDLP = shutil.which("yt-dlp") or "yt-dlp"
CURL = "curl"

NORMALIZE_RE = re.compile(r"[^a-z0-9]+")
YEAR_RE = re.compile(r"\d{4}")
EP_RE = re.compile(r"[Ss](\d{1,2})[ ._-]?[Ee](\d{1,3})")
CROSS_RE = re.compile(r"\b(\d{1,2})x(\d{2,3})\b")
FOLDER_SEASON_RE = re.compile(r"(?i)season[ ._-]?(\d{1,2})")
FOLDER_EP_RE = re.compile(r"(?i)(?:\be|\bep|episode)[ ._-]?(\d{1,3})")
DASH_EP_RE = re.compile(r" - (\d{2,3})\b")
ABS_EP_RE = re.compile(r"(?:^|[ ._\[-])(\d{2,4})(?=[ ._\]-]|v\d|$)")
SEGMENT_RE = re.compile(r"[Ss]\d+[Ee]\d+([ab])\b")
CLOUD_MODE = False
SKIP_FILE_RE = re.compile(
    r"(?i)sample|trailer|featurette|extras?\b|ncop|nced|creditless"
)
SEASON_ONE_RE = re.compile(r"[Ss]01[Ee](\d{2,3})")
FOLDER_YEAR_RE = re.compile(r"\(\d{4}\)$")
HASH_RE = re.compile(r"[0-9a-f]{40}")
MAX_SEASON_PROBE = 10
MAX_EPISODE_PROBE = 30
EPISODE_MISS_LIMIT = 3
CACHE_QUERY_BATCH = 50

REQUIRED_COLUMNS = {
    "show", "year", "role", "query", "exclude", "scope", "anime", "format_min",
}
TIER_ONE = {
    "WK-SERIAL", "FRI-SERIAL", "SAT-FAV", "FAMILY-NIGHT", "SAT-AM-1", "SAT-AM-2",
    "TOON-1", "TOON-2", "TOON-3", "TOON-4", "TOON-5",
    "SUN-1", "SUN-2", "SUN-3",
}

API_KEY = ""


def die(message):
    print(message, file=sys.stderr)
    raise SystemExit(2)


def folder_name(show, year):
    result = show.replace(":", " -").replace("?", "").replace("/", "-")
    if FOLDER_YEAR_RE.search(result):
        return result
    return f"{result} ({year})"


def is_anime(row):
    return str(row.get("anime") or "N").strip().upper() == "Y"


def normalize(text):
    # Strip accents first: "Pokémon" must match a release named "Pokemon",
    # not degrade to "pok mon" once the separator rule runs.
    lowered = unicodedata.normalize("NFKD", (text or "").lower())
    stripped = "".join(
        char for char in lowered if not unicodedata.combining(char)
    )
    stripped = stripped.replace("'", "").replace("’", "")
    return NORMALIZE_RE.sub(" ", stripped).strip()


def natural_key(text):
    parts = re.split(r"(\d+)", (text or "").lower())
    return [(1, int(part)) if part.isdigit() else (0, part) for part in parts]


def map_episode(name):
    text = name or ""
    match = EP_RE.search(text)
    if match:
        return int(match.group(1)), int(match.group(2))
    match = CROSS_RE.search(text)
    if match:
        return int(match.group(1)), int(match.group(2))
    parts = [part for part in re.split(r"[\\/]+", text) if part]
    if not parts:
        return None
    basename = parts[-1]
    for folder in reversed(parts[:-1]):
        season_match = FOLDER_SEASON_RE.search(folder)
        if not season_match:
            continue
        episode_match = FOLDER_EP_RE.search(basename) or DASH_EP_RE.search(basename)
        if episode_match:
            return int(season_match.group(1)), int(episode_match.group(1))
    for abs_match in ABS_EP_RE.finditer(basename):
        number = int(abs_match.group(1))
        if 1930 <= number <= 2029:
            continue
        if number in (480, 576, 720, 1080):
            continue
        return 1, number
    return None


def season_numbers(title):
    text = normalize(title)
    seasons = set()
    for match in re.finditer(r"\bs(\d{2})\b", text):
        seasons.add(int(match.group(1)))
    for match in re.finditer(r"\bseason (\d{1,2})\b", text):
        seasons.add(int(match.group(1)))
    return seasons


def has_season_range(text):
    return bool(
        re.search(r"\bs\d{2} s\d{2}\b", text)
        or re.search(r"\bseason \d{1,2} \d{1,2}\b", text)
    )


def single_season(title):
    text = normalize(title)
    if "complete" in text.split() or has_season_range(text):
        return None
    seasons = season_numbers(title)
    if len(seasons) == 1:
        return next(iter(seasons))
    return None


def season_scope(scope):
    match = re.search(r"S(\d{2})-S(\d{2})", scope or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def episode_cap(scope):
    match = re.search(r"E(\d{3})-E(\d{3})", scope or "")
    if not match:
        return None
    return int(match.group(2)) - int(match.group(1)) + 1


def title_matches(query, exclude, raw_title):
    title = normalize(raw_title)
    tokens = set(title.split())
    for token in normalize(query).split():
        if YEAR_RE.fullmatch(token):
            continue
        if token == "dub":
            continue
        if token not in tokens:
            return False
    for phrase in (exclude or "").split("|"):
        normalized = normalize(phrase)
        if normalized and normalized in title:
            return False
    return True


def names_other_show(row, title):
    # A release that names a second catalogued show is a multi-show bundle:
    # the extra series would be placed into this show's folder.
    own = normalize(row.get("show") or "")
    padded = f" {title} "
    for other in ALL_TITLES:
        if other == own or len(other) < 8:
            continue
        if other in own or own in other:
            continue
        if f" {other} " in padded:
            return other
    return ""


def candidate_ok(row, cand):
    title = normalize(cand["raw_title"])
    tokens = set(title.split())
    if not title_matches(
        row.get("query") or "", row.get("exclude") or "", cand["raw_title"]
    ):
        return False
    if names_other_show(row, title):
        return False
    if tokens & REJECT_TOKENS:
        return False
    if cand["size"] < MIN_TORRENT_SIZE or cand["size"] > MAX_TORRENT_SIZE:
        return False
    if (tokens & FOREIGN_TOKENS) and not (tokens & ENGLISH_TOKENS):
        return False
    if is_anime(row) and not (tokens & ENGLISH_TOKENS):
        return False
    return True


def candidate_score(row, cand):
    title = normalize(cand["raw_title"])
    tokens = set(title.split())
    score = 0.0
    if cand["cached"]:
        score += 100
    # English audio is the channel's first requirement. Explicit English
    # release labels rank ahead of untagged or foreign dub packs; the codec
    # gate still verifies the real stream tags before linking.
    if tokens & {"eng", "english"}:
        score += 25
    if tokens & (FOREIGN_TOKENS - ENGLISH_TOKENS):
        score -= 20
    if FOREIGN_GROUP_RE.search(cand["raw_title"]):
        score -= 60
    if "complete" in tokens or has_season_range(title):
        score += 40
    if "1080p" in tokens:
        score += 30
    elif "720p" in tokens:
        score += 20
    elif tokens & {"480p", "576p", "dvd", "dvdrip", "sd"}:
        score += 5
    if tokens & {"x264", "h264", "avc"}:
        score += 15
    if tokens & {"x265", "h265", "hevc"}:
        score += 10
    year = str(row.get("year") or "").strip()
    if year and year in tokens:
        score += 20
    if is_anime(row) and (tokens & {"dub", "dual"}):
        score += 20
    if tokens & {"flac", "dts", "truehd", "opus", "lpcm", "pcm"}:
        score -= 30
    letters = [char for char in cand["raw_title"] if char.isalpha()]
    if letters and sum(ord(char) > 127 for char in letters) / len(letters) > 0.3:
        # Cyrillic or CJK release names are almost always a dub the audio gate
        # will reject; keep them as a fallback, but behind English candidates.
        score -= 40
    seeders = cand.get("seeders") or cand.get("last_known_seeders") or 0
    score += min(seeders, 50) / 5
    return score


def candidate_from_torrent(torrent):
    try:
        return {
            "hash": str(torrent.get("hash") or ""),
            "raw_title": str(torrent.get("raw_title") or ""),
            "magnet": str(torrent.get("magnet") or ""),
            "size": int(torrent.get("size") or 0),
            "seeders": int(
                torrent.get("last_known_seeders") or torrent.get("seeders") or 0
            ),
            "cached": bool(torrent.get("cached")),
        }
    except (TypeError, ValueError):
        return None


CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
SINGLE_EPISODE_RE = re.compile(r"\bS\d{1,2}E\d{1,3}\b", re.I)
PACK_RE = re.compile(r"season|complete|series|collection", re.I)


def usable_release(name):
    """Reject releases that cannot fill a rotation slot.

    A foreign voice-over pack (Cyrillic label, no ENG marker) or a single
    episode torrent never becomes a season on this channel; both used to be
    submitted and deleted after the transfer, which is waste.
    """
    lower = (name or "").lower()
    if CYRILLIC_RE.search(name or "") and "eng" not in lower:
        return False
    if SINGLE_EPISODE_RE.search(name or "") and not PACK_RE.search(name or ""):
        return False
    return True


def rank_candidates(row, torrents):
    ranked = []
    for torrent in torrents or []:
        cand = candidate_from_torrent(torrent)
        if cand is None or not cand["magnet"] or not cand["raw_title"]:
            continue
        if not candidate_ok(row, cand):
            continue
        if not usable_release(cand["raw_title"]):
            continue
        cand["score"] = candidate_score(row, cand)
        cand["key"] = cand["hash"] or cand["raw_title"]
        ranked.append(cand)
    ranked.sort(key=lambda item: (-item["score"], item["size"]))
    return ranked


def build_units(row, ranked):
    units = []
    used = set()
    groups = 0
    while groups < MAX_CANDIDATE_GROUPS:
        anchor = None
        for cand in ranked:
            if cand["key"] not in used:
                anchor = cand
                break
        if anchor is None:
            break
        group = [anchor]
        used.add(anchor["key"])
        season = single_season(anchor["raw_title"])
        if season is not None:
            allowed = season_scope(row.get("scope") or "")
            seen = sorted(
                {number for cand in ranked for number in season_numbers(cand["raw_title"])}
            )
            for other in seen:
                if other == season:
                    continue
                if allowed and not (allowed[0] <= other <= allowed[1]):
                    continue
                for cand in ranked:
                    if cand["key"] in used:
                        continue
                    if single_season(cand["raw_title"]) != other:
                        continue
                    group.append(cand)
                    used.add(cand["key"])
                    break
        units.extend(group)
        groups += 1
    return units


def load_state(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except OSError as exc:
        die(f"cannot read state file {path}: {exc.strerror}")
    except json.JSONDecodeError:
        die(f"state file {path} is not valid JSON")
    if not isinstance(state, dict):
        die(f"state file {path} is not a JSON object")
    return state


def save_state(path, state):
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    temp = os.path.join(directory, f".{os.path.basename(path)}.{os.getpid()}.tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def entry_for(state, show):
    entry = state.get(show)
    if not isinstance(entry, dict):
        entry = {}
        state[show] = entry
    entry.setdefault("status", "pending")
    entry.setdefault("source", "")
    entry.setdefault("imdb_id", "")
    for key in ("tried_hashes", "torrent_ids", "log"):
        if not isinstance(entry.get(key), list):
            entry[key] = []
    for key in ("files_ok", "files_failed", "bytes"):
        if not isinstance(entry.get(key), int):
            entry[key] = 0
    return entry


def log_line(entry, message):
    print(message, flush=True)
    entry["log"].append(message)
    del entry["log"][:-20]


def api_call(method, url, body=None, content_type=None):
    # The edge in front of api.torbox.app answers 403 to the default urllib agent.
    headers = {"Authorization": f"Bearer {API_KEY}", "User-Agent": USER_AGENT}
    if content_type:
        headers["Content-Type"] = content_type
    for attempt in range(4):
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                payload = response.read()
            break
        except urllib.error.HTTPError as exc:
            if (exc.code == 429 or 500 <= exc.code < 600) and attempt < 3:
                time.sleep(30)
                continue
            raise RuntimeError(f"HTTP {exc.code} from {url}")
        except urllib.error.URLError as exc:
            raise RuntimeError(f"cannot reach {url}: {exc.reason}")
    try:
        return json.loads(payload.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(f"invalid JSON from {url}")


class HttpStatusError(RuntimeError):
    def __init__(self, code, url):
        super().__init__(f"HTTP {code} from {url}")
        self.code = code


def get_json(url, timeout=60):
    # Comet and Torrentio answer 403 to the default urllib agent.
    request = urllib.request.Request(
        url,
        method="GET",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
    except urllib.error.HTTPError as exc:
        raise HttpStatusError(exc.code, url)
    except urllib.error.URLError as exc:
        raise RuntimeError(f"cannot reach {url}: {exc.reason}")
    try:
        return json.loads(payload.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(f"invalid JSON from {url}")


def cinemeta_search(query):
    url = CINEMETA_API + urllib.parse.quote(query, safe="") + ".json"
    payload = get_json(url)
    metas = payload.get("metas")
    return metas if isinstance(metas, list) else []


def pick_imdb(row, metas):
    year = str(row.get("year") or "").strip()
    matches = []
    for meta in metas or []:
        identifier = str(meta.get("id") or "")
        if not identifier.startswith("tt"):
            continue
        name = str(meta.get("name") or "")
        if not title_matches(row.get("query") or "", row.get("exclude") or "", name):
            continue
        matches.append(meta)
    if not matches:
        return None
    for meta in matches:
        start = str(meta.get("releaseInfo") or "").split("-")[0].strip()
        if start == year:
            return str(meta["id"])
    return str(matches[0]["id"])


def stream_hash(stream):
    value = str(stream.get("infoHash") or "").strip().lower()
    return value if HASH_RE.fullmatch(value) else ""


def stream_release(stream):
    hints = stream.get("behaviorHints") or {}
    filename = str(hints.get("filename") or "").strip()
    if filename:
        return filename
    title = str(stream.get("title") or "").strip()
    if title:
        return title.splitlines()[0].strip()
    return str(stream.get("name") or "").strip()


def comet_streams(imdb_id, season, episode=None):
    path = f"{imdb_id}:{season}"
    if episode is not None:
        path += f":{episode}"
    payload = get_json(COMET_API + path + ".json")
    streams = payload.get("streams")
    return streams if isinstance(streams, list) else []


def torrentio_streams(imdb_id, season):
    payload = get_json(TORRENTIO_API + f"{imdb_id}:{season}.json")
    streams = payload.get("streams")
    return streams if isinstance(streams, list) else []


def check_cached(hashes):
    unique = [value for value in dict.fromkeys(hashes) if value]
    cached = {}
    for start in range(0, len(unique), CACHE_QUERY_BATCH):
        batch = unique[start:start + CACHE_QUERY_BATCH]
        query = urllib.parse.urlencode({"hash": ",".join(batch), "format": "list"})
        payload = api_call("GET", TORBOX_API + "/checkcached?" + query)
        data = payload.get("data")
        if isinstance(data, dict):
            data = data.get("torrents") or data.get("data") or []
        if not isinstance(data, list):
            continue
        for item in data:
            value = str(item.get("hash") or "").strip().lower()
            if not value:
                continue
            try:
                size = int(item.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            cached[value] = {
                "name": str(item.get("name") or "").strip(),
                "size": size,
            }
    return cached


def magnet_link(hash_value, release):
    return (
        "magnet:?xt=urn:btih:"
        + hash_value
        + "&dn="
        + urllib.parse.quote(release, safe="")
    )


def candidate_items(streams, cached):
    items = []
    for stream in streams or []:
        value = stream_hash(stream)
        info = cached.get(value) if value else None
        if info is None:
            continue
        release = info["name"] or stream_release(stream)
        if not release:
            continue
        items.append(
            {
                "hash": value,
                "raw_title": release,
                "magnet": magnet_link(value, release),
                "size": info["size"],
                "last_known_seeders": 0,
                "cached": True,
            }
        )
    return items


def cached_candidates(row, streams):
    streams = streams or []
    cached = check_cached([stream_hash(stream) for stream in streams])
    if not cached:
        return []
    return rank_candidates(row, candidate_items(streams, cached))


def collect_episode_streams(imdb_id, season):
    # Per-episode releases are probed in order; three empty answers in a row
    # mean the season has no more episodes to list.
    collected = []
    misses = 0
    for episode in range(1, MAX_EPISODE_PROBE + 1):
        try:
            streams = comet_streams(imdb_id, season, episode)
        except RuntimeError:
            streams = []
        if streams:
            misses = 0
            collected.extend(streams)
        else:
            misses += 1
            if misses >= EPISODE_MISS_LIMIT:
                break
    return collected


def season_candidates(row, imdb_id, season):
    # Order: Comet season pack, then Comet single episodes when the pack yields
    # nothing usable, then Torrentio when Comet has no streams at all.
    try:
        pack = comet_streams(imdb_id, season)
    except RuntimeError:
        pack = None
    candidates = cached_candidates(row, pack or [])
    if candidates:
        return candidates
    if pack is not None and not CLOUD_MODE:
        episodes = collect_episode_streams(imdb_id, season)
        candidates = cached_candidates(row, episodes)
        if candidates:
            return candidates
    try:
        fallback = torrentio_streams(imdb_id, season)
    except RuntimeError:
        fallback = []
    return cached_candidates(row, fallback)


def season_has_streams(imdb_id, season):
    try:
        if comet_streams(imdb_id, season):
            return True
    except RuntimeError:
        pass
    try:
        return bool(torrentio_streams(imdb_id, season))
    except RuntimeError:
        return False


def resolve_seasons(row, imdb_id):
    scope = season_scope(row.get("scope") or "")
    if scope:
        return list(range(scope[0], scope[1] + 1))
    seasons = []
    misses = 0
    for season in range(1, MAX_SEASON_PROBE + 1):
        if season_has_streams(imdb_id, season):
            misses = 0
            seasons.append(season)
        else:
            misses += 1
            if misses >= 2:
                break
    return seasons


def discover_candidates(row, imdb_id):
    found = {}
    for season in resolve_seasons(row, imdb_id):
        for cand in season_candidates(row, imdb_id, season):
            found.setdefault(cand["key"], cand)
    return list(found.values())


def order_candidates(candidates):
    return sorted(candidates, key=lambda item: (-item["score"], item["size"]))


def create_torrent(magnet, name):
    boundary = uuid.uuid4().hex
    fields = {"magnet": magnet, "seed": "3", "allow_zip": "false", "name": name}
    chunks = []
    for field, value in fields.items():
        chunks.append(f"--{boundary}\r\n")
        chunks.append(f'Content-Disposition: form-data; name="{field}"\r\n\r\n')
        chunks.append(f"{value}\r\n")
    chunks.append(f"--{boundary}--\r\n")
    body = "".join(chunks).encode("utf-8")
    return api_call(
        "POST",
        TORBOX_API + "/createtorrent",
        body=body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )


def list_torrents():
    """Every torrent in the account.

    The endpoint caps a page at 1000 items and answers no total, so keep
    asking with an offset until a short page arrives. A single page made
    lookups miss everything past the first thousand: reuse-by-hash and the
    link phase then treated a present torrent as deleted.
    """
    page_size = 1000
    collected = []
    offset = 0
    while True:
        payload = api_call(
            "GET",
            TORBOX_API + f"/mylist?bypass_cache=true&offset={offset}&limit={page_size}",
        )
        data = payload.get("data")
        if not isinstance(data, list):
            if isinstance(data, dict):
                for key in ("torrents", "data"):
                    inner = data.get(key)
                    if isinstance(inner, list):
                        data = inner
                        break
            if not isinstance(data, list):
                break
        collected.extend(data)
        if len(data) < page_size:
            break
        offset += page_size
    return collected


def request_link(torrent_id, file_id):
    query = urllib.parse.urlencode(
        {"token": API_KEY, "torrent_id": torrent_id, "file_id": file_id}
    )
    payload = api_call("GET", TORBOX_API + "/requestdl?" + query)
    data = payload.get("data")
    if not isinstance(data, str) or not data.startswith("http"):
        raise RuntimeError("requestdl returned no URL")
    return data


def delete_torrent(torrent_id):
    body = json.dumps(
        {"torrent_id": torrent_id, "operation": "delete"}
    ).encode("utf-8")
    api_call(
        "POST",
        TORBOX_API + "/controltorrent",
        body=body,
        content_type="application/json",
    )


def submit_torrent(candidate, name):
    try:
        payload = create_torrent(candidate["magnet"], name)
    except RuntimeError as exc:
        return None, str(exc)
    if not payload.get("success"):
        return None, str(payload.get("detail") or "createtorrent returned success=false")
    data = payload.get("data")
    if isinstance(data, dict) and data.get("torrent_id") is not None:
        return data["torrent_id"], None
    if isinstance(data, (int, str)) and str(data).isdigit():
        return data, None
    return None, "createtorrent returned no torrent_id"


def audio_languages(path):
    """Language tags on the audio streams of one file.

    Returns an empty set when nothing is tagged, which the caller treats as
    unknown rather than as a foreign dub.
    """
    try:
        result = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries",
             "stream=codec_type:stream_tags=language", "-of", "json", str(path)],
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return set()
    if result.returncode != 0:
        return set()
    try:
        streams = json.loads(result.stdout or "{}").get("streams") or []
    except json.JSONDecodeError:
        return set()
    languages = {
        str((stream.get("tags") or {}).get("language") or "").lower()
        for stream in streams
        if stream.get("codec_type") == "audio"
    }
    languages.discard("")
    return languages


def codec_gate(path, anime, max_seconds=None, min_height=None):
    try:
        result = subprocess.run(
            [
                FFPROBE,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name,profile,pix_fmt:stream_tags=language:format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    if result.returncode != 0:
        return False
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return False
    streams = payload.get("streams") or []
    videos = [stream for stream in streams if stream.get("codec_type") == "video"]
    audios = [stream for stream in streams if stream.get("codec_type") == "audio"]
    if not videos or not audios:
        return False
    video = videos[0]
    video_codec = video.get("codec_name")
    pix_fmt = str(video.get("pix_fmt") or "")
    if video_codec == "h264":
        if pix_fmt not in TV_H264_PIX_FMTS:
            return False
    elif video_codec == "hevc":
        if pix_fmt not in TV_HEVC_PIX_FMTS:
            return False
    else:
        return False
    height = int(video.get("height") or 0)
    if min_height and height and height < min_height:
        # Below the floor the catalogue is supposed to keep: a 360p rip is
        # worse than waiting for a better pack.
        return False
    tags = {
        str((stream.get("tags") or {}).get("language") or "").lower()
        for stream in audios
    }
    tags.discard("")
    if tags and not (tags & {"eng", "en"}):
        # Every track carries a language and none of them is English. This
        # includes an und-only pack: unknown is not proof of English.
        return False
    tagged = [
        stream
        for stream in audios
        if str((stream.get("tags") or {}).get("language") or "").lower()
        in {"eng", "en"}
    ]
    if tagged:
        chosen = tagged[0]
    else:
        if anime and len(audios) >= 2:
            return False
        chosen = audios[0]
    if max_seconds is not None:
        try:
            duration = float(payload.get("format", {}).get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0
        if duration > max_seconds:
            # A feature film in a 22-minute show pack is not an episode.
            return False
    return chosen.get("codec_name") in {"aac", "ac3", "eac3", "mp3"}


def kept_files(torrent):
    kept = []
    for item in torrent.get("files") or []:
        name = str(item.get("name") or "")
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if Path(name).suffix.lower() not in VIDEO_EXTS:
            continue
        if size < MIN_FILE_SIZE:
            continue
        if SKIP_FILE_RE.search(os.path.basename(name.replace("\\", "/"))):
            continue
        kept.append(item)
    return kept


def pull_torrent(args, row, torrent, entry):
    torrent_id = torrent.get("id")
    files = kept_files(torrent)
    if not files:
        log_line(entry, f"{row['show']}: no usable files in torrent {torrent_id}")
        return 1, 0, 0
    if len(files) < MIN_TORRENT_FILES:
        log_line(
            entry,
            f"{row['show']}: torrent {torrent_id} has {len(files)} files "
            f"(minimum {MIN_TORRENT_FILES}), next candidate",
        )
        return 1, 0, 0
    legacy = sum(
        1
        for item in files
        if Path(str(item.get("name") or "")).suffix.lower() in LEGACY_VIDEO_EXTS
    )
    if legacy * 2 > len(files):
        log_line(
            entry,
            f"{row['show']}: torrent {torrent_id} is {legacy}/{len(files)} "
            "legacy containers; next candidate",
        )
        return 1, 0, 0
    mapped = []
    for item in files:
        episode = map_episode(str(item.get("name") or ""))
        if episode:
            mapped.append((item, episode))
    if not mapped:
        ordered = sorted(
            files, key=lambda item: natural_key(str(item.get("name") or ""))
        )
        mapped = [(item, (1, index)) for index, item in enumerate(ordered, 1)]
    allowed = season_scope(row.get("scope") or "")
    if allowed:
        mapped = [
            (item, episode)
            for item, episode in mapped
            if allowed[0] <= episode[0] <= allowed[1]
        ]
    cap = episode_cap(row.get("scope") or "")
    if cap:
        mapped.sort(key=lambda pair: (pair[1][0], pair[1][1]))
        mapped = mapped[:cap]
    folder = folder_name(row["show"], int(row["year"]))
    anime = is_anime(row)
    os.makedirs(args.staging, exist_ok=True)
    attempted = 0
    passed = 0
    total_bytes = 0
    for item, (season, episode) in mapped:
        name = str(item.get("name") or "")
        basename = os.path.basename(name.replace("\\", "/"))
        suffix = ""
        segment = SEGMENT_RE.search(basename)
        if segment:
            suffix = segment.group(1)
        extension = Path(name).suffix.lower()
        season_dir = os.path.join(args.shows_root, folder, f"Season {season:02d}")
        destination = os.path.join(
            season_dir, f"{folder} - S{season:02d}E{episode:02d}{suffix}{extension}"
        )
        if os.path.exists(destination):
            continue
        attempted += 1
        staged = os.path.join(args.staging, f"{torrent_id}_{item.get('id')}.part")
        try:
            url = request_link(torrent_id, item.get("id"))
        except RuntimeError as exc:
            log_line(entry, f"{row['show']}: requestdl failed: {exc}")
            entry["files_failed"] += 1
            continue
        result = subprocess.run(
            [
                CURL,
                "-fL",
                "--retry",
                "5",
                "--retry-delay",
                "10",
                "-C",
                "-",
                "-o",
                staged,
                url,
            ],
            check=False,
        )
        if result.returncode != 0 or not os.path.exists(staged):
            log_line(entry, f"{row['show']}: download failed for {basename}")
            if os.path.exists(staged):
                os.unlink(staged)
            entry["files_failed"] += 1
            continue
        if not codec_gate(staged, anime):
            log_line(entry, f"{row['show']}: codec gate rejected {basename}")
            os.unlink(staged)
            entry["files_failed"] += 1
            continue
        size = os.path.getsize(staged)
        os.makedirs(season_dir, exist_ok=True)
        os.replace(staged, destination)
        passed += 1
        total_bytes += size
        entry["files_ok"] += 1
        entry["bytes"] += size
        log_line(
            entry,
            f"{row['show']}: placed {os.path.basename(destination)} "
            f"({size / MIB:.0f} MiB)",
        )
    return attempted, passed, total_bytes


def ytdlp_available():
    return shutil.which("yt-dlp") is not None


def ytdlp_json(extra):
    if not ytdlp_available():
        raise RuntimeError("yt-dlp not installed")
    result = subprocess.run(
        [YTDLP, "--flat-playlist", "-J", *extra],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return {}
    try:
        return json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return {}


def duration_bounds(row):
    try:
        minutes = int(str(row.get("format_min") or "22").strip())
    except ValueError:
        minutes = 22
    if minutes <= 7:
        return 240, 600
    return 600, 1800


def duration_ok(entry, bounds):
    duration = entry.get("duration")
    if duration is None:
        return False
    try:
        duration = float(duration)
    except (TypeError, ValueError):
        return False
    return bounds[0] <= duration <= bounds[1]


def video_url(entry):
    url = str(entry.get("url") or "")
    if url.startswith("http"):
        return url
    identifier = entry.get("id")
    if identifier:
        return f"https://www.youtube.com/watch?v={identifier}"
    return ""


def existing_episodes(directory):
    highest = 0
    if not os.path.isdir(directory):
        return 0
    for name in os.listdir(directory):
        match = SEASON_ONE_RE.search(name)
        if match:
            highest = max(highest, int(match.group(1)))
    return highest


def youtube_fallback(args, job):
    row = job.row
    entry = job.entry
    query = (row.get("query") or "").strip() or row["show"]
    bounds = duration_bounds(row)
    search_url = (
        "https://www.youtube.com/results?search_query="
        + urllib.parse.quote(query + " full episodes")
        + "&sp="
        + YOUTUBE_PLAYLIST_FILTER
    )
    try:
        listing = ytdlp_json(["--playlist-end", "10", search_url])
    except RuntimeError as exc:
        log_line(entry, f"{row['show']}: YouTube fallback unavailable ({exc})")
        return 0
    playlists = []
    for item in listing.get("entries") or []:
        if item.get("_type") != "playlist":
            continue
        title = str(item.get("title") or "")
        if not title_matches(
            row.get("query") or "", row.get("exclude") or "", title
        ):
            continue
        url = str(item.get("url") or "")
        if not url.startswith("http"):
            identifier = item.get("id")
            if not identifier:
                continue
            url = f"https://www.youtube.com/playlist?list={identifier}"
        playlists.append((title, url))
    options = []
    for title, url in playlists:
        detail = ytdlp_json([url])
        episodes = [
            item for item in detail.get("entries") or [] if duration_ok(item, bounds)
        ]
        if episodes:
            options.append((len(episodes), title, episodes))
    if not options or max(option[0] for option in options) < 5:
        fallback = ytdlp_json(
            ["--playlist-end", "20", f"ytsearch20:{query} full episodes"]
        )
        episodes = [
            item
            for item in fallback.get("entries") or []
            if duration_ok(item, bounds)
            and title_matches(
                row.get("query") or "",
                row.get("exclude") or "",
                str(item.get("title") or ""),
            )
        ]
        if episodes:
            options.append((len(episodes), "ytsearch20", episodes))
    if not options:
        log_line(entry, f"{job.show}: no YouTube playlist found")
        return 0
    count, title, episodes = max(options, key=lambda option: option[0])
    if count < 5:
        log_line(
            entry,
            f"{job.show}: YouTube playlist {title!r} has only {count} usable episodes",
        )
        return 0
    staging_dir = os.path.join(args.staging, "youtube-" + uuid.uuid4().hex)
    os.makedirs(staging_dir, exist_ok=True)
    folder = job.folder
    season_dir = os.path.join(args.shows_root, folder, "Season 01")
    next_episode = existing_episodes(season_dir)
    anime = is_anime(row)
    landed = 0
    try:
        for item in episodes:
            url = video_url(item)
            if not url:
                continue
            before = set(os.listdir(staging_dir))
            result = subprocess.run(
                [
                    YTDLP,
                    "-f",
                    YT_FORMAT,
                    "--merge-output-format",
                    "mp4",
                    "--no-playlist",
                    "-o",
                    os.path.join(staging_dir, "%(id)s.%(ext)s"),
                    url,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            produced = sorted(set(os.listdir(staging_dir)) - before)
            if result.returncode != 0 or not produced:
                continue
            source = os.path.join(staging_dir, produced[0])
            if not codec_gate(source, anime):
                os.unlink(source)
                entry["files_failed"] += 1
                continue
            next_episode += 1
            size = os.path.getsize(source)
            os.makedirs(season_dir, exist_ok=True)
            destination = os.path.join(
                season_dir, f"{folder} - S01E{next_episode:02d}.mp4"
            )
            os.replace(source, destination)
            landed += 1
            entry["files_ok"] += 1
            entry["bytes"] += size
            log_line(
                entry, f"{job.show}: placed {os.path.basename(destination)} (youtube)"
            )
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)
    return landed


class Job:
    def __init__(self, row, entry):
        self.row = row
        self.entry = entry
        self.show = row["show"]
        self.folder = folder_name(row["show"], int(row["year"]))
        self.units = None
        self.position = 0
        self.inflight = 0
        self.ok = 0
        self.failed = 0
        self.dead = False

    def peek(self):
        if self.units is None or self.position >= len(self.units):
            return None
        return self.units[self.position]

    def take(self):
        unit = self.peek()
        if unit is not None:
            self.position += 1
        return unit

    def exhausted(self):
        return (
            self.units is not None
            and self.position >= len(self.units)
            and self.inflight == 0
        )


class Active:
    def __init__(self, job, candidate, torrent_id, submitted_at):
        self.job = job
        self.candidate = candidate
        self.torrent_id = torrent_id
        self.submitted_at = submitted_at
        self.stalled_since = None


def prepare_job(args, job, state):
    row = job.row
    query = (row.get("query") or "").strip() or job.show
    imdb_id = str(job.entry.get("imdb_id") or "")
    if not imdb_id:
        try:
            imdb_id = pick_imdb(row, cinemeta_search(query))
        except RuntimeError as exc:
            log_line(job.entry, f"{job.show}: Cinemeta lookup failed: {exc}")
            job.dead = True
            return
        if imdb_id:
            job.entry["imdb_id"] = imdb_id
            save_state(args.state, state)
    if not imdb_id:
        log_line(job.entry, f"{job.show}: no Cinemeta match")
        job.units = []
        return
    try:
        discovered = discover_candidates(row, imdb_id)
    except RuntimeError as exc:
        log_line(job.entry, f"{job.show}: discovery failed: {exc}")
        job.dead = True
        return
    tried = {str(item) for item in job.entry["tried_hashes"]}
    discovered = [cand for cand in discovered if cand["key"] not in tried]
    job.units = build_units(row, order_candidates(discovered))
    if not discovered:
        log_line(job.entry, f"{job.show}: no cached candidate accepted")


def finalize_job(args, job, state):
    entry = job.entry
    if job.ok > 0:
        # In cloud mode the indexer owns the terminal transition: it links the
        # pack from the mount and writes cloud. Overwriting submitted with done
        # here stranded every cloud submission unlinked.
        cloud_pending = getattr(args, "cloud", False) and entry.get("status") in (
            "submitted", "cloud"
        )
        if not cloud_pending:
            entry["status"] = "done"
            entry["source"] = "torbox"
            log_line(
                entry,
                f"{job.show}: done (torbox), {entry['files_ok']} files on disk",
            )
    elif args.no_youtube:
        entry["status"] = "failed"
        log_line(
            entry,
            f"{job.show}: failed (no cached TorBox candidate; YouTube disabled)",
        )
    else:
        landed = youtube_fallback(args, job)
        if landed >= 5:
            entry["status"] = "done"
            entry["source"] = "youtube"
            log_line(entry, f"{job.show}: done (youtube), {landed} episodes")
        else:
            entry["status"] = "failed"
            log_line(entry, f"{job.show}: failed ({landed} YouTube episodes)")
    save_state(args.state, state)


def finish_torrent(args, active, key, torrent, state, failure):
    unit = active.pop(key)
    job = unit.job
    job.inflight -= 1
    entry = job.entry
    if failure is None and torrent is not None and getattr(args, "cloud", False):
        files = kept_files(torrent)
        legacy = sum(
            1
            for item in files
            if Path(str(item.get("name") or "")).suffix.lower() in LEGACY_VIDEO_EXTS
        )
        usable = (
            len(files) >= MIN_TORRENT_FILES
            and (legacy * 2 <= len(files))
            and bool(files)
            and usable_release(torrent.get("name") or "")
        )
        if usable:
            # The symlink indexer links and gates the pack from the mount; it
            # expects the torrent to be submitted, then marks the show cloud.
            entry["status"] = "submitted"
            entry["torrent_id"] = unit.torrent_id
            ids = entry.setdefault("torrent_ids", [])
            key = str(unit.torrent_id)
            if key not in [str(value) for value in ids]:
                ids.append(key)
            log_line(
                entry,
                f"{job.show}: torrent {unit.torrent_id} stays in the account; "
                "cloud index will symlink it",
            )
            job.ok += 1
        else:
            job.failed += 1
            log_line(
                entry,
                f"{job.show}: torrent {unit.torrent_id} has {len(files)} files "
                f"({legacy} legacy); not a season pack, next candidate",
            )
            try:
                delete_torrent(unit.torrent_id)
            except RuntimeError as exc:
                print(f"delete torrent {unit.torrent_id} failed: {exc}", file=sys.stderr)
        save_state(args.state, state)
        return
    if failure is None and torrent is not None:
        attempted, passed, _ = pull_torrent(args, job.row, torrent, entry)
        ratio = 1.0 if attempted == 0 else passed / attempted
        if ratio >= 0.8:
            job.ok += 1
            log_line(
                entry,
                f"{job.show}: torrent {key} passed ({passed}/{attempted} files)",
            )
        else:
            job.failed += 1
            log_line(
                entry,
                f"{job.show}: torrent {key} partial ({passed}/{attempted} files); "
                "next candidate",
            )
    else:
        job.failed += 1
        log_line(entry, f"{job.show}: torrent {key} failed ({failure})")
    try:
        delete_torrent(unit.torrent_id)
    except RuntimeError as exc:
        print(
            f"delete torrent {unit.torrent_id} failed: {exc}",
            file=sys.stderr,
            flush=True,
        )
    save_state(args.state, state)


def poll_active(args, active, state):
    try:
        torrents = list_torrents()
    except RuntimeError as exc:
        print(f"mylist failed: {exc}", file=sys.stderr, flush=True)
        return
    by_id = {str(item.get("id")): item for item in torrents}
    now = time.time()
    for key in list(active):
        unit = active[key]
        torrent = by_id.get(key)
        if torrent is None:
            if now - unit.submitted_at >= TOTAL_LIMIT:
                finish_torrent(args, active, key, None, state, "torrent disappeared")
            continue
        state_name = str(torrent.get("download_state") or "").lower()
        if torrent.get("download_finished") and torrent.get("download_present"):
            finish_torrent(args, active, key, torrent, state, None)
            continue
        if state_name.startswith("stalled"):
            if unit.stalled_since is None:
                unit.stalled_since = now
            elif now - unit.stalled_since >= STALL_LIMIT:
                finish_torrent(args, active, key, torrent, state, "stalled")
                continue
        else:
            unit.stalled_since = None
        if now - unit.submitted_at >= TOTAL_LIMIT:
            finish_torrent(
                args, active, key, torrent, state, "unfinished after 48h"
            )


def run_fetch(args, rows, state):
    global API_KEY
    API_KEY = read_key(args.key_file)
    os.makedirs(args.staging, exist_ok=True)
    jobs = []
    for row in rows:
        entry = entry_for(state, row["show"])
        if entry["status"] in TERMINAL and not getattr(args, "revisit", False):
            continue
        jobs.append(Job(row, entry))
    active = {}
    space_low = False
    while jobs or active:
        if not space_low and shutil.disk_usage("/media").free < args.reserve_gib * GIB:
            space_low = True
            remaining = []
            for job in jobs:
                if job.inflight == 0:
                    job.entry["status"] = "skipped_space"
                    log_line(job.entry, f"{job.show}: skipped_space")
                else:
                    remaining.append(job)
            jobs = remaining
            save_state(args.state, state)
        submitted = not space_low
        while submitted and not space_low and jobs and len(active) < args.max_active:
            submitted = False
            for job in list(jobs):
                if len(active) >= args.max_active:
                    break
                if job.dead:
                    continue
                if job.units is None:
                    prepare_job(args, job, state)
                    if job.dead:
                        jobs.remove(job)
                        continue
                unit = job.peek()
                if unit is None:
                    continue
                torrent_id, detail = submit_torrent(unit, job.folder)
                job.take()
                if torrent_id is None:
                    job.failed += 1
                    log_line(
                        job.entry,
                        f"{job.show}: createtorrent failed ({detail}); "
                        "next candidate",
                    )
                    save_state(args.state, state)
                    submitted = True
                    continue
                job.inflight += 1
                job.entry["status"] = "active"
                job.entry["torrent_ids"].append(torrent_id)
                job.entry["tried_hashes"].append(unit["key"])
                active[str(torrent_id)] = Active(job, unit, torrent_id, time.time())
                log_line(
                    job.entry,
                    f"{job.show}: submitted {unit['raw_title']} (id {torrent_id})",
                )
                save_state(args.state, state)
                submitted = True
        for job in list(jobs):
            if job.exhausted():
                jobs.remove(job)
                finalize_job(args, job, state)
        if not jobs and not active:
            break
        if active:
            poll_active(args, active, state)
            if jobs or active:
                time.sleep(POLL_SECONDS)


def read_key(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            key = handle.read().strip()
    except OSError as exc:
        die(f"cannot read TorBox key file {path}: {exc.strerror}")
    if not key:
        die(f"TorBox key file {path} is empty")
    return key


def load_rows(path):
    try:
        with open(path, "r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = reader.fieldnames or []
            missing = REQUIRED_COLUMNS - set(fields)
            if missing:
                die(
                    f"catalogue {path} is missing columns: "
                    + ", ".join(sorted(missing))
                )
            rows = list(reader)
    except OSError as exc:
        die(f"cannot read catalogue {path}: {exc.strerror}")
    for row in rows:
        show = (row.get("show") or "").strip()
        if not show:
            die(f"catalogue {path} has a row with no show")
        row["show"] = show
        try:
            int(str(row.get("year") or "").strip())
        except ValueError:
            die(f"catalogue {path}: bad year for {show}")
    global ALL_TITLES
    ALL_TITLES = {normalize(row["show"]) for row in rows}
    return rows


def role_tier(role):
    role = (role or "").strip()
    if role in TIER_ONE:
        return 1
    if role.startswith("R-"):
        return 2
    if role.startswith("FAMILY-QUEUE-") or role.startswith("FAV-TRIAL-"):
        return 3
    return 4


def order_rows(rows):
    indexed = list(enumerate(rows))
    indexed.sort(key=lambda pair: (role_tier(pair[1].get("role")), pair[0]))
    return [row for _, row in indexed]


def print_report(args, rows, state):
    total_files = 0
    total_bytes = 0
    for row in rows:
        entry = entry_for(state, row["show"])
        total_files += entry["files_ok"]
        total_bytes += entry["bytes"]
        source = entry["source"] or "-"
        print(
            f"{row['show']} | {entry['status']} | {source} | "
            f"{entry['files_ok']} | {entry['bytes'] / GIB:.2f} GiB"
        )
    print(
        f"total: {len(rows)} shows, {total_files} files, "
        f"{total_bytes / GIB:.2f} GiB"
    )


def print_dry_run(args, rows):
    global API_KEY
    API_KEY = read_key(args.key_file)
    for row in rows:
        query = (row.get("query") or "").strip() or row["show"]
        print(f"{row['show']} :: {query}")
        try:
            imdb_id = pick_imdb(row, cinemeta_search(query))
        except RuntimeError as exc:
            print(f"  Cinemeta lookup failed: {exc}", file=sys.stderr)
            continue
        if not imdb_id:
            print("  no Cinemeta match")
            continue
        try:
            ranked = order_candidates(discover_candidates(row, imdb_id))
        except RuntimeError as exc:
            print(f"  discovery failed: {exc}", file=sys.stderr)
            continue
        if not ranked:
            print("  no cached candidate accepted")
            continue
        for index, cand in enumerate(ranked[:5], 1):
            cached = "yes" if cand["cached"] else "no"
            print(
                f"  {index}. score={cand['score']:.1f} cached={cached} "
                f"{cand['size'] / GIB:.2f} GiB  {cand['raw_title']}"
            )


def build_parser():
    parser = argparse.ArgumentParser(
        description=(
            "Fetch cartoon-channel shows through the TorBox cloud API, "
            "with a YouTube fallback."
        )
    )
    parser.add_argument("--catalogue", required=True, help="channel catalogue CSV")
    parser.add_argument("--state", default=DEFAULT_STATE, help="fetch state JSON")
    parser.add_argument(
        "--key-file",
        default=DEFAULT_KEY_FILE,
        help="file holding the TorBox API key",
    )
    parser.add_argument(
        "--shows-root",
        default=DEFAULT_SHOWS_ROOT,
        help="ErsatzTV Shows library root",
    )
    parser.add_argument(
        "--staging",
        default=DEFAULT_STAGING,
        help="staging directory for partial downloads",
    )
    parser.add_argument(
        "--reserve-gib",
        type=int,
        default=250,
        help="free space to keep on /media",
    )
    parser.add_argument(
        "--max-active",
        type=int,
        default=3,
        help="submitted-but-unpulled torrents",
    )
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="SHOW",
        help="exact show name; repeatable",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="search and print candidates only"
    )
    parser.add_argument(
        "--report", action="store_true", help="print state summary, no network"
    )
    parser.add_argument(
        "--no-youtube", action="store_true", help="disable the YouTube fallback"
    )
    parser.add_argument(
        "--revisit",
        action="store_true",
        help="also process shows already marked cloud/done, submitting only "
        "candidate hashes not tried yet (use with --only for one show)",
    )
    parser.add_argument(
        "--cloud",
        action="store_true",
        help="leave finished torrents in the TorBox account and mark them cloud; "
        "index them through the WebDAV symlink tree instead of pulling to disk",
    )
    return parser


def main(argv=None):
    global CLOUD_MODE
    args = build_parser().parse_args(argv)
    CLOUD_MODE = bool(args.cloud)
    if args.max_active < 1:
        die("--max-active must be at least 1")
    if args.reserve_gib < 0:
        die("--reserve-gib must not be negative")
    rows = order_rows(load_rows(args.catalogue))
    if args.only:
        known = {row["show"] for row in rows}
        unknown = [name for name in args.only if name not in known]
        if unknown:
            die("catalogue has no show named: " + ", ".join(unknown))
        wanted = set(args.only)
        rows = [row for row in rows if row["show"] in wanted]
    if args.report:
        print_report(args, rows, load_state(args.state))
        return
    if args.dry_run:
        print_dry_run(args, rows)
        return
    run_fetch(args, rows, load_state(args.state))


if __name__ == "__main__":
    main()
