# Channel audio and music

## Music video pool

The pool is every video file under `/media/Videos/Music Videos` with a video
stream, minus files whose relative path matches any of the seven artist names
in `music-blocklist.json` (case-insensitive):

Fever Ray, I Kissed a Girl, Katy Perry, Kelis, Lady Gaga, Miley Cyrus,
Pussycat Dolls.

Audio-only files are excluded. The normal library yields 551 tracks (575 MP4
files after pruning minus 24 blocklisted files; one `.m4a` is audio-only).
Every normal slot draws from a persistent shuffle bag of this full pool: each
track plays once before the bag reshuffles, and the bag state survives replans.
A track that cannot leave at least 30 seconds of off-air bed in the slot remains
in the bag for a later slot; music is never trimmed.

## Holiday music pool

Holiday music lives under
`/media/Videos/Music Videos/Cartoon Channel Holiday Lofi/<Holiday>/`. The
scheduler marks these assets with `season` from the subfolder name and removes
them from the normal pool. On an active holiday date it chooses the matching
pool instead. When the matching holiday pool is populated, a holiday slot does
not fall back to normal music; if a holiday track does not fit, the scheduler
chooses a different episode or leaves the tail to the prior slot.

- **Christmas** (7 tracks): *HOLIDAY SEASON SONGS !!* by Loyalty Freak Music.
  Source: <https://archive.org/details/loyalty-freak-music-holiday-season-songs>.
- **Halloween** (12 tracks, excludes the 32-second "We all gonna die !!" clip):
  *Witchy, Batty, Spooky, Halloween In September !!* by Loyalty Freak Music.
  Source: <https://archive.org/details/LoyaltyFreakMusic-WitchyBattySpookyHalloweenInSeptember>.
- Both albums are CC0 1.0 Universal. `scripts/oneshot/cn_holiday_music.py`
  downloads the MP3 files and album cover, then builds 1280x720 H.264/AAC MP4
  videos with the cover as the visual.

## Off-air music bed

The bed placed after the music video is one of the five existing files
`offair-music-01.mp4` through `offair-music-05.mp4` under
`/media/Videos/Other Videos/cartoon-channel/offair`. Each is 600 seconds. One
bed is chosen at random per slot and trimmed from the start with `out_point_ms`
to the slot end. A remainder over 600 seconds emits consecutive items of the
same bed and trims the last one. A missing placeholder set is a hard plan
error.

The beds loop background music from **LOFI AMBIENT SONGS !** by *Loyalty Freak
Music*, released under
[CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/).

- Source: <https://archive.org/details/loyalty-freak-music-lofi-ambient-songs>
- Tracks used: 01 Lack of Color – Drowning in your smile,
  02 Lack of Color – Dancing in the street, 03 Lack of Color – Aeroplane,
  04 Lack of Color – I'm glad you are here with me.

CC0 needs no attribution on air; this file records provenance for the repo.

## Loudness and output

ErsatzTV Next normalizes every bumper, episode, music video, and bed with
`loudnorm`: integrated target -21.5 LUFS, range target 11, true peak -2 dBTP.
Audio is transcoded to stereo AAC at 160 kbit/s and 48 kHz. Video is copied for
H.264/HEVC and transcoded to H.264 otherwise, with no fixed width or height.

## Bumpers

Bumpers and normal music videos in the archives are the operator's own
material. Holiday music videos use the CC0 Loyalty Freak Music albums above.
