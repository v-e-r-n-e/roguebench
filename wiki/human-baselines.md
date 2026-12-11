# Human baselines

How long humans take to win each game, who the strongest players are, and what their games
score under RogueBench's scoring. Everything comes from public game records collected on
2026-12-11.

- The data is in [`research/humans/data/`](../research/humans/data/).
- The analysis is [`research/humans/analyze.py`](../research/humans/analyze.py).
- Its full output, with every top-10 table, is
  [`research/humans/results.md`](../research/humans/results.md).

## Summary

- **Winning takes tens of thousands of turns.** Every game except Brogue has a median win
  above 50,000 turns. RogueBench runs so far have used 250–5,000 steps, far short of a win.
- **Humans rarely win either.** NetHack, Crawl and Brogue have complete server logs, and their
  win rates are 0.6–1.1%. Even the best player in each game wins only 35–92% of their games.
- **Angband and ADOM have no unbiased data.** Players upload the characters they choose to
  share, so those datasets are mostly wins. Use them for turns to win, not for win rates or
  ratings.

## Turns to win

| Game | Version | Wins in the data | Median turns to win | Middle half | Fastest |
|---|---|---|---|---|---|
| Brogue CE | 1.10–1.16 | 628 | 17,868 | 16,186–19,423 | 4,633 (a chosen seed) |
| NetHack | 3.6.0–3.6.7 | 12,440 | 50,472 | 40,126–65,875 | 2,087 (reportedly a bot) |
| Crawl (DCSS) | 0.28 | 1,538 | 85,664 | 70,052–106,176 | 7,654 |
| Angband | 4.2.x | 835 | 115,999 | 70,022–172,008 | 28,028 |
| ADOM | 0.9.9–r61, 1998–2018 | 849 | 122,171 | 93,887–165,395 | 15,255 |

Each game counts turns its own way, so compare within a column, not across games:

| Game | What one turn is |
|---|---|
| NetHack | Game turns (`turns` in the xlogfile) |
| Crawl | Player turns (`turn`). The status line's "Time" (aut/10) is within a few percent of this for wins |
| Brogue | `playerTurnNumber`: +1 per player action of any length, +1 per level change, nothing while paralysed |
| Angband | "Standard turns": total player energy spent ÷ 100, so it counts actions, resting included |
| ADOM | The turn count in the end-of-game summary |

An agent step can be several keys, an auto-explore or a rest, so a winning run needs somewhat
fewer *steps* than turns. It is still tens of thousands of steps.

### Published figures that agree

- **NetHack**, from NetHackWiki and NAO:
  - About 40k turns is a comfortable win, and most first wins take 50k–100k
    ([Turn](https://nethackwiki.com/wiki/Turn), [Speed ascension](https://nethackwiki.com/wiki/Speed_ascension)).
  - 1% of winning accounts have a win under 10,450 turns.
  - The 2006 tournament's median win was 40.0k turns
    ([rgrn](https://groups.google.com/g/rec.games.roguelike.nethack/c/_iwuzwlHafM)).
  - In the NLD-NAO dataset, 1.46% of games are wins ([arXiv 2211.00539](https://arxiv.org/abs/2211.00539)).
- **Crawl:** in the 0.28 tournament, each winner's lowest-turn win has a median of 70,914
  ([tournament page](https://crawl.develz.org/tournament/0.28/lowest-turncount-win.html)).
- **ADOM:** the 1.1.1 speed record is 5,280 turns, and a win under 10k turns in current
  versions is called "incredible"
  ([Steam forum](https://steamcommunity.com/app/333300/discussions/0/1621724915768991895/)).
  Steam's global achievements show that 2.4% of owners have closed the Chaos Gate.
- **Brogue and Angband:** no published turn statistics found.

## The strongest players

### How players are rated

Any two games can be compared:
1. A win beats a loss.
2. Otherwise the deeper game wins.
3. Otherwise the higher character level wins.
4. Equal games are a draw.

In Crawl, level comes before depth, because being banished to the Abyss counts as depth 25.

For every pair of players, the share of their game pairs each one wins is that pair's result.
A Bradley-Terry fit of all those results gives the ratings, on the Elo scale (400 points is
10:1 odds). "The field" is every human game of that game, treated as one player, and it sits
at 1000.

Details:
- The rated pool is the 150 players who beat the field most often, plus the 150 with the most
  wins.
- Only players with 20+ games are rated, or 5+ where the data is small (Angband, ADOM).
- Each player gets one virtual draw against the field, as a weak prior.
- Games under 100 turns are dropped. These are mostly quit-and-restart rerolls, some of them
  automated.

**Why head to head.** The first version rated each player by the share of the whole field
their games beat. Wins are about 1% of games, so a player who often died deep but never won
rated about the same as one who won half their games, and players who had never won rated
near the top in NetHack and Crawl.
Rating players against each other means a win counts against other strong players' games.

### Results

| Game | # | Player | Elo | Games | Win rate | Median turns to win |
|---|---|---|---|---|---|---|
| NetHack | 1 | tariru | 1593 | 156 | 92% | 29,684 |
| | 2 | derekt75 | 1503 | 48 | 69% | 43,797 |
| | 3 | anselmus | 1461 | 38 | 63% | 17,018 |
| | 4 | claudeenthusiast | 1408 | 26 | 0% | – |
| | 5 | mobileuser | 1394 | 36 | 64% | 45,477 |
| Crawl | 1 | nebukadnezar | 1345 | 34 | 35% | 84,114 |
| | 2 | jt | 1275 | 52 | 33% | 69,940 |
| | 3 | apathanos | 1273 | 42 | 33% | 105,222 |
| | 4 | priceqq | 1270 | 25 | 28% | 67,256 |
| | 5 | ge0ff | 1259 | 39 | 46% | 79,512 |
| Brogue | 1 | prakerore | 1437 | 51 | 53% | 14,517 |
| | 2 | creepyd | 1338 | 23 | 13% | 17,762 |
| | 3 | frog | 1327 | 33 | 9% | 17,938 |
| | 4 | lordans | 1265 | 30 | 20% | 15,628 |
| | 5 | benkyo | 1263 | 29 | 31% | 17,311 |

Caveats:
- **Ratings only compare within one game.** 1500 in NetHack and 1500 in Brogue mean nothing
  relative to each other.
- **NetHack's #4 has never won.** It went deep in all 26 of its games, and its name suggests it
  may not be a human.
- **Angband and ADOM.** The top players in both won every game they recorded. Ten ADOM
  players tie at 1096, and Angband's best is only 1217, because a "random game" there is
  usually an uploaded win.
- **Player names are per server,** so one person can appear under several names.

### Model runs on the same scale

All nine runs from 2026-12-11 were DeepSeek runs on ADOM, so the only human comparison
available is the biased ADOM dataset. Every one of them ranks below every human game there:
DeepSeek-V4.1-Flash rates 176 over 8 runs. A meaningful comparison needs runs on NetHack,
Crawl or Brogue, where the human data covers every game played.

## How human games score on RogueBench

RogueBench's 0–100 score (`normalized_score` in
[`roguebench/games/base.py`](../roguebench/games/base.py)) is the thing being compared across
models. Here it is applied to human games.

**Scoring v1** (the formula live on the site on 2026-12-11) gave points for depth, level,
turns and raw score. It filled up long before the end of a game:

| Game | Mean over all human games | Non-wins, median | Top-10 players |
|---|---|---|---|
| NetHack | 48 | 48 | 80–97 |
| Crawl | 61 | 57 | 83–92 |
| Angband | 96 | 85 | ~100 |
| ADOM | 100 | 99 | ~100 |

A 30% winner and a 90% winner both landed in the 80s and 90s, so v1 couldn't tell good players
from great ones.

**Scoring v2** (protocol v2, now in the repo) uses milestone curves for depth and character
level, with 90 points available for progress. Dying or leaving keeps 80% of that, and a win
scores 100. No turn or score points. On the same games:

| Game | Mean over all human games | Non-wins, median | Non-wins, 90th percentile | Best non-win | Top-10 players' mean |
|---|---|---|---|---|---|
| NetHack | 11 | 12 | 17 | 48 | 54–94 |
| Crawl | 20 | 16 | 43 | 72 | 40–63 |
| Brogue | 16 | 12 | 32 | 72 | 33–70 |
| Angband | 85 | 42 | 67 | 72 | 95–100 |
| ADOM | 93 | 49 | 72 | 72 | 100 |

v2 spreads human games out and ranks the top players roughly in Elo order. Things to know
when calibrating it:
- **NetHack understates level.** The 3.6 xlogfile has no experience level, so these games get
  no level points.
- **Non-wins hit a ceiling.** The best non-win in Crawl, Brogue, Angband and ADOM reaches the
  72-point cap (90 × 0.8), so v2 can't separate the deepest deaths from each other.
- **Wins dominate the averages.** A win is worth 100 and the best death 72, so a top player's
  mean mostly tracks their win rate.

## Data sources

All the datasets share one set of columns:
`game, version, server, player, won, win_type, turns, turns_unit, depth, xl, points, ended`.
The collection scripts are in [`research/humans/collect/`](../research/humans/collect/). They
ran once from a scratch folder, so they expect the raw downloads beside them and are a record
of the method, not a pipeline you can rerun as is. The raw downloads (about 2 GB) are not in
the repo.

### NetHack 3.6: 4,883,478 games, 12,440 wins (complete)

| Server | Source | Games | Wins |
|---|---|---|---|
| NAO | `www.alt.org/nethack/xlogfile.nh363+`, plus `archive.alt.org/archive/altorg-xlogfile-nh36{0,1,2}-complete.xz` | 4,785,452 | 11,626 |
| hardfought (NA, EU, AU) | `{www,eu,au}.hardfought.org/xlogfiles/nethack36/xlogfile` | 61,741 | 687 |
| nethack.live | `archive.nethack.live/gamelogs/xlogfile`, `us-archive.nethack.live/gamelogs/xlogfile` | 33,781 | 105 |
| em.slashem.me | `em.slashem.me/xlogfiles/nethack` | 2,504 | 22 |

Mapping and notes:
- `won` means `death` is exactly "ascended". `depth` is `maxlvl`. The xlogfile has no
  experience level, so `xl` is empty.
- 75% of rows last 10 turns or fewer. These are rerolls, much of them automated. The analysis
  drops games under 100 turns, which leaves 1.1M.
- Left out:
  - 204,691 exact duplicate lines;
  - explore-mode and wizard-mode games;
  - NAO's development-branch logs and TNNT tournament games;
  - 3.4.3, 3.7 and 5.0 games.

### Crawl 0.28: 265,896 games, 1,538 wins (complete)

Logfiles, plus the `milestones` file at the same path, from seven servers:

| Server | Logfile | Games | Wins |
|---|---|---|---|
| CAO | http://crawl.akrasiac.org/logfile28 | 90,266 | 444 |
| CBRO | https://cbro.berotato.org/meta/0.28/logfile | 68,988 | 458 |
| CUE | https://underhound.eu/crawl/meta/0.28/logfile | 50,968 | 268 |
| CXC | https://crawl.xtahua.com/crawl/meta/0.28/logfile | 37,676 | 321 |
| CPO | https://crawl.project357.org/dcss-logfile-0.28 | 15,051 | 35 |
| LLD | http://lazy-life.ddo.jp/mirror/meta/0.28/logfile | 2,571 | 10 |
| CNC | https://archive.nemelex.cards/meta/crawl-0.28/logfile | 376 | 2 |

Mapping and notes:
- `won` means `ktyp=winning`.
- `depth` is the highest `absdepth` across the game's logfile and milestone records. The
  logfile alone gives depth 1 for every win, because that's where the game ends. Milestones
  don't fire on every level, so this is a lower bound.
- Crawl's absdepth is a difficulty scale, not a count of stairs. Zot:5 is 32, the Abyss and
  Pandemonium are about 25, and ziggurats go up to 54.
- `dcss-extra.csv.gz` has the same rows plus `aut`, real time, death place, runes, character
  and god.
- Missing servers: CDO has no 0.28 stable log, CWZ's domain is parked, CKO returned 502, and
  CDI has no 0.28 log.

### Brogue CE 1.10–1.16: 90,371 games, 630 wins

Source: the web-brogue API at `https://brogue.roguelikelike.com/api/games`, plus 18 games from
brogue.roguelikes.gg.

Mapping and notes:
- **Turns** come from each recording's 36-byte header (`/api/recordings/<id>`). Fetching was
  capped at 3,000 requests, so turns are known for:
  - 628 of the 630 wins;
  - all CE 1.16 losses;
  - a random 282 CE 1.15.1 losses.
  Every game still counts in the ratings and scores.
- **Left out:** Rapid, Bullet, Brogue+, gBrogue, 1.7.x, CE before 1.10, and 461 easy-mode
  games.
- **Seeded games:** 3,763 games where the player chose the seed are kept and marked "seeded"
  in `version`. Most of the fastest wins are seeded.
- **Privacy:** 35 players use an email address as their username; those are replaced by a
  hash.

### Angband 4.2: 1,147 games, 835 wins (uploads, biased toward wins)

Source: the ladder at `https://angband.live/ladder/` (angband.oook.cz redirects there).

How it was collected:
- The ladder's own pages and the forum returned 503 all day. The raw dump files at
  `/ladder/dumpstore/dump<ID>.txt` still worked.
- Which IDs were 4.2 games came from a Wayback Machine capture of the ladder list
  (2025-09-07), plus the dump directory's dates for later uploads.
- 1,351 dumps were fetched at 1 request a second.

Mapping and notes:
- **Turns** are "Standard" turns.
- **Bias:** players upload the characters they choose, and 73% of uploads are wins. This
  dataset is good for turns to win and nothing else.
- **Privacy:** uploaders who gave an email address are replaced by a hash.

### ADOM: 1,255 characters, 855 wins (volunteer posts, biased toward wins)

There are no public records for ADOM 3.3.3 or any recent version. Steam has no public
leaderboards, and adom.de blocks scripts.

What exists is posted characters:
- 1,199 from the community Hall of Fame at http://adom.brinkster.net/hof/ (0.9.9 Gamma 8 to
  r58);
- 48 from https://trismegist.narod.ru/adom_hof_eng.html;
- 8 victory posts on the Steam forum (r61 to 3.0.6).

Mapping and notes:
- **Depth for wins** is set to 50. Every ending passes the Chaos Gate on the Caverns of Chaos'
  level 50, so this is inferred rather than recorded.
- **Deaths:** only 132 of the 400 say where they happened. The rest are left out of ratings
  and scores.
- **Bad turn counts:** two wins have implausible values (11 turns, and one equal to its score).

## Reproducing

From the repo root:

```bash
.venv/bin/python research/humans/analyze.py              # all games, top 10, 20+ games each
.venv/bin/python research/humans/analyze.py 25 50 dcss   # top 25 Crawl players with 50+ games
```

To add model runs, save `GET /api/runs` from the site as
`research/humans/data/model_runs.json`. The script imports the repo's current scoring, so a
scoring change shows up on the next run.
