#!/usr/bin/env python3
"""Seed the cartoon channel (channel 2) in ErsatzTV from cartoon-channel data.

What it does
  Two idempotent phases around the ErsatzTV SQLite database. ErsatzTV's REST API
  has no endpoints for blocks, templates or decos, so SQLite is the only non-UI
  write path.

  The REST API is not usable on this box either: every /api/* route answers 401
  without a credential this build accepts (the key in api-secrets.json is
  rejected, and no WWW-Authenticate header says what it wants), and
  /api/libraries is absent (404) in Next 0.2.2 at all. Only /,
  /iptv/channels.m3u and /iptv/xmltv.xml are public. So:

    * readiness is polled on GET <etv>/ (falling back to the M3U), 40 x 1 s;
    * the startup scan is the library scan - after the LibraryPath rows are
      written the unit is restarted and LibraryPath.LastScan is polled
      read-only until both paths are newer than the phase start (30 s, 3 h);
    * the restart is the playout rebuild trigger - nothing else resets it;
    * the reset call stays behind an optional ETV_API_KEY environment variable
      (sent as X-API-Key); without it the restart alone does the job.

    --phase libraries  Ensures the Shows (MediaKind 2) and Other Videos
                       (MediaKind 4) libraries have their LibraryPath row on the
                       local media source, then starts the service and waits
                       until both LibraryPath.LastScan values are newer than the
                       phase start.
    --phase schedule   Writes SmartCollections, manual rotation collections and
                       their items, the "Cartoon Channel" group's blocks and
                       block items, the four day templates, four decos, three
                       deco templates, channel 2 and its playout, then restarts
                       the service (and resets the playout when ETV_API_KEY is
                       set).

  Everything is upserted by name (or by Channel.Number / Playout.ChannelId), so
  ids stay stable across runs and ErsatzTV keeps episode progress. Child rows
  (CollectionItem, BlockItem, TemplateItem, DecoTemplateItem, PlayoutTemplate)
  of seeder-owned parents are deleted and rewritten inside one transaction.

What it needs
  * A catalogue CSV (show,year,origin,category,dopamine,maturity,format_min,
    role,wildcard,anime,query,exclude,scope,notes).
  * cartoon_fetch.py in the same directory (its folder_name() gives the show
    folder name the media scanner will see).
  * Show/Episode data in the database; on an empty library every dedicated
    block prints "WARN <block>: no content" and is left out of the templates,
    while rotations fall back to their partner collection.
  * Optional: ETV_API_KEY, only when a credential the build accepts exists. It
    is sent as X-API-Key on the playout reset; without it the restart after the
    transaction is the rebuild trigger.

How to run it
  Runs on the NAS as root, with python from nix, while nothing else writes the
  database:

    nix shell nixpkgs#python3 --command \\
      python3 /var/lib/cartoon-channel/ersatztv-seed-cartoons.py \\
        --phase libraries \\
        --catalogue /var/lib/cartoon-channel/catalogue.csv

    nix shell nixpkgs#python3 --command \\
      python3 /var/lib/cartoon-channel/ersatztv-seed-cartoons.py \\
        --phase schedule \\
        --catalogue /var/lib/cartoon-channel/catalogue.csv

  Workstation dry run (no controllable unit: no service control, no HTTP, just
  the SQLite work, on a copy of the live database):

    cp /var/lib/ersatztv/ersatztv.sqlite3 /tmp/seedtest.sqlite3
    nix shell nixpkgs#python3 --command \\
      python3 scripts/oneshot/ersatztv-seed-cartoons.py \\
        --phase schedule --db /tmp/seedtest.sqlite3 \\
        --catalogue hosts/system/containers/ersatztv/cartoon-channel/catalogue.csv

  Both phases copy the database to <db>.bak-<YYYYmmddHHMMSS> before writing and
  print that path. Archived under scripts/oneshot/ (not part of deploy).

Pasted live DDL - the exact `sqlite3 <db> ".schema <Table>"` output from the NAS
database (ErsatzTV with the legacy Next engine) for every table this script
writes. Insert column lists below match it exactly.

# CREATE TABLE IF NOT EXISTS "CollectionItem" (
#     "CollectionId" INTEGER NOT NULL,
#     "MediaItemId" INTEGER NOT NULL, "CustomIndex" INTEGER NULL,
#     CONSTRAINT "PK_CollectionItem" PRIMARY KEY ("CollectionId", "MediaItemId"),
#     CONSTRAINT "FK_CollectionItem_Collection_CollectionId" FOREIGN KEY ("CollectionId") REFERENCES "Collection" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_CollectionItem_MediaItem_MediaItemId" FOREIGN KEY ("MediaItemId") REFERENCES "MediaItem" ("Id") ON DELETE CASCADE
# );
# CREATE INDEX "IX_CollectionItem_MediaItemId" ON "CollectionItem" ("MediaItemId");
# 
# CREATE TABLE IF NOT EXISTS "SmartCollection" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_SmartCollection" PRIMARY KEY AUTOINCREMENT,
#     "Name" varchar(50) COLLATE NOCASE NULL,
#     "Query" TEXT NULL
# );
# CREATE UNIQUE INDEX "IX_SmartCollection_Name" ON "SmartCollection" ("Name");
# 
# CREATE TABLE IF NOT EXISTS "Collection" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_Collection" PRIMARY KEY AUTOINCREMENT,
#     "Name" varchar(50) COLLATE NOCASE NULL,
#     "UseCustomPlaybackOrder" INTEGER NOT NULL
# );
# CREATE UNIQUE INDEX "IX_Collection_Name" ON "Collection" ("Name");
# 
# CREATE TABLE IF NOT EXISTS "BlockItem" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_BlockItem" PRIMARY KEY AUTOINCREMENT,
#     "Index" INTEGER NOT NULL,
#     "BlockId" INTEGER NOT NULL,
#     "CollectionType" INTEGER NOT NULL,
#     "CollectionId" INTEGER NULL,
#     "MediaItemId" INTEGER NULL,
#     "MultiCollectionId" INTEGER NULL,
#     "SmartCollectionId" INTEGER NULL,
#     "PlaybackOrder" INTEGER NOT NULL, "IncludeInProgramGuide" INTEGER NOT NULL DEFAULT 0, "DisableWatermarks" INTEGER NOT NULL DEFAULT 0, "SearchQuery" TEXT NULL, "SearchTitle" TEXT NULL,
#     CONSTRAINT "FK_BlockItem_Block_BlockId" FOREIGN KEY ("BlockId") REFERENCES "Block" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_BlockItem_Collection_CollectionId" FOREIGN KEY ("CollectionId") REFERENCES "Collection" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_BlockItem_MediaItem_MediaItemId" FOREIGN KEY ("MediaItemId") REFERENCES "MediaItem" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_BlockItem_MultiCollection_MultiCollectionId" FOREIGN KEY ("MultiCollectionId") REFERENCES "MultiCollection" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_BlockItem_SmartCollection_SmartCollectionId" FOREIGN KEY ("SmartCollectionId") REFERENCES "SmartCollection" ("Id") ON DELETE CASCADE
# );
# CREATE INDEX "IX_BlockItem_BlockId" ON "BlockItem" ("BlockId");
# CREATE INDEX "IX_BlockItem_CollectionId" ON "BlockItem" ("CollectionId");
# CREATE INDEX "IX_BlockItem_MediaItemId" ON "BlockItem" ("MediaItemId");
# CREATE INDEX "IX_BlockItem_MultiCollectionId" ON "BlockItem" ("MultiCollectionId");
# CREATE INDEX "IX_BlockItem_SmartCollectionId" ON "BlockItem" ("SmartCollectionId");
# 
# CREATE TABLE IF NOT EXISTS "BlockGroup" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_BlockGroup" PRIMARY KEY AUTOINCREMENT,
#     "Name" varchar(50) COLLATE NOCASE NULL
# );
# CREATE UNIQUE INDEX "IX_BlockGroup_Name" ON "BlockGroup" ("Name");
# 
# CREATE TABLE IF NOT EXISTS "Block" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_Block" PRIMARY KEY AUTOINCREMENT,
#     "BlockGroupId" INTEGER NOT NULL,
#     "DateUpdated" TEXT NOT NULL,
#     "Minutes" INTEGER NOT NULL,
#     "Name" varchar(50) COLLATE NOCASE NULL,
#     "StopScheduling" INTEGER NOT NULL,
#     CONSTRAINT "FK_Block_BlockGroup_BlockGroupId" FOREIGN KEY ("BlockGroupId") REFERENCES "BlockGroup" ("Id") ON DELETE CASCADE
# );
# CREATE UNIQUE INDEX "IX_Block_BlockGroupId_Name" ON "Block" ("BlockGroupId", "Name");
# 
# CREATE TABLE IF NOT EXISTS "TemplateItem" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_TemplateItem" PRIMARY KEY AUTOINCREMENT,
#     "TemplateId" INTEGER NOT NULL,
#     "BlockId" INTEGER NOT NULL,
#     "StartTime" TEXT NOT NULL,
#     CONSTRAINT "FK_TemplateItem_Block_BlockId" FOREIGN KEY ("BlockId") REFERENCES "Block" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_TemplateItem_Template_TemplateId" FOREIGN KEY ("TemplateId") REFERENCES "Template" ("Id") ON DELETE CASCADE
# );
# CREATE INDEX "IX_TemplateItem_BlockId" ON "TemplateItem" ("BlockId");
# CREATE INDEX "IX_TemplateItem_TemplateId" ON "TemplateItem" ("TemplateId");
# 
# CREATE TABLE IF NOT EXISTS "TemplateGroup" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_TemplateGroup" PRIMARY KEY AUTOINCREMENT,
#     "Name" varchar(50) COLLATE NOCASE NULL
# );
# CREATE UNIQUE INDEX "IX_TemplateGroup_Name" ON "TemplateGroup" ("Name");
# 
# CREATE TABLE IF NOT EXISTS "Template" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_Template" PRIMARY KEY AUTOINCREMENT,
#     "DateUpdated" TEXT NOT NULL,
#     "Name" varchar(50) COLLATE NOCASE NULL,
#     "TemplateGroupId" INTEGER NOT NULL,
#     CONSTRAINT "FK_Template_TemplateGroup_TemplateGroupId" FOREIGN KEY ("TemplateGroupId") REFERENCES "TemplateGroup" ("Id") ON DELETE CASCADE
# );
# CREATE UNIQUE INDEX "IX_Template_TemplateGroupId_Name" ON "Template" ("TemplateGroupId", "Name");
# 
# CREATE TABLE IF NOT EXISTS "DecoTemplateItem" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_DecoTemplateItem" PRIMARY KEY AUTOINCREMENT,
#     "DecoTemplateId" INTEGER NOT NULL,
#     "DecoId" INTEGER NOT NULL,
#     "StartTime" TEXT NOT NULL, "EndTime" TEXT NOT NULL DEFAULT '00:00:00',
#     CONSTRAINT "FK_DecoTemplateItem_DecoTemplate_DecoTemplateId" FOREIGN KEY ("DecoTemplateId") REFERENCES "DecoTemplate" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_DecoTemplateItem_Deco_DecoId" FOREIGN KEY ("DecoId") REFERENCES "Deco" ("Id") ON DELETE CASCADE
# );
# CREATE INDEX "IX_DecoTemplateItem_DecoId" ON "DecoTemplateItem" ("DecoId");
# CREATE INDEX "IX_DecoTemplateItem_DecoTemplateId" ON "DecoTemplateItem" ("DecoTemplateId");
# 
# CREATE TABLE IF NOT EXISTS "DecoTemplateGroup" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_DecoTemplateGroup" PRIMARY KEY AUTOINCREMENT,
#     "Name" varchar(50) COLLATE NOCASE NULL
# );
# CREATE UNIQUE INDEX "IX_DecoTemplateGroup_Name" ON "DecoTemplateGroup" ("Name");
# 
# CREATE TABLE IF NOT EXISTS "DecoTemplate" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_DecoTemplate" PRIMARY KEY AUTOINCREMENT,
#     "DateUpdated" TEXT NOT NULL,
#     "DecoTemplateGroupId" INTEGER NOT NULL,
#     "Name" varchar(50) COLLATE NOCASE NULL,
#     CONSTRAINT "FK_DecoTemplate_DecoTemplateGroup_DecoTemplateGroupId" FOREIGN KEY ("DecoTemplateGroupId") REFERENCES "DecoTemplateGroup" ("Id") ON DELETE CASCADE
# );
# CREATE UNIQUE INDEX "IX_DecoTemplate_DecoTemplateGroupId_Name" ON "DecoTemplate" ("DecoTemplateGroupId", "Name");
# 
# CREATE TABLE IF NOT EXISTS "DecoGroup" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_DecoGroup" PRIMARY KEY AUTOINCREMENT,
#     "Name" varchar(50) COLLATE NOCASE NULL
# );
# CREATE UNIQUE INDEX "IX_DecoGroup_Name" ON "DecoGroup" ("Name");
# 
# CREATE TABLE IF NOT EXISTS "Deco" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_Deco" PRIMARY KEY AUTOINCREMENT,
#     "BreakContentMode" INTEGER NOT NULL,
#     "DeadAirFallbackCollectionId" INTEGER NULL,
#     "DeadAirFallbackCollectionType" INTEGER NOT NULL,
#     "DeadAirFallbackMediaItemId" INTEGER NULL,
#     "DeadAirFallbackMode" INTEGER NOT NULL,
#     "DeadAirFallbackMultiCollectionId" INTEGER NULL,
#     "DeadAirFallbackSmartCollectionId" INTEGER NULL,
#     "DecoGroupId" INTEGER NOT NULL,
#     "DefaultFillerCollectionId" INTEGER NULL,
#     "DefaultFillerCollectionType" INTEGER NOT NULL,
#     "DefaultFillerMediaItemId" INTEGER NULL,
#     "DefaultFillerMode" INTEGER NOT NULL,
#     "DefaultFillerMultiCollectionId" INTEGER NULL,
#     "DefaultFillerSmartCollectionId" INTEGER NULL,
#     "DefaultFillerTrimToFit" INTEGER NOT NULL,
#     "GraphicsElementsMode" INTEGER NOT NULL,
#     "Name" varchar(50) COLLATE NOCASE NULL,
#     "UseGraphicsElementsDuringFiller" INTEGER NOT NULL,
#     "UseWatermarkDuringFiller" INTEGER NOT NULL,
#     "WatermarkMode" INTEGER NOT NULL,
#     CONSTRAINT "FK_Deco_Collection_DeadAirFallbackCollectionId" FOREIGN KEY ("DeadAirFallbackCollectionId") REFERENCES "Collection" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_Deco_Collection_DefaultFillerCollectionId" FOREIGN KEY ("DefaultFillerCollectionId") REFERENCES "Collection" ("Id"),
#     CONSTRAINT "FK_Deco_DecoGroup_DecoGroupId" FOREIGN KEY ("DecoGroupId") REFERENCES "DecoGroup" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_Deco_MediaItem_DeadAirFallbackMediaItemId" FOREIGN KEY ("DeadAirFallbackMediaItemId") REFERENCES "MediaItem" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_Deco_MediaItem_DefaultFillerMediaItemId" FOREIGN KEY ("DefaultFillerMediaItemId") REFERENCES "MediaItem" ("Id"),
#     CONSTRAINT "FK_Deco_MultiCollection_DeadAirFallbackMultiCollectionId" FOREIGN KEY ("DeadAirFallbackMultiCollectionId") REFERENCES "MultiCollection" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_Deco_MultiCollection_DefaultFillerMultiCollectionId" FOREIGN KEY ("DefaultFillerMultiCollectionId") REFERENCES "MultiCollection" ("Id"),
#     CONSTRAINT "FK_Deco_SmartCollection_DeadAirFallbackSmartCollectionId" FOREIGN KEY ("DeadAirFallbackSmartCollectionId") REFERENCES "SmartCollection" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_Deco_SmartCollection_DefaultFillerSmartCollectionId" FOREIGN KEY ("DefaultFillerSmartCollectionId") REFERENCES "SmartCollection" ("Id")
# );
# CREATE INDEX "IX_Deco_DeadAirFallbackCollectionId" ON "Deco" ("DeadAirFallbackCollectionId");
# CREATE INDEX "IX_Deco_DeadAirFallbackMediaItemId" ON "Deco" ("DeadAirFallbackMediaItemId");
# CREATE INDEX "IX_Deco_DeadAirFallbackMultiCollectionId" ON "Deco" ("DeadAirFallbackMultiCollectionId");
# CREATE INDEX "IX_Deco_DeadAirFallbackSmartCollectionId" ON "Deco" ("DeadAirFallbackSmartCollectionId");
# CREATE UNIQUE INDEX "IX_Deco_DecoGroupId_Name" ON "Deco" ("DecoGroupId", "Name");
# CREATE INDEX "IX_Deco_DefaultFillerCollectionId" ON "Deco" ("DefaultFillerCollectionId");
# CREATE INDEX "IX_Deco_DefaultFillerMediaItemId" ON "Deco" ("DefaultFillerMediaItemId");
# CREATE INDEX "IX_Deco_DefaultFillerMultiCollectionId" ON "Deco" ("DefaultFillerMultiCollectionId");
# CREATE INDEX "IX_Deco_DefaultFillerSmartCollectionId" ON "Deco" ("DefaultFillerSmartCollectionId");
# 
# CREATE TABLE IF NOT EXISTS "DecoWatermark" (
#     "DecoId" INTEGER NOT NULL,
#     "WatermarkId" INTEGER NOT NULL,
#     CONSTRAINT "PK_DecoWatermark" PRIMARY KEY ("DecoId", "WatermarkId"),
#     CONSTRAINT "FK_DecoWatermark_ChannelWatermark_WatermarkId" FOREIGN KEY ("WatermarkId") REFERENCES "ChannelWatermark" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_DecoWatermark_Deco_DecoId" FOREIGN KEY ("DecoId") REFERENCES "Deco" ("Id") ON DELETE CASCADE
# );
# CREATE INDEX "IX_DecoWatermark_WatermarkId" ON "DecoWatermark" ("WatermarkId");
# 
# CREATE TABLE IF NOT EXISTS "DecoGraphicsElement" (
#     "DecoId" INTEGER NOT NULL,
#     "GraphicsElementId" INTEGER NOT NULL,
#     CONSTRAINT "PK_DecoGraphicsElement" PRIMARY KEY ("DecoId", "GraphicsElementId"),
#     CONSTRAINT "FK_DecoGraphicsElement_Deco_DecoId" FOREIGN KEY ("DecoId") REFERENCES "Deco" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_DecoGraphicsElement_GraphicsElement_GraphicsElementId" FOREIGN KEY ("GraphicsElementId") REFERENCES "GraphicsElement" ("Id") ON DELETE CASCADE
# );
# CREATE INDEX "IX_DecoGraphicsElement_GraphicsElementId" ON "DecoGraphicsElement" ("GraphicsElementId");
# 
# CREATE TABLE IF NOT EXISTS "DecoBreakContent" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_DecoBreakContent" PRIMARY KEY AUTOINCREMENT,
#     "DecoId" INTEGER NOT NULL,
#     "CollectionType" INTEGER NOT NULL,
#     "CollectionId" INTEGER NULL,
#     "MediaItemId" INTEGER NULL,
#     "MultiCollectionId" INTEGER NULL,
#     "SmartCollectionId" INTEGER NULL,
#     "PlaylistId" INTEGER NULL,
#     "Placement" INTEGER NOT NULL,
#     CONSTRAINT "FK_DecoBreakContent_Collection_CollectionId" FOREIGN KEY ("CollectionId") REFERENCES "Collection" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_DecoBreakContent_Deco_DecoId" FOREIGN KEY ("DecoId") REFERENCES "Deco" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_DecoBreakContent_MediaItem_MediaItemId" FOREIGN KEY ("MediaItemId") REFERENCES "MediaItem" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_DecoBreakContent_MultiCollection_MultiCollectionId" FOREIGN KEY ("MultiCollectionId") REFERENCES "MultiCollection" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_DecoBreakContent_Playlist_PlaylistId" FOREIGN KEY ("PlaylistId") REFERENCES "Playlist" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_DecoBreakContent_SmartCollection_SmartCollectionId" FOREIGN KEY ("SmartCollectionId") REFERENCES "SmartCollection" ("Id") ON DELETE CASCADE
# );
# CREATE INDEX "IX_DecoBreakContent_CollectionId" ON "DecoBreakContent" ("CollectionId");
# CREATE INDEX "IX_DecoBreakContent_DecoId" ON "DecoBreakContent" ("DecoId");
# CREATE INDEX "IX_DecoBreakContent_MediaItemId" ON "DecoBreakContent" ("MediaItemId");
# CREATE INDEX "IX_DecoBreakContent_MultiCollectionId" ON "DecoBreakContent" ("MultiCollectionId");
# CREATE INDEX "IX_DecoBreakContent_PlaylistId" ON "DecoBreakContent" ("PlaylistId");
# CREATE INDEX "IX_DecoBreakContent_SmartCollectionId" ON "DecoBreakContent" ("SmartCollectionId");
# 
# CREATE TABLE IF NOT EXISTS "Channel" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_Channel" PRIMARY KEY AUTOINCREMENT,
#     "Categories" TEXT NULL,
#     "FFmpegProfileId" INTEGER NOT NULL,
#     "FallbackFillerId" INTEGER NULL,
#     "Group" TEXT NOT NULL DEFAULT 'ErsatzTV',
#     "IdleBehavior" INTEGER NOT NULL,
#     "IsEnabled" INTEGER NOT NULL DEFAULT 1,
#     "MirrorSourceChannelId" INTEGER NULL,
#     "MusicVideoCreditsMode" INTEGER NOT NULL,
#     "MusicVideoCreditsTemplate" TEXT NULL,
#     "Name" varchar(50) COLLATE NOCASE NULL,
#     "Number" TEXT NULL,
#     "PlayoutMode" INTEGER NOT NULL,
#     "PlayoutOffset" TEXT NULL,
#     "PlayoutSource" INTEGER NOT NULL,
#     "PreferredAudioLanguageCode" TEXT NULL,
#     "PreferredAudioTitle" TEXT NULL,
#     "PreferredSubtitleLanguageCode" TEXT NULL,
#     "ShowInEpg" INTEGER NOT NULL DEFAULT 1,
#     "SongVideoMode" INTEGER NOT NULL,
#     "SortNumber" REAL NOT NULL,
#     "StreamSelector" TEXT NULL,
#     "StreamSelectorMode" INTEGER NOT NULL,
#     "StreamingMode" INTEGER NOT NULL,
#     "SubtitleMode" INTEGER NOT NULL,
#     "TranscodeMode" INTEGER NOT NULL,
#     "UniqueId" TEXT NOT NULL,
#     "WatermarkId" INTEGER NULL, "SlugSeconds" REAL NULL, "StreamingEngine" INTEGER NOT NULL DEFAULT 0, "NextEngineTextSubtitleMode" INTEGER NOT NULL DEFAULT 0,
#     CONSTRAINT "FK_Channel_ChannelWatermark_WatermarkId" FOREIGN KEY ("WatermarkId") REFERENCES "ChannelWatermark" ("Id") ON DELETE SET NULL,
#     CONSTRAINT "FK_Channel_Channel_MirrorSourceChannelId" FOREIGN KEY ("MirrorSourceChannelId") REFERENCES "Channel" ("Id") ON DELETE SET NULL,
#     CONSTRAINT "FK_Channel_FFmpegProfile_FFmpegProfileId" FOREIGN KEY ("FFmpegProfileId") REFERENCES "FFmpegProfile" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_Channel_FillerPreset_FallbackFillerId" FOREIGN KEY ("FallbackFillerId") REFERENCES "FillerPreset" ("Id") ON DELETE SET NULL
# );
# CREATE INDEX "IX_Channel_FallbackFillerId" ON "Channel" ("FallbackFillerId");
# CREATE INDEX "IX_Channel_FFmpegProfileId" ON "Channel" ("FFmpegProfileId");
# CREATE INDEX "IX_Channel_MirrorSourceChannelId" ON "Channel" ("MirrorSourceChannelId");
# CREATE UNIQUE INDEX "IX_Channel_Number" ON "Channel" ("Number");
# CREATE INDEX "IX_Channel_WatermarkId" ON "Channel" ("WatermarkId");
# 
# CREATE TABLE IF NOT EXISTS "Playout" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_Playout" PRIMARY KEY AUTOINCREMENT,
#     "ChannelId" INTEGER NOT NULL,
#     "DailyRebuildTime" TEXT NULL,
#     "DecoId" INTEGER NULL,
#     "OnDemandCheckpoint" TEXT NULL,
#     "ProgramScheduleId" INTEGER NULL,
#     "ScheduleFile" TEXT NULL,
#     "ScheduleKind" INTEGER NOT NULL,
#     "Seed" INTEGER NOT NULL,
#     CONSTRAINT "FK_Playout_Channel_ChannelId" FOREIGN KEY ("ChannelId") REFERENCES "Channel" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_Playout_Deco_DecoId" FOREIGN KEY ("DecoId") REFERENCES "Deco" ("Id") ON DELETE SET NULL,
#     CONSTRAINT "FK_Playout_ProgramSchedule_ProgramScheduleId" FOREIGN KEY ("ProgramScheduleId") REFERENCES "ProgramSchedule" ("Id") ON DELETE CASCADE
# );
# CREATE INDEX "IX_Playout_ChannelId" ON "Playout" ("ChannelId");
# CREATE INDEX "IX_Playout_DecoId" ON "Playout" ("DecoId");
# CREATE INDEX "IX_Playout_ProgramScheduleId" ON "Playout" ("ProgramScheduleId");
# 
# CREATE TABLE IF NOT EXISTS "PlayoutTemplate" (
#     "Id" INTEGER NOT NULL CONSTRAINT "PK_PlayoutTemplate" PRIMARY KEY AUTOINCREMENT,
#     "DateUpdated" TEXT NOT NULL,
#     "DaysOfMonth" TEXT NULL,
#     "DaysOfWeek" TEXT NULL,
#     "DecoTemplateId" INTEGER NULL,
#     "EndDay" INTEGER NOT NULL,
#     "EndMonth" INTEGER NOT NULL,
#     "Index" INTEGER NOT NULL,
#     "LimitToDateRange" INTEGER NOT NULL,
#     "MonthsOfYear" TEXT NULL,
#     "PlayoutId" INTEGER NOT NULL,
#     "StartDay" INTEGER NOT NULL,
#     "StartMonth" INTEGER NOT NULL,
#     "TemplateId" INTEGER NOT NULL, "EndYear" INTEGER NULL, "StartYear" INTEGER NULL,
#     CONSTRAINT "FK_PlayoutTemplate_DecoTemplate_DecoTemplateId" FOREIGN KEY ("DecoTemplateId") REFERENCES "DecoTemplate" ("Id") ON DELETE SET NULL,
#     CONSTRAINT "FK_PlayoutTemplate_Playout_PlayoutId" FOREIGN KEY ("PlayoutId") REFERENCES "Playout" ("Id") ON DELETE CASCADE,
#     CONSTRAINT "FK_PlayoutTemplate_Template_TemplateId" FOREIGN KEY ("TemplateId") REFERENCES "Template" ("Id") ON DELETE CASCADE
# );
# CREATE INDEX "IX_PlayoutTemplate_DecoTemplateId" ON "PlayoutTemplate" ("DecoTemplateId");
# CREATE INDEX "IX_PlayoutTemplate_PlayoutId" ON "PlayoutTemplate" ("PlayoutId");
# CREATE INDEX "IX_PlayoutTemplate_TemplateId" ON "PlayoutTemplate" ("TemplateId");
# 
# ______ end live schema ______
"""

import argparse
import csv
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from cartoon_fetch import folder_name  # noqa: E402  (needs SCRIPT_DIR on sys.path)

DEFAULT_DB = "/var/lib/ersatztv/ersatztv.sqlite3"
DEFAULT_ETV = "http://127.0.0.1:8409"
SERVICE = "docker-ersatztv.service"

GROUP_NAME = "Cartoon Channel"
CHANNEL_NUMBER = "2"
CHANNEL_NAME = "Cartoon Network Classic"
CHANNEL_SOURCE_NUMBER = "10"
FALLBACK_PROFILE_NAME = "480p x264 ultrafast (lean)"

API_TRIES = 40
API_DELAY = 1
SCAN_POLL_SECONDS = 30
SCAN_TIMEOUT_SECONDS = 3 * 3600
# The library is near-static and every periodic scan costs one ffprobe per
# file, so rely on the explicit rescan in this phase instead of a frequent
# timer. 168 h = weekly, as a backstop only.
SCAN_INTERVAL_HOURS = 168

# Enums (ErsatzTV.Core.Domain, legacy Next engine).
COLLECTION_TYPE_COLLECTION = 0
COLLECTION_TYPE_TELEVISION_SHOW = 1
COLLECTION_TYPE_SMART_COLLECTION = 5
PLAYBACK_ORDER_SHUFFLE = 3
PLAYBACK_ORDER_SEASON_EPISODE = 6
DECO_MODE_INHERIT = 0
DECO_MODE_DISABLE = 1
DECO_MODE_OVERRIDE = 2
PLAYOUT_SCHEDULE_KIND_BLOCK = 2
BLOCK_STOP_SCHEDULING_AFTER_DURATION_END = 0
LIBRARY_MEDIA_KIND_SHOWS = 2
LIBRARY_MEDIA_KIND_OTHER_VIDEOS = 4

# Library kind -> LibraryPath (relative to the container's /media bind).
LIBRARY_PATHS = (
    # Shows come from the TorBox mount only. The local download tree is no
    # longer a library path: the files stay on disk, but only the cloud tree is
    # indexed, so no show can appear twice.
    (LIBRARY_MEDIA_KIND_SHOWS, "/media/cloud"),
    (LIBRARY_MEDIA_KIND_OTHER_VIDEOS, "/media/library/Other Videos"),
)

SMART_COLLECTIONS = {
    # Gaps play music videos, not a pile of bumpers: the deco fills the slot
    # remainder with whole videos and trims the last one.
    "MV": "type:music_video",
    # Reels: a rendered bumper -> music video -> music video -> bumper break.
    # One item fills an eight-minute gap, so the channel never stacks bumpers.
    "BRK-REEL": "type:other_video AND tag:breakreel",
    "BRK-CN": "type:other_video AND (tag:cn OR tag:musicbreaks)",
    "BRK-TOONAMI": "type:other_video AND (tag:toonami OR tag:musicbreaks)",
    "BRK-AS": "type:other_video AND tag:adultswim",
    "BRK-TOON-REEL": "type:other_video AND tag:toonreel",
    "BRK-TOONAMI-REEL": "type:other_video AND tag:toonamireel",
    "BRK-AS-REEL": "type:other_video AND tag:asreel",
    **{
        f"BRK-ASN-{block[3:].lower()}": f"type:other_video AND tag:asnext-{block[3:].lower()}"
        for block in (
            "AS-SHIN", "AS-AQUA", "AS-RICK", "AS-SP", "AS-SMILE",
            "AS-BEBOP", "AS-FUTURAMA", "AS-KOTH", "AS-SEALAB",
            "AS-SPACEGHOST", "AS-FMA", "AS-METAL", "AS-TRIGUN", "AS-CHAMPLOO",
        )
    },
    "BRK-TT-REEL": "type:other_video AND tag:ttreel",
    "OPEN-AS": "type:other_video AND tag:opener-as",
    "OPEN-TOON": "type:other_video AND tag:opener-toon",
    "OPEN-TT": "type:other_video AND tag:opener-tt",
}

# Filler pool for gaps between episodes. BRK-REEL once the reels are
# indexed; MV is the music-video pool before that.
FILLER_COLLECTION = os.environ.get("BREAK_FILLER", "BRK-REEL")

ROTATIONS = (
    "R-BOOM",
    "R-BOOM-HV",
    "R-CC",
    "R-CC-HV",
    "R-CC-SERIAL",
    "R-SERIOUS",
    "R-TOONAMI",
    "R-AS",
    "R-SHORTS",
    "R-TTG",
    "R-AB",
)

# A rotation with no available shows airs its partner instead.
ROTATION_FALLBACK = {
    "R-BOOM": "R-CC",
    "R-BOOM-HV": "R-BOOM",
    "R-CC": "R-BOOM",
    "R-CC-HV": "R-CC",
    "R-CC-SERIAL": "R-CC",
    "R-SERIOUS": "R-CC-SERIAL",
    "R-TOONAMI": "R-SERIOUS",
    "R-AS": "R-SERIOUS",
    "R-SHORTS": "R-CC",
    "R-TTG": "R-CC",
    "R-AB": "R-CC",
}

# The first Adult Swim slot of each weekend night is a fixed opener.
# Weekend Adult Swim is a curated one-show-per-slot lineup, not the shuffle
# rotation: a five-to-eight show pool otherwise repeats a show for hours.
# Weekend Adult Swim: five shows every night, then three night-specific slots.
# Each block is shared across nights, so a show that airs every night advances
# its episode once per night instead of restarting at episode one.
AS_SLOT_SHOWS = {
    "AS-SHIN": "Shin Chan",
    "AS-AQUA": "Aqua Teen Hunger Force",
    "AS-RICK": "Rick and Morty",
    "AS-SP": "South Park",
    "AS-SMILE": "Smiling Friends",
    "AS-BEBOP": "Cowboy Bebop",
    "AS-FUTURAMA": "Futurama",
    "AS-KOTH": "King of the Hill",
    "AS-SEALAB": "Sealab 2021",
    "AS-SPACEGHOST": "Space Ghost Coast to Coast",
    "AS-FMA": "Fullmetal Alchemist",
    "AS-TRIGUN": "Trigun",
    "AS-CHAMPLOO": "Samurai Champloo",
    "AS-GITS": "Ghost in the Shell: Stand Alone Complex",
    "AS-INUYASHA": "Inuyasha",
    "AS-OUTLAW": "Outlaw Star",
}

AS_NEXT_DECO = {
    block: f"DECO-ASN-{block.replace('AS-', '').lower()}"
    for block in [
        "AS-SHIN", "AS-AQUA", "AS-RICK", "AS-SP", "AS-SMILE",
        "AS-BEBOP", "AS-FUTURAMA", "AS-KOTH", "AS-SEALAB", "AS-SPACEGHOST",
        "AS-FMA", "AS-METAL", "AS-TRIGUN", "AS-CHAMPLOO",
    ]
}

AS_NIGHTS = {
    "AS-FRIDAY": [
        "AS-INUYASHA", "AS-RICK", "AS-FUTURAMA", "AS-CHAMPLOO",
        "AS-SHIN", "AS-KOTH", "AS-AQUA", "AS-SMILE",
    ],
    "AS-SATURDAY": [
        "AS-BEBOP", "AS-RICK", "AS-SP", "AS-SPACEGHOST",
        "AS-SEALAB", "AS", "AS-AQUA", "AS-SMILE",
    ],
    "AS-SUNDAY": [
        "AS-TRIGUN", "AS-CHAMPLOO", "AS", "AS-SHIN",
        "AS-RICK", "AS-SP", "AS-AQUA", "AS-SMILE",
    ],
}

DEDICATED_BLOCKS = (
    "TOON-SAT",
    "TOON-SUN",
    "TT",
    "LUPIN",
    "EEE",
    "GOOF",
    "DBALL",
    "CLYOKO",
    "POKE",
) + tuple(AS_SLOT_SHOWS)

# Block contents, copied exactly. A leading "@" marks a catalogue role.
ALTERNATES = {
    "TOON-SAT": ["Dragon Ball Z"],
    "TOON-SUN": ["Naruto"],
    "TT": ["Teen Titans"],
    "LUPIN": ["Lupin the 3rd (Part II)"],
    "EEE": ["Ed, Edd n Eddy"],
    "GOOF": ["Goof Troop"],
    "DBALL": ["Dragon Ball"],
    "CLYOKO": ["Code Lyoko"],
    "POKE": ["Pokemon"],
}
ALTERNATES.update({block: [show] for block, show in AS_SLOT_SHOWS.items()})


def half_hour_rows(first, last):
    """Every half-hour stamp from first to last, both inclusive."""
    hour, minute = first
    rows = []
    while (hour, minute) <= last:
        rows.append(f"{hour:02d}:{minute:02d}:00")
        minute += 30
        if minute == 60:
            hour, minute = hour + 1, 0
    return rows


def block_rows(spec):
    return [(time, block, None) for time, block in spec]


# Weekly grid: category blocks by clock, so the channel never mixes eras.
# Mornings are Boomerang, afternoons Cartoon Cartoon, prime time Toonami on
# the weekend, and Adult Swim at 20:00 every night.
BOOM_NIGHT = block_rows([(t, "BOOM") for t in half_hour_rows((0, 0), (6, 0))])
# Reserved morning strip: Lupin double, then Dragon Ball, then Boomerang.
MORNING_FIXED = [
    ("06:30:00", "LUPIN", None),
    ("07:00:00", "LUPIN", None),
    ("07:30:00", "DBALL", None),
]
BOOM_AFTER = block_rows([(t, "BOOM") for t in half_hour_rows((8, 0), (8, 30))])
BOOM_DAY = block_rows([(t, "BOOM") for t in half_hour_rows((9, 0), (14, 0))])
CC_AFTERNOON = (
    block_rows([(t, "CC") for t in half_hour_rows((14, 30), (17, 0))])
    + [("17:30:00", "GOOF", None)]
)
AS_LATE = block_rows([(t, "AS") for t in half_hour_rows((20, 30), (23, 30))])
SAT_SERIOUS = block_rows([(t, "SERIOUS") for t in half_hour_rows((9, 0), (11, 0))])
SAT_CC = (
    block_rows([(time, "CC") for time in half_hour_rows((11, 30), (13, 0))])
    + [("13:30:00", "AB", None)]
    + block_rows([(time, "CC") for time in half_hour_rows((14, 0), (15, 30))])
)
SAT_CC_HV = block_rows([(t, "CC-HV") for t in half_hour_rows((16, 0), (17, 0))])
TOONAMI_PRIME = block_rows([(t, "TOONAMI") for t in half_hour_rows((18, 30), (19, 30))])


def _night_windows(name):
    """(start, end, successor block) for each AS slot on that night."""
    times = half_hour_rows((20, 0), (23, 30))
    blocks = AS_NIGHTS[name]
    rows = []
    for index, time in enumerate(times):
        start = time
        hour, minute = (int(part) for part in time.split(":")[:2])
        end_minutes = hour * 60 + minute + 29
        end_hour, end_minute = divmod(end_minutes, 60)
        end = f"{end_hour:02d}:{end_minute:02d}:59"
        successor = blocks[index + 1] if index + 1 < len(blocks) else None
        rows.append((start, end, blocks[index], successor))
    return rows


def as_night_rows(name):
    """20:00-23:30 on that night, one block per slot."""
    times = half_hour_rows((20, 0), (23, 30))
    return [(time, block, None) for time, block in zip(times, AS_NIGHTS[name])]
# Weeknights are a fixed lineup, not a shuffle: a shuffled rotation repeated
# one show in two slots (Inuyasha twice), and each night must air eight
# distinct shows. Anime appears on one or two nights a week per show.
AS_WEEK_LINEUPS = {
    "AS-MONDAY": ["AS-FUTURAMA", "AS-RICK", "AS-SP", "AS-KOTH",
                  "AS", "AS", "AS-SEALAB", "AS-SMILE"],
    "AS-TUESDAY": ["AS-FUTURAMA", "AS-RICK", "AS-SP", "AS-KOTH",
                   "AS-GITS", "AS-TRIGUN", "AS-SPACEGHOST", "AS-SMILE"],
    "AS-WEDNESDAY": ["AS-FUTURAMA", "AS-RICK", "AS-SP", "AS-KOTH",
                     "AS", "AS", "AS", "AS-SMILE"],
    "AS-THURSDAY": ["AS-FUTURAMA", "AS-RICK", "AS-SP", "AS-KOTH",
                    "AS-SMILE", "AS-OUTLAW", "AS-FMA", "AS-SEALAB"],
}


def as_week_rows(name):
    times = half_hour_rows((20, 0), (23, 30))
    return [(time, block, None) for time, block in zip(times, AS_WEEK_LINEUPS[name])]


WEEKDAY_PRIME = [
    ("18:00:00", "TT", None),
    ("18:30:00", "TTG", None),
    ("19:00:00", "POKE", None),
    ("19:30:00", "EEE", None),
]
FRIDAY_PRIME = [
    ("18:00:00", "SERIOUS", None),
    ("18:30:00", "SERIOUS", None),
    ("19:00:00", "SERIOUS", None),
    ("19:30:00", "SERIOUS", None),
]
WEEKEND_EVE = [
    ("16:00:00", "TTG", None),
    ("16:30:00", "CC-HV", None),
    ("17:00:00", "CC-HV", None),
    ("17:30:00", "CC", None),
]
SUNDAY_EVE = [
    ("16:00:00", "TTG", None),
    ("16:30:00", "CC-HV", None),
    ("17:00:00", "CC-HV", None),
    ("17:30:00", "CLYOKO", None),
]

TEMPLATE_GRID = {
    "T-MONDAY": BOOM_NIGHT + MORNING_FIXED + BOOM_AFTER + BOOM_DAY + CC_AFTERNOON + WEEKDAY_PRIME
    + as_week_rows("AS-MONDAY"),
    "T-TUESDAY": BOOM_NIGHT + MORNING_FIXED + BOOM_AFTER + BOOM_DAY + CC_AFTERNOON + WEEKDAY_PRIME
    + as_week_rows("AS-TUESDAY"),
    "T-WEDNESDAY": BOOM_NIGHT + MORNING_FIXED + BOOM_AFTER + BOOM_DAY + CC_AFTERNOON + WEEKDAY_PRIME
    + as_week_rows("AS-WEDNESDAY"),
    "T-THURSDAY": BOOM_NIGHT + MORNING_FIXED + BOOM_AFTER + BOOM_DAY + CC_AFTERNOON + WEEKDAY_PRIME
    + as_week_rows("AS-THURSDAY"),
    "T-FRIDAY": BOOM_NIGHT + MORNING_FIXED + BOOM_AFTER + BOOM_DAY + CC_AFTERNOON + FRIDAY_PRIME
    + as_night_rows("AS-FRIDAY"),
    "T-SATURDAY": BOOM_NIGHT + MORNING_FIXED + BOOM_AFTER + SAT_SERIOUS + SAT_CC + WEEKEND_EVE
    + [("18:00:00", "TOON-SAT", None)] + TOONAMI_PRIME
    + as_night_rows("AS-SATURDAY"),
    "T-SUNDAY": BOOM_NIGHT + MORNING_FIXED + BOOM_AFTER + SAT_SERIOUS + SAT_CC + SUNDAY_EVE
    + [("18:00:00", "TOON-SUN", None)] + TOONAMI_PRIME
    + as_night_rows("AS-SUNDAY"),
}

# Deco windows. Weekend Adult Swim slots name the next show in their filler
# ("up next" ordering); the last slot closes the night with the generic pool.
DECO_WINDOWS_BASE = {
    "DT-STANDARD": [
        ("00:00:00", "17:59:59", "DECO-CN"),
        ("18:00:00", "18:29:59", "DECO-TT"),
        ("18:30:00", "19:59:59", "DECO-CN"),
        ("20:00:00", "23:59:59", "DECO-AS"),
    ],
    "DT-FRIDAY": [("00:00:00", "19:59:59", "DECO-CN")],
    "DT-SATURDAY": [
        ("00:00:00", "17:59:59", "DECO-CN"),
        ("18:00:00", "19:59:59", "DECO-TOONAMI"),
    ],
    "DT-SUNDAY": [
        ("00:00:00", "17:59:59", "DECO-CN"),
        ("18:00:00", "19:59:59", "DECO-TOONAMI"),
    ],
}


def build_deco_windows(present):
    """Windows keyed to the blocks that actually air.

    An "up next" card only makes sense when both the slot's show and its
    successor are on air; an unfetched show falls back to the AS rotation, so
    its predecessor must fall back to the generic AS pool too.
    """
    windows = {name: list(items) for name, items in DECO_WINDOWS_BASE.items()}
    for template, night in (
        ("DT-FRIDAY", "AS-FRIDAY"),
        ("DT-SATURDAY", "AS-SATURDAY"),
        ("DT-SUNDAY", "AS-SUNDAY"),
    ):
        for start, end, block, successor in _night_windows(night):
            if block in present and successor in present and successor in AS_NEXT_DECO:
                windows[template].append((start, end, AS_NEXT_DECO[successor]))
            else:
                windows[template].append((start, end, "DECO-AS"))
    return windows


# Deco -> (default filler mode, filler collection type, filler smart collection,
# trim to fit, dead air mode, dead air collection type, dead air smart collection).
DECO_SPECS = {
    "DECO-CN": (DECO_MODE_OVERRIDE, COLLECTION_TYPE_SMART_COLLECTION, FILLER_COLLECTION, 1,
                DECO_MODE_INHERIT, COLLECTION_TYPE_COLLECTION, None),
    "DECO-TOONAMI": (DECO_MODE_OVERRIDE, COLLECTION_TYPE_SMART_COLLECTION, "BRK-TOONAMI-REEL", 1,
                     DECO_MODE_INHERIT, COLLECTION_TYPE_COLLECTION, None),
    "DECO-AS": (DECO_MODE_OVERRIDE, COLLECTION_TYPE_SMART_COLLECTION, "BRK-AS-REEL", 1,
                DECO_MODE_INHERIT, COLLECTION_TYPE_COLLECTION, None),
    # Show-themed bumps only work for a fixed slot: the deco is chosen by the
    # clock, so a rotation show cannot carry its own pool.
    "DECO-TT": (DECO_MODE_OVERRIDE, COLLECTION_TYPE_SMART_COLLECTION, "BRK-TT-REEL", 1,
                DECO_MODE_INHERIT, COLLECTION_TYPE_COLLECTION, None),
    **{
        f"DECO-ASN-{block[3:].lower()}": (
            DECO_MODE_OVERRIDE, COLLECTION_TYPE_SMART_COLLECTION,
            f"BRK-ASN-{block[3:].lower()}", 1,
            DECO_MODE_INHERIT, COLLECTION_TYPE_COLLECTION, None,
        )
        for block in (
            "AS-SHIN", "AS-AQUA", "AS-RICK", "AS-SP", "AS-SMILE",
            "AS-BEBOP", "AS-FUTURAMA", "AS-KOTH", "AS-SEALAB",
            "AS-SPACEGHOST", "AS-FMA", "AS-METAL", "AS-TRIGUN", "AS-CHAMPLOO",
        )
    },
}

# PlayoutTemplate rows: (Index, DaysOfWeek, Template, DecoTemplate).
PLAYOUT_TEMPLATES = (
    (1, ["Saturday"], "T-SATURDAY", "DT-SATURDAY"),
    (2, ["Friday"], "T-FRIDAY", "DT-FRIDAY"),
    (3, ["Sunday"], "T-SUNDAY", "DT-SUNDAY"),
    (4, ["Monday"], "T-MONDAY", "DT-STANDARD"),
    (5, ["Tuesday"], "T-TUESDAY", "DT-STANDARD"),
    (6, ["Wednesday"], "T-WEDNESDAY", "DT-STANDARD"),
    (7, ["Thursday"], "T-THURSDAY", "DT-STANDARD"),
)

CHANNEL_COPY_FIELDS = (
    "FFmpegProfileId",
    "StreamingMode",
    "StreamingEngine",
    "TranscodeMode",
    "SubtitleMode",
    "IdleBehavior",
    "PlayoutMode",
    "PlayoutSource",
    "SongVideoMode",
    "MusicVideoCreditsMode",
    "SlugSeconds",
    "NextEngineTextSubtitleMode",
)

ALL_DAYS_OF_MONTH = ",".join(str(day) for day in range(1, 32))
ALL_MONTHS = ",".join(str(month) for month in range(1, 13))

SYSTEMCTL = shutil.which("systemctl")
API_KEY = os.environ.get("ETV_API_KEY", "").strip()
WARNINGS = []


# --- small helpers ----------------------------------------------------------


def warn(message):
    WARNINGS.append(message)
    return message


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def utc_now_dt():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def norm(text):
    return " ".join(str(text or "").lower().split())


def parse_timespan(text):
    """'HH:MM:SS.fffffff' (optionally 'd.hh:mm:ss') as seconds, else None."""
    if text is None:
        return None
    raw = str(text).strip()
    if not raw:
        return None
    days = 0
    head, dot, tail = raw.partition(".")
    if dot and ":" in tail:
        days = int(head)
        raw = tail
    elif dot:
        raw = head
    parts = raw.split(":")
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        return None
    if not numbers:
        return None
    seconds = 0.0
    for number in numbers:
        seconds = seconds * 60 + number
    return days * 86400 + seconds


def parse_db_datetime(text):
    """SQLite DateTime text (UTC) as a naive datetime, else None."""
    if not text:
        return None
    raw = str(text).strip()
    if not raw or raw.startswith("0001-01-01"):
        return None
    base, _dot, frac = raw.partition(".")
    moment = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            moment = datetime.strptime(base, fmt)
            break
        except ValueError:
            continue
    if moment is None:
        return None
    if frac:
        digits = "".join(char for char in frac if char.isdigit())[:6].ljust(6, "0")
        moment = moment.replace(microsecond=int(digits))
    return moment


def median(values):
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def expected_title(show, year):
    """(title, year) the media scanner will store for a catalogue row."""
    if year is None:
        return show, None
    folder = folder_name(show, year)
    match = re.match(r"^(.*) \((\d{4})\)$", folder)
    if match:
        return match.group(1), int(match.group(2))
    return folder, year


# --- service + HTTP ---------------------------------------------------------


def service_control_available():
    """(can_control, reason). Without a controllable unit the run is SQLite only."""
    if not SYSTEMCTL:
        return False, "no systemctl"
    try:
        result = subprocess.run(
            [SYSTEMCTL, "show", "-p", "LoadState", "--value", SERVICE],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False, "systemctl probe failed"
    if result.returncode == 0 and (result.stdout or "").strip() == "loaded":
        return True, "loaded"
    return False, f"unit {SERVICE} not loaded"


def service_stop():
    subprocess.run([SYSTEMCTL, "stop", SERVICE], check=False)
    time.sleep(2)


def service_start():
    subprocess.run([SYSTEMCTL, "start", SERVICE], check=False)


def http_get_ok(url):
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def http_post(url):
    """POST with the optional API key; ErsatzTV answers /api/* with 401 without one."""
    headers = {"X-API-Key": API_KEY} if API_KEY else {}
    request = urllib.request.Request(url, data=b"", method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return getattr(exc, "code", "error")


def wait_until_serving(etv):
    """The API is auth-gated in this build; the public index and IPTV list are not."""
    for _ in range(API_TRIES):
        if http_get_ok(f"{etv}/") or http_get_ok(f"{etv}/iptv/channels.m3u"):
            return True
        time.sleep(API_DELAY)
    return False


# --- database ---------------------------------------------------------------


def backup_db(db_path):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    target = Path(f"{db_path}.bak-{stamp}")
    shutil.copy2(db_path, target)
    return target


def connect(db_path, with_row_factory=True):
    conn = sqlite3.connect(db_path, isolation_level=None)
    if with_row_factory:
        conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


class ShowIndex:
    """Shows the media scanner has stored, keyed for catalogue lookups."""

    def __init__(self, conn):
        self.shows = {}
        self.by_title_year = {}
        self.by_title = {}
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "Show" not in tables or "ShowMetadata" not in tables:
            return
        for show_id, title, year in conn.execute(
            """SELECT s."Id", m."Title", m."Year"
                 FROM "Show" s
                 JOIN "ShowMetadata" m ON m."ShowId" = s."Id"
                ORDER BY s."Id", m."Id" """
        ):
            if show_id in self.shows or not title:
                continue
            self.shows[show_id] = {"title": title, "year": year, "episodes": 0}
        if not self.shows:
            return
        for show_id, count in conn.execute(
            """SELECT se."ShowId", COUNT(DISTINCT e."Id")
                 FROM "Season" se
                 JOIN "Episode" e ON e."SeasonId" = se."Id"
                GROUP BY se."ShowId" """
        ):
            if show_id in self.shows:
                self.shows[show_id]["episodes"] = count
        for show_id, duration in conn.execute(
            """SELECT se."ShowId", v."Duration"
                 FROM "Season" se
                 JOIN "Episode" e ON e."SeasonId" = se."Id"
                 JOIN "MediaVersion" v ON v."EpisodeId" = e."Id" """
        ):
            seconds = parse_timespan(duration)
            if seconds is None or show_id not in self.shows:
                continue
            self.shows[show_id].setdefault("durations", []).append(seconds)
        for show_id, record in self.shows.items():
            key = norm(record["title"])
            self.by_title.setdefault(key, []).append(show_id)
            if record["year"] is not None:
                self.by_title_year.setdefault((key, record["year"]), []).append(show_id)

    def find(self, title, year):
        key = norm(title)
        exact = self.by_title_year.get((key, year))
        if exact:
            return exact[0]
        loose = self.by_title.get(key, [])
        return loose[0] if len(loose) == 1 else None


def load_catalogue(path):
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"show", "year", "dopamine", "format_min", "role"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f"ERROR: catalogue {path} is missing column(s): {', '.join(sorted(missing))}")
        rows = []
        for raw in reader:
            show = (raw.get("show") or "").strip()
            if not show:
                continue
            year_text = (raw.get("year") or "").strip()
            dopamine_text = (raw.get("dopamine") or "").strip()
            format_text = (raw.get("format_min") or "").strip()
            rows.append(
                {
                    "show": show,
                    "year": int(year_text) if year_text.isdigit() else None,
                    "role": (raw.get("role") or "").strip(),
                    "dopamine": int(dopamine_text) if dopamine_text.isdigit() else None,
                    "maturity": (raw.get("maturity") or "").strip(),
                    "format_min": int(format_text) if format_text.isdigit() else None,
                    "show_id": None,
                    "title": None,
                    "available": False,
                    "segment": False,
                }
            )
    return rows


def resolve_catalogue(rows, index):
    """Attach the stored show id and the segment-file verdict to each row."""
    for row in rows:
        title, year = expected_title(row["show"], row["year"])
        row["title"] = title
        show_id = index.find(title, year)
        row["show_id"] = show_id
        record = index.shows.get(show_id) if show_id is not None else None
        if record is None or record["episodes"] < 1:
            row["show_id"] = None
            row["available"] = False
            continue
        row["available"] = True
        row["title"] = record["title"]
        durations = record.get("durations") or []
        row["median_seconds"] = median(durations) if durations else None
        if row["format_min"] in (22, 24) and durations:
            average = row["median_seconds"]
            row["segment"] = average is not None and average < 15 * 60
    return rows


def band_allows(band, dopamine):
    if band is None or dopamine is None:
        return True
    return band[0] <= dopamine <= band[1]


def block_bands():
    """Union of the dopamine band of every slot a block appears in."""
    bands = {}
    for rows in TEMPLATE_GRID.values():
        for _start, block, band in rows:
            if band is None:
                bands[block] = None
            elif block not in bands:
                bands[block] = band
            elif bands[block] is not None:
                low, high = bands[block]
                bands[block] = (min(low, band[0]), max(high, band[1]))
    return bands


# A dedicated block with no available content would leave its slot empty, and
# the deco would drop twelve bumpers there. Fill the slot with the rotation
# that matches its band instead.
FALLBACK_ORDER = {
    None: ("CC", "BOOM", "TOONAMI", "AS"),
}


def fallback_block(band, block_ids):
    for name in FALLBACK_ORDER.get(band, FALLBACK_ORDER[None]):
        if name in block_ids:
            return name
    return next(iter(block_ids), None)


# --- upsert helpers (by name / number, never delete-and-recreate) -----------


def upsert_named_group(conn, table, name):
    row = conn.execute(f'SELECT "Id" FROM "{table}" WHERE "Name" = ?', (name,)).fetchone()
    if row is not None:
        return row["Id"]
    return conn.execute(f'INSERT INTO "{table}" ("Name") VALUES (?)', (name,)).lastrowid


def upsert_smart_collection(conn, name, query):
    row = conn.execute(
        'SELECT "Id", "Query" FROM "SmartCollection" WHERE "Name" = ?', (name,)
    ).fetchone()
    if row is not None:
        if row["Query"] != query:
            conn.execute(
                'UPDATE "SmartCollection" SET "Query" = ? WHERE "Id" = ?', (query, row["Id"])
            )
        return row["Id"]
    return conn.execute(
        'INSERT INTO "SmartCollection" ("Name", "Query") VALUES (?, ?)', (name, query)
    ).lastrowid


def upsert_collection(conn, name):
    row = conn.execute('SELECT "Id" FROM "Collection" WHERE "Name" = ?', (name,)).fetchone()
    if row is not None:
        return row["Id"]
    return conn.execute(
        'INSERT INTO "Collection" ("Name", "UseCustomPlaybackOrder") VALUES (?, 0)', (name,)
    ).lastrowid


def upsert_block(conn, group_id, name, now):
    row = conn.execute(
        'SELECT "Id" FROM "Block" WHERE "BlockGroupId" = ? AND "Name" = ?', (group_id, name)
    ).fetchone()
    if row is not None:
        conn.execute(
            '''UPDATE "Block" SET "Minutes" = ?, "StopScheduling" = ?, "DateUpdated" = ?
                WHERE "Id" = ?''',
            (30, BLOCK_STOP_SCHEDULING_AFTER_DURATION_END, now, row["Id"]),
        )
        return row["Id"]
    return conn.execute(
        '''INSERT INTO "Block" ("BlockGroupId", "DateUpdated", "Minutes", "Name", "StopScheduling")
           VALUES (?, ?, ?, ?, ?)''',
        (group_id, now, 30, name, BLOCK_STOP_SCHEDULING_AFTER_DURATION_END),
    ).lastrowid


def upsert_template(conn, group_id, name, now):
    row = conn.execute(
        'SELECT "Id" FROM "Template" WHERE "TemplateGroupId" = ? AND "Name" = ?',
        (group_id, name),
    ).fetchone()
    if row is not None:
        conn.execute('UPDATE "Template" SET "DateUpdated" = ? WHERE "Id" = ?', (now, row["Id"]))
        return row["Id"]
    return conn.execute(
        'INSERT INTO "Template" ("DateUpdated", "Name", "TemplateGroupId") VALUES (?, ?, ?)',
        (now, name, group_id),
    ).lastrowid


def upsert_deco(conn, group_id, name, spec, smart_ids):
    filler_mode, filler_type, filler_smart, trim_to_fit, dead_mode, dead_type, dead_smart = spec
    values = {
        "BreakContentMode": 0,
        "DeadAirFallbackCollectionType": dead_type,
        "DeadAirFallbackMode": dead_mode,
        "DeadAirFallbackSmartCollectionId": smart_ids.get(dead_smart) if dead_smart else None,
        "DefaultFillerCollectionType": filler_type,
        "DefaultFillerMode": filler_mode,
        "DefaultFillerSmartCollectionId": smart_ids.get(filler_smart) if filler_smart else None,
        "DefaultFillerTrimToFit": trim_to_fit,
        "GraphicsElementsMode": DECO_MODE_DISABLE,
        "UseGraphicsElementsDuringFiller": 0,
        "UseWatermarkDuringFiller": 0,
        "WatermarkMode": DECO_MODE_DISABLE,
    }
    row = conn.execute(
        'SELECT "Id" FROM "Deco" WHERE "DecoGroupId" = ? AND "Name" = ?', (group_id, name)
    ).fetchone()
    if row is not None:
        assignments = ", ".join(f'"{column}" = ?' for column in values)
        conn.execute(
            f'UPDATE "Deco" SET {assignments} WHERE "Id" = ?',
            (*values.values(), row["Id"]),
        )
        return row["Id"]
    columns = ["DecoGroupId", "Name", *values.keys()]
    placeholders = ", ".join("?" for _ in columns)
    quoted = ", ".join(f'"{column}"' for column in columns)
    return conn.execute(
        f'INSERT INTO "Deco" ({quoted}) VALUES ({placeholders})',
        (group_id, name, *values.values()),
    ).lastrowid


def upsert_deco_template(conn, group_id, name, now):
    row = conn.execute(
        'SELECT "Id" FROM "DecoTemplate" WHERE "DecoTemplateGroupId" = ? AND "Name" = ?',
        (group_id, name),
    ).fetchone()
    if row is not None:
        conn.execute(
            'UPDATE "DecoTemplate" SET "DateUpdated" = ? WHERE "Id" = ?', (now, row["Id"])
        )
        return row["Id"]
    return conn.execute(
        '''INSERT INTO "DecoTemplate" ("DateUpdated", "DecoTemplateGroupId", "Name")
           VALUES (?, ?, ?)''',
        (now, group_id, name),
    ).lastrowid


def insert_block_item(conn, block_id, index, collection_type, collection_id, media_item_id,
                      playback_order):
    conn.execute(
        '''INSERT INTO "BlockItem" ("Index", "BlockId", "CollectionType", "CollectionId",
                                   "MediaItemId", "MultiCollectionId", "SmartCollectionId",
                                   "PlaybackOrder", "IncludeInProgramGuide", "DisableWatermarks",
                                   "SearchQuery", "SearchTitle")
           VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, 1, 0, NULL, NULL)''',
        (index, block_id, collection_type, collection_id, media_item_id, playback_order),
    )


def opener_pool_has_items(conn, smart_name):
    query = SMART_COLLECTIONS.get(smart_name, "")
    if not query.startswith("type:other_video AND tag:"):
        return False
    tag = query.rsplit("tag:", 1)[1]
    row = conn.execute(
        'SELECT 1 FROM "Tag" WHERE "Name" = ? AND "OtherVideoMetadataId" IS NOT NULL LIMIT 1',
        (tag,),
    ).fetchone()
    return row is not None


def insert_block_item_guide(conn, block_id, index, collection_id, playback_order, guide):
    conn.execute(
        '''INSERT INTO "BlockItem" ("Index", "BlockId", "CollectionType", "CollectionId",
                                   "MediaItemId", "MultiCollectionId", "SmartCollectionId",
                                   "PlaybackOrder", "IncludeInProgramGuide", "DisableWatermarks",
                                   "SearchQuery", "SearchTitle")
           VALUES (?, ?, ?, ?, NULL, NULL, NULL, ?, ?, 0, NULL, NULL)''',
        (index, block_id, COLLECTION_TYPE_COLLECTION, collection_id, playback_order, guide),
    )


def insert_smart_block_item(conn, block_id, index, smart_id, playback_order):
    conn.execute(
        '''INSERT INTO "BlockItem" ("Index", "BlockId", "CollectionType", "CollectionId",
                                   "MediaItemId", "MultiCollectionId", "SmartCollectionId",
                                   "PlaybackOrder", "IncludeInProgramGuide", "DisableWatermarks",
                                   "SearchQuery", "SearchTitle")
           VALUES (?, ?, ?, NULL, NULL, NULL, ?, ?, 1, 0, NULL, NULL)''',
        (index, block_id, COLLECTION_TYPE_SMART_COLLECTION, smart_id, playback_order),
    )


def replace_collection_items(conn, collection_id, wanted):
    """Rewrite a collection's items only when the desired list differs.

    The playout enumerators key their position off these rows. Rebuilding an
    unchanged collection on every reseed moves that position and replays the
    opening items, so an unchanged collection is left exactly as it is.
    """
    current = [
        tuple(row)
        for row in conn.execute(
            'SELECT "MediaItemId" FROM "CollectionItem" WHERE "CollectionId" = ? ORDER BY rowid',
            (collection_id,),
        )
    ]
    if current == [tuple(w) for w in wanted]:
        return False
    conn.execute('DELETE FROM "CollectionItem" WHERE "CollectionId" = ?', (collection_id,))
    for (media_id,) in wanted:
        conn.execute(
            '''INSERT OR REPLACE INTO "CollectionItem" ("CollectionId", "MediaItemId",
                                                       "CustomIndex")
               VALUES (?, ?, NULL)''',
            (collection_id, media_id),
        )
    return True


def replace_block_items(conn, block_id, wanted):
    """Rewrite a block's items only when the desired rows differ."""
    columns = ('"Index", "CollectionType", "CollectionId", "MediaItemId", '
               '"SmartCollectionId", "PlaybackOrder", "IncludeInProgramGuide"')
    current = [
        tuple(row)
        for row in conn.execute(
            f'SELECT {columns} FROM "BlockItem" WHERE "BlockId" = ? ORDER BY "Index"',
            (block_id,),
        )
    ]
    if current == [tuple(w) for w in wanted]:
        return False
    conn.execute('DELETE FROM "BlockItem" WHERE "BlockId" = ?', (block_id,))
    for index, col_type, col_id, media_id, smart_id, order, guide in wanted:
        conn.execute(
            '''INSERT INTO "BlockItem" ("Index", "BlockId", "CollectionType", "CollectionId",
                                       "MediaItemId", "MultiCollectionId", "SmartCollectionId",
                                       "PlaybackOrder", "IncludeInProgramGuide", "DisableWatermarks",
                                       "SearchQuery", "SearchTitle")
               VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, 0, NULL, NULL)''',
            (index, block_id, col_type, col_id, media_id, smart_id, order, guide),
        )
    return True


def replace_template_items(conn, template_id, wanted):
    current = [
        tuple(row)
        for row in conn.execute(
            'SELECT "StartTime", "BlockId" FROM "TemplateItem" '
            'WHERE "TemplateId" = ? ORDER BY "StartTime"',
            (template_id,),
        )
    ]
    if current == [tuple(w) for w in wanted]:
        return False
    conn.execute('DELETE FROM "TemplateItem" WHERE "TemplateId" = ?', (template_id,))
    for start, block_id in wanted:
        conn.execute(
            '''INSERT INTO "TemplateItem" ("TemplateId", "BlockId", "StartTime")
               VALUES (?, ?, ?)''',
            (template_id, block_id, start),
        )
    return True


def replace_deco_template_items(conn, deco_template_id, wanted):
    current = [
        tuple(row)
        for row in conn.execute(
            'SELECT "DecoId", "StartTime", "EndTime" FROM "DecoTemplateItem" '
            'WHERE "DecoTemplateId" = ? ORDER BY "StartTime"',
            (deco_template_id,),
        )
    ]
    if current == [tuple(w) for w in wanted]:
        return False
    conn.execute(
        'DELETE FROM "DecoTemplateItem" WHERE "DecoTemplateId" = ?', (deco_template_id,)
    )
    for deco_id, start, end in wanted:
        conn.execute(
            '''INSERT INTO "DecoTemplateItem" ("DecoTemplateId", "DecoId", "StartTime",
                                              "EndTime")
               VALUES (?, ?, ?, ?)''',
            (deco_template_id, deco_id, start, end),
        )
    return True


# --- phase: libraries -------------------------------------------------------


def local_media_source_ids(conn):
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "LocalMediaSource" in tables:
        ids = {row[0] for row in conn.execute('SELECT "Id" FROM "LocalMediaSource"')}
        if ids:
            return ids
    return {1}


def find_library(conn, media_kind, source_ids):
    placeholders = ", ".join("?" for _ in source_ids)
    return conn.execute(
        f'''SELECT "Id" FROM "Library"
             WHERE "MediaKind" = ? AND "MediaSourceId" IN ({placeholders})
             ORDER BY "Id" LIMIT 1''',
        (media_kind, *sorted(source_ids)),
    ).fetchone()


def ensure_library_path(conn, library_id, path):
    row = conn.execute(
        'SELECT "Id" FROM "LibraryPath" WHERE "LibraryId" = ? AND "Path" = ?',
        (library_id, path),
    ).fetchone()
    if row is not None:
        print(f"    = LibraryPath {path} (library {library_id}, id {row['Id']})")
        return row["Id"]
    new_id = conn.execute(
        'INSERT INTO "LibraryPath" ("Path", "LibraryId", "LastScan") VALUES (?, ?, NULL)',
        (path, library_id),
    ).lastrowid
    print(f"    + LibraryPath {path} (library {library_id}, id {new_id})")
    return new_id


def library_path_rows(conn, path_ids):
    placeholders = ", ".join("?" for _ in path_ids)
    return conn.execute(
        f'SELECT "Id", "Path", "LastScan" FROM "LibraryPath" WHERE "Id" IN ({placeholders})',
        tuple(path_ids),
    ).fetchall()


def connect_readonly(db_path):
    """Read-only connection: the running service owns the write lock."""
    conn = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def wait_for_scans(db_path, path_ids, phase_start):
    deadline = time.monotonic() + SCAN_TIMEOUT_SECONDS
    reader = connect_readonly(db_path)
    try:
        while True:
            rows = library_path_rows(reader, path_ids)
            pending = []
            for row in rows:
                scanned = parse_db_datetime(row["LastScan"])
                if scanned is None or scanned <= phase_start:
                    pending.append(row["Path"])
            if not pending:
                print("    both libraries scanned")
                return True
            print(
                "    waiting for scan: "
                + ", ".join(pending)
                + f" (LastScan {', '.join(str(row['LastScan']) for row in rows)})"
            )
            if time.monotonic() >= deadline:
                print(
                    "ERROR: library scan did not finish within "
                    f"{SCAN_TIMEOUT_SECONDS // 60} minutes"
                )
                return False
            time.sleep(SCAN_POLL_SECONDS)
    finally:
        reader.close()


def phase_libraries(db_path, etv, service_control):
    phase_start = utc_now_dt()
    if service_control:
        service_stop()
    backup = backup_db(db_path)
    print(f"    backup: {backup}")

    conn = connect(db_path)
    try:
        sources = local_media_source_ids(conn)
        print(f"    local media sources: {', '.join(str(value) for value in sorted(sources))}")
        path_ids = []
        for media_kind, path in LIBRARY_PATHS:
            library = find_library(conn, media_kind, sources)
            if library is None:
                raise SystemExit(
                    f"ERROR: no local library with MediaKind={media_kind} (expected {path})"
                )
            path_ids.append(ensure_library_path(conn, library["Id"], path))
        wanted = {path for _, path in LIBRARY_PATHS}
        shows_library = find_library(conn, LIBRARY_MEDIA_KIND_SHOWS, sources)
        stale = conn.execute(
            'SELECT "Id", "Path" FROM "LibraryPath" WHERE "LibraryId" = ?',
            (shows_library["Id"],),
        ).fetchall()
        for row in stale:
            if row["Path"] in wanted:
                continue
            try:
                conn.execute('DELETE FROM "LibraryPath" WHERE "Id" = ?', (row["Id"],))
                print(f"    - LibraryPath {row['Path']} (retired; files stay on disk)")
            except sqlite3.IntegrityError:
                # LibraryFolder/MediaFile rows still point at it. The directory
                # is no longer mounted in the container, so the startup database
                # clean drops those files anyway; deleting the whole subtree by
                # hand would orphan Season/Episode rows.
                print(
                    f"    ! LibraryPath {row['Path']} still referenced by its "
                    "files; left in place (unmounted, so it prunes itself)"
                )
        conn.execute(
            "INSERT INTO ConfigElement (Key, Value) VALUES (?, ?) "
            "ON CONFLICT(Key) DO UPDATE SET Value = excluded.Value",
            ("scanner.library_refresh_interval", str(SCAN_INTERVAL_HOURS)),
        )
        conn.commit()
        print(f"    periodic scan interval: {SCAN_INTERVAL_HOURS} h (manual rescan is the trigger)")
    finally:
        conn.close()

    if not service_control:
        print("    (service control unavailable: skipped start and scan wait)")
        return 0

    # ErsatzTV scans libraries at startup, so no scan call is made: the /api/*
    # routes of this build answer 401 without a credential (and /api/libraries
    # is absent), so the restart is the only trigger available. A non-null
    # LastScan suppresses that startup scan, so clear it first; otherwise the
    # wait below would sit until the periodic scanner comes round.
    conn = connect(db_path)
    try:
        for path_id in path_ids:
            conn.execute(
                "UPDATE LibraryPath SET LastScan = NULL WHERE Id = ?", (path_id,)
            )
        conn.commit()
    finally:
        conn.close()

    service_start()
    if not wait_until_serving(etv):
        print(f"ERROR: ersatztv did not answer {etv}/")
        return 1
    print("    service is serving; waiting for the startup scan")

    return 0 if wait_for_scans(db_path, path_ids, phase_start) else 1


# --- phase: schedule --------------------------------------------------------


def phase_schedule(db_path, etv, catalogue_path, service_control):
    catalogue = load_catalogue(catalogue_path)
    if service_control:
        service_stop()
    backup = backup_db(db_path)
    print(f"    backup: {backup}")

    conn = connect(db_path)
    summary = {}
    try:
        catalogue = resolve_catalogue(catalogue, ShowIndex(conn))
        print(f"    catalogue: {catalogue_path} ({len(catalogue)} rows)")

        conn.execute("BEGIN IMMEDIATE")
        try:
            summary = write_schedule(conn, catalogue)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        print_summary(db_path, catalogue_path, summary)
    finally:
        conn.close()

    if not service_control:
        print("    (service control unavailable: skipped playout reset)")
        return 0

    # The restart is the rebuild trigger: it re-reads the schedule it just got.
    # /api/channels/{n}/playout/reset needs a credential this build accepts, so
    # it is only used when ETV_API_KEY is exported.
    service_start()
    if not API_KEY:
        print("    playout rebuild triggered by the service restart (ETV_API_KEY unset, no reset call)")
        return 0

    if not wait_until_serving(etv):
        print(f"ERROR: ersatztv did not answer {etv}/")
        return 1
    status = http_post(f"{etv}/api/channels/{CHANNEL_NUMBER}/playout/reset")
    print(f"    POST /api/channels/{CHANNEL_NUMBER}/playout/reset -> {status}")
    return 0


def plan_rotations(catalogue):
    """Rotation name -> available members and the items a 30-minute block needs.

    A show whose episodes run well under the slot length cannot sit in a
    rotation of 22-minute shows: one 7-minute episode there leaves 23 minutes
    for the deco. Those rows all air in the SHORTS rotation instead, which
    schedules enough items to fill the slot.
    """
    members = {name: [] for name in ROTATIONS}
    for row in catalogue:
        if not row["available"]:
            continue
        name = row["role"]
        if row.get("segment") and name in members:
            name = "R-SHORTS"
        if name in members:
            members[name].append(row)
    items = {}
    for name, picked in members.items():
        durations = [
            row["median_seconds"] for row in picked if row.get("median_seconds")
        ]
        average = median(durations) if durations else None
        if average is None:
            items[name] = 1
        else:
            # A slot is 30 minutes; never schedule past it.
            items[name] = max(1, int(29 * 60 // average))
    return members, items


def plan_dedicated(catalogue, bands):
    """Dedicated block -> catalogue row, skipping blocks with no content."""
    used = set()
    chosen = {}
    for block in DEDICATED_BLOCKS:
        band = bands.get(block)
        pick = next(
            (row for row in catalogue if row["role"] == block and row["available"]), None
        )
        if pick is None:
            pick = pick_alternate(catalogue, block, band, used)
        # No generic BENCH fallback: a block whose show is not fetched must
        # leave its slot to the band fallback, not air an unrelated reserve.
        if pick is None:
            warn(f"{block}: no content")
            continue
        used.add(pick["show_id"])
        chosen[block] = pick
    return chosen


def pick_alternate(catalogue, block, band, used):
    for entry in ALTERNATES.get(block, ()):
        if entry.startswith("@"):
            role = entry[1:]
            match = lambda row: row["role"] == role  # noqa: E731
        else:
            wanted = norm(entry)
            match = lambda row: norm(row["show"]) == wanted  # noqa: E731
        for row in catalogue:
            if not match(row) or not row["available"]:
                continue
            if row["show_id"] in used or not band_allows(band, row["dopamine"]):
                continue
            return row
    return None


def tag_bumpers(conn):
    """Tag block-specific bumper folders so their smart collections fill them.

    Tags live on the OtherVideoMetadata row; the folder is the only signal the
    scanner keeps, so the tag is written here on every schedule reseed.
    """
    folders = (
        ("%breaks/toonami/%", "toonami"),
        ("%breaks/adultswim/%", "adultswim"),
        ("%breaks/toonami-reels/%", "toonreel"),
        ("%breaks/toonami-bumpreels/%", "toonamireel"),
        ("%cartoon-channel/breakreel/%", "breakreel"),
        ("%breaks/adultswim-reels/%", "asreel"),
        ("%breaks/tt-reels/%", "ttreel"),

    )
    for pattern, tag in folders:
        rows = conn.execute(
            '''SELECT m."Id" FROM "OtherVideoMetadata" m
               WHERE m."OriginalTitle" LIKE ?''',
            (pattern,),
        ).fetchall()
        for row in rows:
            exists = conn.execute(
                'SELECT 1 FROM "Tag" WHERE "Name" = ? AND "OtherVideoMetadataId" = ?',
                (tag, row["Id"]),
            ).fetchone()
            if exists is None:
                conn.execute(
                    'INSERT INTO "Tag" ("Name", "OtherVideoMetadataId") VALUES (?, ?)',
                    (tag, row["Id"]),
                )
    # Opener cards live one folder per show key: openers/<key>/card.mp4.
    rows = conn.execute(
        'SELECT "Id", "OriginalTitle" FROM "OtherVideoMetadata" '
        'WHERE "OriginalTitle" LIKE ?',
        ('%breaks/openers/%',),
    ).fetchall()
    for row in rows:
        parts = row["OriginalTitle"].split("/breaks/openers/", 1)
        if len(parts) != 2 or "/" not in parts[1]:
            continue
        key = parts[1].split("/", 1)[0].lower()
        tag = f"opener-{key}"
        exists = conn.execute(
            'SELECT 1 FROM "Tag" WHERE "Name" = ? AND "OtherVideoMetadataId" = ?',
            (tag, row["Id"]),
        ).fetchone()
        if exists is None:
            conn.execute(
                'INSERT INTO "Tag" ("Name", "OtherVideoMetadataId") VALUES (?, ?)',
                (tag, row["Id"]),
            )

    # "Up next" reels carry their show key in the file name: asn-<key>-NN.mp4
    rows = conn.execute(
        'SELECT "Id", "OriginalTitle" FROM "OtherVideoMetadata" '
        'WHERE "OriginalTitle" LIKE ?',
        ('%breaks/as-next-reels/%',),
    ).fetchall()
    for row in rows:
        name = os.path.basename(row["OriginalTitle"])
        match = re.match(r"asn-([a-z0-9-]+?)-\d+\.mp4$", name)
        if not match:
            continue
        tag = "asnext-" + match.group(1)
        exists = conn.execute(
            'SELECT 1 FROM "Tag" WHERE "Name" = ? AND "OtherVideoMetadataId" = ?',
            (tag, row["Id"]),
        ).fetchone()
        if exists is None:
            conn.execute(
                'INSERT INTO "Tag" ("Name", "OtherVideoMetadataId") VALUES (?, ?)',
                (tag, row["Id"]),
            )


def fallback_filler(spec, conn, smart_ids):
    """A deco with an empty bumper pool keeps the reels rather than silence."""
    mode, ctype, smart_name, trim, da_mode, da_type, da_smart = spec
    if ctype != COLLECTION_TYPE_SMART_COLLECTION or not smart_name:
        return spec
    query = SMART_COLLECTIONS.get(smart_name)
    if query is None:
        return spec
    if query.startswith("type:other_video AND tag:"):
        tag = query.rsplit("tag:", 1)[1]
        count = conn.execute(
            'SELECT count(*) FROM "Tag" WHERE "Name" = ? AND "OtherVideoMetadataId" IS NOT NULL',
            (tag,),
        ).fetchone()[0]
        if count:
            return spec
        warn(f"{smart_name}: empty bumper pool, deco airs {FILLER_COLLECTION}")
        return (mode, COLLECTION_TYPE_SMART_COLLECTION, FILLER_COLLECTION, trim,
                da_mode, da_type, da_smart)
    return spec


def write_schedule(conn, catalogue):
    now = utc_now()
    bands = block_bands()
    tag_bumpers(conn)
    smart_ids = {
        name: upsert_smart_collection(conn, name, query)
        for name, query in SMART_COLLECTIONS.items()
    }
    rotations, rotation_items = plan_rotations(catalogue)
    dedicated = plan_dedicated(catalogue, bands)

    # Collections + items.
    collection_ids = {}
    rotation_plan = {}
    for name in ROTATIONS:
        collection_id = upsert_collection(conn, name)
        collection_ids[name] = collection_id
        members = rotations[name]
        source = name
        if not members:
            # Only an empty rotation falls back; two or three shows still fill
            # slots, and dropping them would take them off air entirely.
            source = ROTATION_FALLBACK[name]
        wanted = []
        for row in members:
            if row.get("role") in ("R-AB", "R-TTG"):
                # Two block items need two short episodes; the paired 23-minute
                # files would overflow the slot. Collect single segments only.
                short = conn.execute(
                    '''SELECT e."Id" FROM "Episode" e
                       JOIN "MediaVersion" mv ON mv."EpisodeId" = e."Id"
                       JOIN "Season" se ON se."Id" = e."SeasonId"
                       WHERE se."ShowId" = ? AND mv."Duration" < "00:15:00"''',
                    (row["show_id"],),
                ).fetchall()
                wanted.extend((episode_id,) for (episode_id,) in short)
                continue
            wanted.append((row["show_id"],))
        replace_collection_items(conn, collection_id, wanted)
        rotation_plan[name[2:]] = {
            "collection": name,
            "members": members,
            "source": source,
            "fallback_members": rotations[source] if source != name else None,
            "items": rotation_items[source],
        }

    # Opener pools as normal collections: the smart-collection BlockItem path
    # is unverified on this build, and dedicated blocks already use collections.
    def collect_opener(tag):
        return [
            row[0]
            for row in conn.execute(
                '''SELECT DISTINCT ov."Id" FROM "OtherVideo" ov
                   JOIN "OtherVideoMetadata" m ON m."OtherVideoId" = ov."Id"
                   JOIN "Tag" t ON t."OtherVideoMetadataId" = m."Id"
                   WHERE t."Name" = ?''',
                (tag,),
            )
        ]

    def opener_collection(name, media_ids):
        collection_id = upsert_collection(conn, f"C-{name}")
        replace_collection_items(conn, collection_id, [(media_id,) for media_id in media_ids])
        return collection_id, len(media_ids)

    generic_ids = collect_opener("opener-as")
    opener_collections = {}
    opener_keys = ["toon", "toonami", "as", "tt"]
    opener_keys += [block.replace("AS-", "").lower() for block in AS_SLOT_SHOWS]
    for key in opener_keys:
        ids = collect_opener(f"opener-{key}")
        if not ids:
            ids = collect_opener("opener-toon") or generic_ids
        opener_collections[key] = opener_collection(f"OPEN-{key}", ids)

    # Blocks + items (the block drops the collection's R- prefix).
    block_group_id = upsert_named_group(conn, "BlockGroup", GROUP_NAME)
    block_ids = {}
    for collection in ROTATIONS:
        block_name = collection[2:]
        block_id = upsert_block(conn, block_group_id, block_name, now)
        block_ids[block_name] = block_id
        plan = rotation_plan[block_name]
        if block_name == "TOONAMI":
            okey = "toonami"
        elif block_name.startswith("AS"):
            okey = "as"
        else:
            okey = "toon"
        wanted = []
        index = 1
        opener = opener_collections.get(okey)
        if opener and opener[1] > 0:
            wanted.append((index, COLLECTION_TYPE_COLLECTION, opener[0],
                           None, None, PLAYBACK_ORDER_SHUFFLE, 0))
            index += 1
        for _ in range(plan["items"]):
            wanted.append((index, COLLECTION_TYPE_COLLECTION, collection_ids[plan["source"]],
                           None, None, PLAYBACK_ORDER_SHUFFLE, 1))
            index += 1
        replace_block_items(conn, block_id, wanted)
        plan["block_id"] = block_id

    for name in DEDICATED_BLOCKS:
        if name not in dedicated:
            continue
        row = dedicated[name]
        block_id = upsert_block(conn, block_group_id, name, now)
        block_ids[name] = block_id
        # A single-show collection, not a TelevisionShow item: the collection
        # enumerator is the path known to fill blocks on this build, and with
        # one member it still plays the show in season/episode order.
        serial_name = f"C-{name}"
        serial_id = upsert_collection(conn, serial_name)
        replace_collection_items(conn, serial_id, [(row["show_id"],)])
        # A dedicated block with two show items replayed the same episode
        # (S07E47 twice with TTG), so the show contributes one item. An opener
        # card may precede it: fixed slots play bumper -> show, which is the
        # faithful order.
        if name.startswith("AS-"):
            opener_pool = name.replace("AS-", "").lower()
        elif name.startswith("TOON-"):
            opener_pool = "toonami"
        elif name == "TT":
            opener_pool = "tt"
        else:
            opener_pool = "toon"
        index = 1
        wanted = []
        opener = opener_collections.get(opener_pool) or opener_collections.get("toon")
        if opener and opener[1] > 0:
            # The opener is a 6-second card: keep it out of the programme guide
            # so the slot is titled by the show, not by the card's file name.
            wanted.append(
                (index, COLLECTION_TYPE_COLLECTION, opener[0],
                 None, None, PLAYBACK_ORDER_SHUFFLE, 0)
            )
            index += 1
        wanted.append(
            (index, COLLECTION_TYPE_COLLECTION, serial_id,
             None, None, PLAYBACK_ORDER_SEASON_EPISODE, 1)
        )
        replace_block_items(conn, block_id, wanted)
        dedicated[name] = dict(row, block_id=block_id, items=index)

    # Templates + items (omitted blocks drop their grid rows).
    template_group_id = upsert_named_group(conn, "TemplateGroup", GROUP_NAME)
    template_ids = {}
    template_plan = {}
    for name, rows in TEMPLATE_GRID.items():
        template_id = upsert_template(conn, template_group_id, name, now)
        template_ids[name] = template_id
        wanted = []
        written = 0
        for start, block, band in rows:
            target = block
            if target not in block_ids:
                if block == "LUPIN" and "BOOM-HV" in block_ids:
                    target = "BOOM-HV"
                    warn(f"{name} {start}: LUPIN has no content, airs BOOM-HV")
                elif block == "LUPIN2" and "BOOM" in block_ids:
                    target = "BOOM"
                    warn(f"{name} {start}: LUPIN2 has no content, airs BOOM")
                elif block == "AB" and "CC" in block_ids:
                    target = "CC"
                    warn(f"{name} {start}: AB has no content, airs CC")
                elif block == "POKE" and "TT" in block_ids:
                    target = "TT"
                    warn(f"{name} {start}: POKE has no content, airs TT")
                elif block.startswith("AS-") and "AS" in block_ids:
                    # An unfetched Adult Swim block keeps the slot in the adult
                    # rotation instead of dropping a kids show there.
                    target = "AS"
                    warn(f"{name} {start}: {block} has no content, airs AS")
                else:
                    target = fallback_block(band, block_ids)
                    if target is None:
                        continue
                    warn(f"{name} {start}: {block} has no content, airs {target}")
            wanted.append((start, block_ids[target]))
            written += 1
        replace_template_items(conn, template_id, wanted)
        template_plan[name] = {"items": written, "rows": len(rows)}

    # Decos.
    deco_group_id = upsert_named_group(conn, "DecoGroup", GROUP_NAME)
    deco_ids = {
        name: upsert_deco(conn, deco_group_id, name,
                          fallback_filler(spec, conn, smart_ids), smart_ids)
        for name, spec in DECO_SPECS.items()
    }

    # Deco templates + items.
    deco_template_group_id = upsert_named_group(conn, "DecoTemplateGroup", GROUP_NAME)
    deco_template_ids = {}
    deco_template_plan = {}
    for name, windows in build_deco_windows(set(dedicated)).items():
        deco_template_id = upsert_deco_template(
            conn, deco_template_group_id, name, now
        )
        deco_template_ids[name] = deco_template_id
        replace_deco_template_items(
            conn,
            deco_template_id,
            [(deco_ids[deco_name], start, end) for start, end, deco_name in windows],
        )
        deco_template_plan[name] = {"windows": len(windows)}

    # Channel.
    channel = ensure_channel(conn, now)

    # Playout + playout templates.
    playout = ensure_playout(conn, channel["id"], deco_ids["DECO-CN"])
    # BlockItem ids change on every reseed, so the history they carry is stale:
    # its keys point at old ids and every enumerator exhausts, which fills the
    # channel with bumpers. The playout is rebuilt from scratch on restart.
    for table in ("PlayoutItemGraphicsElement", "PlayoutItemWatermark", "PlayoutItem"):
        conn.execute(f'DELETE FROM "{table}" WHERE "PlayoutId" = ?', (playout["id"],))
    conn.execute('DELETE FROM "PlayoutHistory" WHERE "PlayoutId" = ?', (playout["id"],))
    conn.execute('DELETE FROM "PlayoutTemplate" WHERE "PlayoutId" = ?', (playout["id"],))
    for index, days, template_name, deco_template_name in PLAYOUT_TEMPLATES:
        conn.execute(
            '''INSERT INTO "PlayoutTemplate" ("DateUpdated", "DaysOfMonth", "DaysOfWeek",
                                             "DecoTemplateId", "EndDay", "EndMonth", "Index",
                                             "LimitToDateRange", "MonthsOfYear", "PlayoutId",
                                             "StartDay", "StartMonth", "TemplateId",
                                             "EndYear", "StartYear")
               VALUES (?, ?, ?, ?, 31, 12, ?, 0, ?, ?, 1, 1, ?, NULL, NULL)''',
            (
                now,
                ALL_DAYS_OF_MONTH,
                json.dumps(days, separators=(",", ":")),
                deco_template_ids[deco_template_name],
                index,
                ALL_MONTHS,
                playout["id"],
                template_ids[template_name],
            ),
        )

    return {
        "smart": smart_ids,
        "rotations": rotation_plan,
        "dedicated": dedicated,
        "templates": template_plan,
        "decos": deco_ids,
        "deco_templates": deco_template_plan,
        "channel": channel,
        "playout": playout,
    }


def ensure_channel(conn, now):
    row = conn.execute(
        'SELECT "Id" FROM "Channel" WHERE "Number" = ?', (CHANNEL_NUMBER,)
    ).fetchone()
    source = conn.execute(
        'SELECT * FROM "Channel" WHERE "Number" = ?', (CHANNEL_SOURCE_NUMBER,)
    ).fetchone()
    if source is not None:
        copied = {field: source[field] for field in CHANNEL_COPY_FIELDS}
        source_note = f"channel {CHANNEL_SOURCE_NUMBER}"
    else:
        profile = conn.execute(
            'SELECT "Id" FROM "FFmpegProfile" WHERE "Name" = ?', (FALLBACK_PROFILE_NAME,)
        ).fetchone()
        if profile is None:
            raise SystemExit(
                f"ERROR: channel {CHANNEL_SOURCE_NUMBER} is missing and no FFmpeg profile "
                f"named {FALLBACK_PROFILE_NAME!r} exists"
            )
        copied = {field: 0 for field in CHANNEL_COPY_FIELDS}
        copied["FFmpegProfileId"] = profile["Id"]
        copied["StreamingMode"] = 5
        source_note = f"profile {FALLBACK_PROFILE_NAME!r}"

    values = {
        **copied,
        "Name": CHANNEL_NAME,
        "Number": CHANNEL_NUMBER,
        "Group": "Cartoons",
        "SortNumber": 2.0,
        "PreferredAudioLanguageCode": "eng",
        "IsEnabled": 1,
        "ShowInEpg": 1,
        "WatermarkId": None,
        "StreamSelectorMode": 0,
    }
    if row is not None:
        assignments = ", ".join(f'"{column}" = ?' for column in values)
        conn.execute(
            f'UPDATE "Channel" SET {assignments} WHERE "Id" = ?',
            (*values.values(), row["Id"]),
        )
        return {"id": row["Id"], "created": False, "source": source_note}

    values["UniqueId"] = str(uuid.uuid4())
    columns = list(values)
    placeholders = ", ".join("?" for _ in columns)
    quoted = ", ".join(f'"{column}"' for column in columns)
    new_id = conn.execute(
        f'INSERT INTO "Channel" ({quoted}) VALUES ({placeholders})', list(values.values())
    ).lastrowid
    return {"id": new_id, "created": True, "source": source_note}


def ensure_playout(conn, channel_id, deco_id):
    row = conn.execute(
        'SELECT "Id", "Seed" FROM "Playout" WHERE "ChannelId" = ?', (channel_id,)
    ).fetchone()
    if row is not None:
        conn.execute(
            '''UPDATE "Playout" SET "ScheduleKind" = ?, "ProgramScheduleId" = NULL,
                                    "DecoId" = ?
                WHERE "Id" = ?''',
            (PLAYOUT_SCHEDULE_KIND_BLOCK, deco_id, row["Id"]),
        )
        return {"id": row["Id"], "created": False, "seed": row["Seed"]}
    seed = int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF
    new_id = conn.execute(
        '''INSERT INTO "Playout" ("ChannelId", "DailyRebuildTime", "DecoId",
                                  "OnDemandCheckpoint", "ProgramScheduleId", "ScheduleFile",
                                  "ScheduleKind", "Seed")
           VALUES (?, NULL, ?, NULL, NULL, NULL, ?, ?)''',
        (channel_id, deco_id, PLAYOUT_SCHEDULE_KIND_BLOCK, seed),
    ).lastrowid
    return {"id": new_id, "created": True, "seed": seed}


def print_summary(db_path, catalogue_path, summary):
    print("==> Smart collections")
    for name in SMART_COLLECTIONS:
        print(f"    {name:<12} {SMART_COLLECTIONS[name]}")

    print("==> Rotations")
    for collection in ROTATIONS:
        block_name = collection[2:]
        plan = summary["rotations"][block_name]
        line = (
            f"    {block_name:<14} collection {plan['collection']} "
            f"({len(plan['members'])} show(s)), {plan['items']} item(s)"
        )
        if plan["source"] != plan["collection"]:
            line += (
                f"; no shows, so it airs the fallback collection "
                f"{plan['source']} ({len(plan['fallback_members'])} show(s))"
            )
        print(line)

    print("==> Dedicated blocks")
    for name in DEDICATED_BLOCKS:
        plan = summary["dedicated"].get(name)
        if plan is None:
            print(f"    {name:<14} omitted (no content)")
            continue
        segment = ", segment files" if plan["items"] > 1 else ""
        print(
            f"    {name:<14} show {plan['title']} (id {plan['show_id']}), "
            f"{plan['items']} item(s){segment}"
        )

    print("==> Templates")
    for name in TEMPLATE_GRID:
        plan = summary["templates"][name]
        skipped = plan["rows"] - plan["items"]
        line = f"    {name:<12} {plan['items']} item(s)"
        if skipped:
            line += f" ({skipped} row(s) skipped, block omitted)"
        print(line)

    print("==> Decos")
    for name, spec in DECO_SPECS.items():
        filler_mode, _filler_type, filler_smart, trim, dead_mode, _dead_type, dead_smart = spec
        filler = f"{filler_smart or 'none'} (mode {filler_mode}, trim {trim})"
        dead = f"{dead_smart or 'none'} (mode {dead_mode})"
        print(f"    {name:<13} id {summary['decos'][name]}  filler {filler}  dead air {dead}")

    print("==> Deco templates")
    for name in summary["deco_templates"]:
        print(f"    {name:<12} {summary['deco_templates'][name]['windows']} window(s)")

    channel = summary["channel"]
    state = "new" if channel["created"] else "updated"
    print(
        f"==> Channel\n    id {channel['id']}  number {CHANNEL_NUMBER}  {CHANNEL_NAME} "
        f"({state}, values from {channel['source']})"
    )

    playout = summary["playout"]
    state = "new" if playout["created"] else "updated"
    print(
        f"==> Playout\n    id {playout['id']}  channel {channel['id']}  seed {playout['seed']} "
        f"({state})  {len(PLAYOUT_TEMPLATES)} playout template(s)"
    )

    print(f"==> WARN ({len(WARNINGS)})")
    for message in WARNINGS:
        print(f"    WARN {message}")
    print(f"==> Done (db {db_path}, catalogue {catalogue_path})")


# --- entry point ------------------------------------------------------------


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Seed the ErsatzTV cartoon channel (number 2) from catalogue.csv.",
        epilog="Runs as root on the NAS under `nix shell nixpkgs#python3`.",
    )
    parser.add_argument(
        "--phase",
        required=True,
        choices=("libraries", "schedule"),
        help="libraries: LibraryPath rows + startup scan wait; "
        "schedule: blocks, decos, channel, playout",
    )
    parser.add_argument("--catalogue", required=True, help="catalogue.csv path")
    parser.add_argument("--db", default=DEFAULT_DB, help=f"ErsatzTV SQLite database (default {DEFAULT_DB})")
    parser.add_argument("--etv", default=DEFAULT_ETV, help=f"ErsatzTV base URL (default {DEFAULT_ETV})")
    args = parser.parse_args(argv)

    db_path = os.path.abspath(args.db)
    if not os.path.isfile(db_path):
        print(f"ERROR: database not found: {db_path}")
        return 1
    if not os.path.isfile(args.catalogue):
        print(f"ERROR: catalogue not found: {args.catalogue}")
        return 1
    etv = args.etv.rstrip("/")

    print(f"==> ErsatzTV seed: cartoon channel {CHANNEL_NUMBER} ({args.phase})")
    print(f"    db: {db_path}")
    service_control, reason = service_control_available()
    if not service_control:
        print(f"WARN: service control unavailable ({reason})")

    if args.phase == "libraries":
        return phase_libraries(db_path, etv, service_control)
    return phase_schedule(db_path, etv, args.catalogue, service_control)


if __name__ == "__main__":
    sys.exit(main())
