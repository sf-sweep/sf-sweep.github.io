# SF Street Sweep

A single-page map of San Francisco curbs with four layers, switched from the buttons on the right edge:

- **Cleaning**: time until the next street sweep (Public Works schedule).
- **Parking**: meters, time limits (1/2/3–4 hr), free curb and no-parking, colored for the time you pick.
- **Tickets**: how strictly each curb's main rule was enforced over the last 12 months (Loose / Mixed / Strict).
- **White zones**: passenger loading zones, showing when each is loading-only and when anyone may park there.

Street cleaning overrides the Parking and White zones layers: while a curb is being swept (Public Works schedule,
the same one the Cleaning layer uses) it shows as no parking, white zones and meters included. The Digital Curb's
own sweep rules are patchy (for example, Jones St west of McAllister–Golden Gate is swept daily 6–8 AM, but the
Digital Curb records only Saturday), so the page checks the sweep schedule live instead of baking sweeps into the
weekly parking timelines.

Search takes house numbers ("545 Folsom St"), streets, intersections ("mission 16th" works without the "&") and neighborhoods. It forgives spacing and apostrophes ("o farrell"), spelled-out numbers ("third st"), the wrong street type ("folsom ave"), small typos ("folsum"), and a few old names (Army St, MLK, JFK). Arrow keys move through the list, and the last five picks show when the box is empty (kept only in that browser). House numbers come from the address
ranges on each side of each block in the city's street file (`3psu-pn9h`), packed into the page by `build/assemble.py`
(`ad`); the page drops a numbered pin about where the number falls along the block and opens that curb. Taps are
matched by distance on the ground: a tap anywhere inside a block opens the nearest block face, and on the White zones
map a tap on or near a zone opens the zone. A block's panel links to any white zones on that curb.

SFMTA's holiday calendar is applied everywhere: meters and overnight sweeping are off only on New Year's Day,
Thanksgiving and Christmas; time limits, permit areas and daytime sweeping are off on every city holiday.

## Folders

| Path | What it is |
|---|---|
| `site/index.html` | **The website.** One self-contained file (about 2.6 MB). In the GitHub repo it is `index.html` at the root. |
| `build/` | Python scripts that pull the city data and rebuild the data block inside `site/index.html`. |
| `data/raw/` | The pulled source files (gzip). Re-created by `build/pull.py`. |
| `data/` | Intermediate build outputs (bundle, curb rules, ticket metrics, white zones). |
| `archive/` | `index-original.html` (the first download) and `index-v1-use-my-location.html` (before the parking layers; `build/extend.py` reads its street bundle, so the repo keeps it). |
| `.github/workflows/refresh.yml` | (repo only) The GitHub Action that refreshes the data on the 1st and 15th of each month. |

## Publish

The repo `sf-sweep/sf-sweep.github.io` holds the page (`index.html`), the build scripts and the Action. GitHub Pages
serves it over HTTPS, which "Use my location" needs.

**Automatic refresh:** the Action "Refresh city data" runs on GitHub on the 1st and 15th of each month (13:17 UTC), and
whenever a change to `build/` or the workflow is pushed. It
runs the steps below, then `build/check.py`, then commits `index.html` to `main` and asks Pages to republish. Nothing
runs on this laptop. To run it now: the repo's Actions tab, "Refresh city data", "Run workflow". A failed check stops
the run before it commits, so the site keeps the last good page; GitHub emails the repo owner about a failed run.

**The repo is the source of truth.** Each refresh changes `index.html` on GitHub, so this Desktop copy falls behind.
Start any page edit from the repo's `index.html`, and upload edited scripts to `build/` in the repo too.

## Refresh the data

Run from this folder, in order (Python 3, standard library only):

```
py -I build/pull.py        # all sources (about 15 minutes); picks the 12-month ticket window (below)
py -I build/extend.py      # adds streets with curb rules but no sweep schedule
py -I build/tickets.py     # puts each ticket on a curb side; finds days missing from the citation feed
py -I build/curbs.py       # weekly parking timeline per curb side
py -I build/danger.py      # enforcement metrics per curb side
py -I build/whites.py      # white zone timelines
py -I build/assemble.py    # writes everything into the page
py -I build/check.py       # gate: window, ticket counts and page size against the last published page
```

The ticket window rolls by itself: the 365 days ending two days before the newest full day in the city's citation
feed (the feed runs about a week behind and its newest days are still filling in). `build/window.py` picks it, `pull.py`
saves it to `data/raw/WINDOW.json`, and every later step and the page read it from there. Pass `--from` and `--to` to
`pull.py` to set a window by hand.

White zones change often (24 changed hours or place between Nov 13 and Nov 16, 2026). To refresh only them:
`py -I build/pull.py --only white`, then `py -I build/whites.py` and `py -I build/assemble.py`. The page dates the
white zones and the other curb rules separately, from `data/raw/PULLED.txt`.

`build/spotcheck.py` prints what the map says for a few well-known blocks. `build/sweepcheck.py` is a check, not a step: it reports how many street-cleaning tickets fall inside the
scheduled sweep of the curb they were matched to (93% on the Nov 2025 – Oct 2026 data).

## Sources

- Street Sweeping Schedule, DataSF `yhqp-riqs` (in the original bundle, snapshot Oct 19, 2026)
- SFMTA Digital Curb, `services.sfmta.com/arcgis/rest/services/DataSF/master/MapServer` layers 56 and 57
- Parking Meters `8vzz-qzz9`, Meter Policies `qq7v-hds4`, Parking regulations `hi6h-neyh` (DataSF)
- SFMTA Parking Citations `ab4h-6ztd` (DataSF), Streets active and retired `3psu-pn9h`, On-Street Parking Census `9ivs-nf5y`
- SFMTA holiday enforcement schedule (sfmta.com)

DataSF moved from `data.sfgov.org` to `data.sf.gov` in 2026; the scripts use the new domain.

## How ticket risk is measured

For each curb side and each rule on it:

- **Street cleaning**: every scheduled sweep in the 12 months (holidays handled as SFMTA enforces them).
- **Meters**: every metered clock hour.
- **Time limits**: every day the limit applied.

For each of those periods, the build checks whether an officer wrote that kind of ticket on the curb or within
120 m. A curb's own ticket count is shown too, but it does not set the color, because a block where everyone
obeys never generates tickets even when it is patrolled daily. Cut points are in `build/assemble.py`:
one scale for every rule. Loose (green) is under 5%, Strict (red) is 20% or more, counted per sweep, per 2-hour
unpaid meter stay, or per day over a time limit. Mixed is everything between.
A curb that would be green but where parking isn't allowed at least 90% of the week is gray instead (`n` in `dz`):
few tickets are written there because nobody parks, so a low count would read as a false green.

The true denominator, how many cars broke the rule, is not published, so these are estimates with error both ways:
a patrol that finds nobody to ticket leaves no record (the real chance is higher), and a ticket within 120 m does not
prove the officer reached this curb (the real chance is lower). The Loose / Mixed / Strict comparison between curbs
holds up better than any single percentage. Days missing from the city's citation feed (under 45% of that weekday's
median, such as Feb 2–6 and Oct 18–19, 2026) are excluded; the page says how many.
