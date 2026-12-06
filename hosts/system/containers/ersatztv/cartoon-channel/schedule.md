# Cartoon channel schedule

Weekly grid for channel 2 (`Cartoon Network Classic`). Every slot is 30 minutes.
The seeder (`scripts/oneshot/ersatztv-seed-cartoons.py`) reads this grid as
block templates and deco templates; `catalogue.csv` `role` decides which
rotation a show belongs to.

## 1. Categories

The catalogue maps every show to one rotation. A rotation is a shuffled
collection, so any member can follow any other, but the era and tone stay.

| Rotation | Content |
|---|---|
| `BOOM` | Classic cartoons, 1980s and earlier |
| `BOOM-HV` | High-value Boomerang: Dragon Ball, G.I. Joe, Lupin the 3rd, DuckTales, ThunderCats, Transformers, He-Man, Jonny Quest, Scooby-Doo, Flintstones |
| `CC` | Cartoon Cartoon: late-90s and later kids comedy, episodic |
| `CC-HV` | High-value Cartoon Cartoon: Kim Possible, Ben 10, Megas XLR, Adventure Time |
| `CC-SERIAL` | Light serial kids shows: Xiaolin Showdown, Totally Spies!, Danny Phantom, Digimon |
| `SERIOUS` | Semi-serialized action: Batman TAS, TMNT 2003, Avatar, Samurai Jack, Justice League |
| `TOONAMI` | Shonen and action anime: Dragon Ball Z, Naruto, Yu-Gi-Oh!, Shaman King, IGPX |
| `AS` | Adult Swim: Cowboy Bebop, Trigun, Samurai Champloo, Outlaw Star, The Big O, plus the 2026 expansion |
| `SHORTS` | Seven-minute cartoons: Looney Tunes, Tom and Jerry, Popeye, Pink Panther |

`Dragon Ball GT` stays `BENCH` until `Dragon Ball Z` exhausts; promoting it is a
manual move of its role to `R-TOONAMI` after Z's play history ends.

## 2. Weekly grid

Server local time. All days run 48 half-hour slots; nothing is ever dead air.

**Every day, 00:00-09:00**

| Time | Block |
|---|---|
| 00:00-06:30 | `BOOM` |
| 07:00-08:30 | `BOOM-HV` (the serial high-value cluster) |

**Weekdays (Monday-Thursday)**

| Time | Block |
|---|---|
| 09:00-14:00 | `BOOM` |
| 14:30-17:30 | `CC` |
| 18:00, 18:30, 19:30 | `CC-SERIAL` |
| 19:00 | `SERIOUS` (one serious show) |
| 20:00-23:30 | `AS` (random); 20:00 is the adult block start |

**Friday**

| Time | Block |
|---|---|
| 09:00-14:00 | `BOOM` |
| 14:30-17:30 | `CC` |
| 18:00-19:30 | `SERIOUS` (a cluster around 19:00) |
| 20:00 | `AS-FRI` (Cowboy Bebop) |
| 20:30-23:30 | `AS` |

**Saturday and Sunday**

| Time | Block |
|---|---|
| 09:00-11:00 | `SERIOUS` |
| 11:30-15:30 | `CC` |
| 16:00-17:00 | `CC-HV` |
| 17:30 | `CC` |
| 18:00 | `TOON-SAT` (Dragon Ball Z) / `TOON-SUN` (Naruto) |
| 18:30-19:30 | `TOONAMI` |
| 20:00 | `AS-SAT` (Trigun) / `AS-SUN` (Samurai Champloo) |
| 20:30-23:30 | curated lineup, one show per slot (below) |

## 3. Breaks

Gaps between episodes are break reels, never a stack of bumpers. A reel is
`cn_breakreels.py`: one bumper, one music video, one off-air bed, rendered
1280x720 H.264 + AAC and loudness-matched to the shows.

- The main pool (`tag:breakreel`) rotates five CC0 beds and never repeats a
  song inside a batch.
- `DECO-TOONAMI` (18:00-20:00, Sat/Sun) uses `tag:toonreel`: reels built from
  the Toonami bumper folder.
- `DECO-AS` (20:00-24:00, every night) uses `tag:asreel`: reels built from the
  `[adult swim]` cards in `breaks/adultswim`.
- A deco whose reel pool is empty falls back to the main reel pool, so a gap
  can never be silent or fill with bare bumpers.

### Weekend Adult Swim lineups

Weekend nights are curated, not shuffled: eight distinct shows, one per slot.
The weekday window keeps the `AS` rotation.

| Slot | Friday | Saturday | Sunday |
|---|---|---|---|
| 20:00 | `AS-FRI`: Cowboy Bebop | `AS-SAT`: Trigun | `AS-SUN`: Samurai Champloo |
| 20:30 | `AS-FRI-1`: Trigun | `AS-SAT-1`: Cowboy Bebop | `AS-SUN-1`: Cowboy Bebop |
| 21:00 | `AS-FRI-2`: Samurai Champloo | `AS-SAT-2`: Outlaw Star | `AS-SUN-2`: Trigun |
| 21:30 | `AS-FRI-3`: Outlaw Star | `AS-SAT-3`: The Big O | `AS-SUN-3`: Outlaw Star |
| 22:00 | `AS-FRI-4`: The Big O | `AS-SAT-4`: Rick and Morty | `AS-SUN-4`: The Big O |
| 22:30 | `AS-FRI-5`: Rick and Morty | `AS-SAT-5`: South Park | `AS-SUN-5`: Rick and Morty |
| 23:00 | `AS-FRI-6`: South Park | `AS-SAT-6`: Smiling Friends | `AS-SUN-6`: South Park |
| 23:30 | `AS-FRI-7`: Smiling Friends | `AS-SAT-7`: Samurai Champloo | `AS-SUN-7`: Smiling Friends |

Each slot is its own dedicated block with a single-show collection, so the
episode order is serial per show and a show cannot repeat within a night. The
weekly order changes so the lineup is not identical every weekend.

## 4. Dedicated blocks

| Block | Show | Why |
|---|---|---|
| `TOON-SAT` | Dragon Ball Z | Toonami prime opens on the strongest serial |
| `TOON-SUN` | Naruto | Same slot, different series by request |
| `AS-FRI` | Cowboy Bebop | Friday Adult Swim opens here |
| `AS-SAT` | Trigun | Saturday opener |
| `AS-SUN` | Samurai Champloo | Sunday opener |

Dedicated blocks are watched as a serial in episode order. Everything else is a
shuffled rotation.

## 5. Rules

1. A show lives in exactly one rotation or dedicated block.
2. The deco windows are the contract: `DECO-AS` 20:00-23:59:59 every day;
   `DECO-TOONAMI` 18:00-19:59:59 on Saturday and Sunday; `DECO-CN` otherwise.
3. To change a slot, edit `TEMPLATE_GRID` (or the block builders above it) and
   re-run `ersatztv-seed-cartoons.py --phase schedule`. The seeder keeps block
   ids, so play history survives.
4. To change a show's band, edit its `role` in `catalogue.csv`; a role with no
   members makes its block fall back to `CC`, then `BOOM`.
5. Adult Swim expansion shows enter as `R-AS` with `available=N`; they join the
   rotation automatically when their pack is fetched and indexed.
