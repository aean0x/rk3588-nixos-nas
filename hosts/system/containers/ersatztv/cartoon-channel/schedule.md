# Cartoon channel schedule

Weekly grid for channel 2 (`Cartoon Network Classic`). Every slot is 30 minutes. Bands bound the
`dopamine` value a show may have in that slot. The seeder
(`scripts/oneshot/ersatztv-seed-cartoons.py`) reads this grid as block templates and deco templates.

## 1. Engagement ranking

Highest first:

1. Saturday hotspot, 19:00-20:00
2. Friday hotspot, 19:00-20:00
3. Sunday morning favourites, 08:30-11:30
4. All other slots
5. Early mornings, old shows only

## 2. On-air hours

Server local time. The channel runs around the clock; the bands keep the night
calm and the school day quiet without ever leaving dead air.

| Band | Hours | Content |
|---|---|---|
| Night | 00:00-07:00 | DAWN-ACTION / DAWN-COMEDY alternating, SHORTS at 06:00 and 06:30 |
| Morning | 07:00-11:30 | as the weekly grid below |
| Midday | 11:30-16:30 | 90S-FILLER / 90S-ACTION alternating |
| Afternoon and hotspots | 16:30-19:30 (20:30 Fri/Sat) | as the weekly grid below |
| Late | 19:30-00:00 (20:30-00:00 Fri/Sat) | Y2K-FILLER / Y2K-ACTION alternating |

## 3. Weekly grid

Columns: Time, Block, Band (allowed dopamine range for any show placed there), Role.
Every template fills all 48 half-hour slots. Three strips are shared by all
days and are listed once:

**Night strip, 00:00-07:00 (every day)**: 00:00-05:30 DAWN-ACTION and
DAWN-COMEDY alternating, 06:00 and 06:30 SHORTS.

**Midday strip, 11:30-16:30 (every day)**: 90S-FILLER and 90S-ACTION
alternating every half hour, starting with 90S-FILLER at 11:30.

**Late strip, 19:30-00:00 (Mon-Thu, Sun), 20:30-00:00 (Fri, Sat)**:
Y2K-FILLER and Y2K-ACTION alternating every half hour, starting with
Y2K-FILLER.


**T-WEEKDAY (Mon-Thu)**

| Time | Block | Band | Role |
|---|---|---|---|
| 07:00 | DAWN-ACTION | 1 | early morning, intentionally boring |
| 07:30 | DAWN-ACTION | 1 | early morning |
| 08:00 | SHORTS | 1 | early morning |
| 08:30 | DAWN-COMEDY | 1 | early morning |
| 09:00 | 90S-FILLER | 2 | ramp |
| 09:30 | 90S-FILLER | 2 | ramp |
| 10:00 | Y2K-FILLER | 2-3 | ramp |
| 10:30 | HOT-FILLER | 4 | morning hotspot filler |
| 11:00 | HOT-FILLER | 4 | morning hotspot filler |
| 16:30 | 90S-ACTION | 2 | afternoon |
| 17:00 | Y2K-FILLER | 2-3 | afternoon |
| 17:30 | Y2K-ACTION | 3 | pre-hotspot |
| 18:00 | WK-SERIAL | 4 | weekday hotspot (casual serial strip) |
| 18:30 | HOT-FILLER | 4 | weekday hotspot filler |
| 19:00 | SHORTS | 1 | cool-down |

**T-FRIDAY**: morning and midday strips identical to T-WEEKDAY, then:

| Time | Block | Band | Role |
|---|---|---|---|
| 16:30 | 90S-ACTION | 2 | afternoon |
| 17:00 | Y2K-FILLER | 2-3 | afternoon |
| 17:30 | Y2K-ACTION | 3 | afternoon |
| 18:00 | WK-SERIAL | 4 | casual serial strip |
| 18:30 | HOT-FILLER | 4 | hotspot filler |
| 19:00 | FRI-SERIAL | 4-5 | Friday hotspot (secondary serial) |
| 19:30 | FRI-SERIAL | 4-5 | Friday hotspot, 2nd episode |
| 20:00 | DAWN-COMEDY | 1 | cool-down |

**T-SATURDAY**

| Time | Block | Band | Role |
|---|---|---|---|
| 07:00 | DAWN-ACTION | 1 | early morning |
| 07:30 | DAWN-COMEDY | 1 | early morning |
| 08:00 | 90S-ACTION | 2 | Saturday morning ramp |
| 08:30 | SAT-AM-1 | 3 | Saturday morning (Kids' WB style) |
| 09:00 | SAT-AM-2 | 3-4 | Saturday morning (Fox Box style) |
| 09:30 | SATAM | 3-4 | Saturday morning action |
| 10:00 | SATAM | 3-4 | Saturday morning action |
| 10:30 | HOT-FILLER | 4 | morning hotspot filler |
| 11:00 | HOT-FILLER | 4 | morning hotspot filler |
| 11:30 | SHORTS | 1 | cool-down |
| 16:30 | TOON-1 | 4 | Toonami |
| 17:00 | TOON-2 | 4 | Toonami |
| 17:30 | TOON-3 | 4 | Toonami |
| 18:00 | TOON-4 | 4 | Toonami |
| 18:30 | TOON-5 | 4 | Toonami |
| 19:00 | SAT-FAV | exempt | Saturday hotspot: favourite serial |
| 19:30 | SAT-FAV | exempt | Saturday hotspot, 2nd episode |
| 20:00 | FAMILY-NIGHT | exempt | family-night anime, parent present |

**T-SUNDAY**

| Time | Block | Band | Role |
|---|---|---|---|
| 07:00 | SHORTS | 1 | early morning |
| 07:30 | DAWN-ACTION | 1 | early morning |
| 08:00 | 90S-FILLER | 2 | ramp |
| 08:30 | SUN-1 | exempt | Sunday favourites |
| 09:00 | SUN-2 | exempt | Sunday favourites |
| 09:30 | SUN-FAVS | exempt | Sunday favourites |
| 10:00 | SUN-3 | exempt | Sunday favourites |
| 10:30 | SUN-3 | exempt | Sunday favourites hotspot, 2nd episode |
| 11:00 | SUN-FAVS | exempt | Sunday favourites |
| 16:30-19:00 | same six rows as T-WEEKDAY 16:30-19:00 | | |

## 4. Breaks

Gaps between episodes are break reels, never a stack of bumpers. A reel is
`cn_breakreels.py`: one CN bumper, three music videos, one CN bumper,
rendered once at 1280x720 H.264 8-bit + AAC. The deco filler points at the
reel collection (`tag:breakreel`), so an eight-minute gap plays one reel and
a longer gap trims a second; bumper-to-bumper seams cannot happen.

## 5. Block contents at launch

| Block | Source | Launch content | Alternates (first available in band wins) |
|---|---|---|---|
| WK-SERIAL | show | Xiaolin Showdown | Code Lyoko, Rave Master, IGPX |
| FRI-SERIAL | show | Avatar: The Last Airbender | Code Lyoko, Digimon Tamers, Rave Master |
| SAT-FAV | show | Dragon Ball Z | trial queue FAV-TRIAL-2..8 |
| FAMILY-NIGHT | show | Cowboy Bebop | FAMILY-QUEUE-2..6 |
| SAT-AM-1 | show | Pokemon | Beyblade, Medabots |
| SAT-AM-2 | show | Teenage Mutant Ninja Turtles (2003) | Transformers: Armada, Monster Rancher |
| TOON-1 | show | Megas XLR | IGPX |
| TOON-2 | show | Astro Boy (2003) | Rave Master |
| TOON-3 | show | Justice League Unlimited | IGPX, Yu-Gi-Oh! |
| TOON-4 | show | Zatch Bell! | Rave Master, Yu-Gi-Oh! |
| TOON-5 | show | Bobobo-bo Bo-bobo | IGPX |
| SUN-1 | show | Ed, Edd n Eddy | none (Sunday favourite) |
| SUN-2 | show | The Adventures of Jimmy Neutron: Boy Genius | none |
| SUN-3 | show | Teen Titans | none |
| Rotations (`R-*`) | manual collection, shuffle | members = catalogue rows with that role | - |

A show that is in a dedicated block is watched as a serial, in episode order. A rotation is
shuffled, so any member can follow any other. One show never lives in two places.

## 6. Rules

1. A show lives in exactly one block or rotation. Sunday-favourite shows (roles SUN-1, SUN-2, SUN-3,
   R-SUN-FAVS) never appear anywhere else; that is what makes Sunday special.
2. Swapping a show into a banded slot: its `dopamine` must be inside the band. Exempt slots take
   anything; FAMILY-NIGHT takes only `FamilyNight`/`PG-parent` shows with a parent present.
3. **Saturday favourite trial**: each candidate holds SAT-FAV for 4 consecutive Saturdays (8
   episodes), in FAV-TRIAL order. Signals to note per week: asks about it during the week, is
   waiting at 19:00, watches both episodes without drifting. Keep the strongest; the others return
   to BENCH. Switching back to a previous candidate resumes where it stopped (ErsatzTV keeps
   history per block + collection).
4. **Family night queue**: when FAMILY-NIGHT reaches the last episode of the current show, the next
   FAMILY-QUEUE show takes the block the following week.
5. **Strip exhaustion**: WK-SERIAL airs 6 episodes per week (Mon-Fri + Sun); when its show
   completes, move to the first alternate.
6. **How to swap**: in `catalogue.csv`, give the new show the block's role and move the old show to
   `BENCH` (or its `FAV-TRIAL-n` / `FAMILY-QUEUE-n` role); commit, copy the CSV to the NAS, re-run
   `ersatztv-seed-cartoons.py --phase schedule`. The seeder keeps block ids, so episode progress
   survives. Never create a second block for a show.
