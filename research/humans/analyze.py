"""Human baselines for RogueBench from public game records.

Reads data/<game>.csv.gz (columns: game,version,server,player,won,win_type,turns,turns_unit,
depth,xl,points,ended) and data/model_runs.json (a snapshot of RogueBench's /api/runs), and
prints, per game:
  - turns to win: median, middle half, mean, over all human wins
  - the top N humans, rated head to head (below)
  - RogueBench's 0-100 score, as roguebench/games/base.py computes it now, on human games
  - where the RogueBench model runs land on the same scale
Background, sources and caveats: wiki/human-baselines.md.

Elo: a run beats another if it won and the other didn't; otherwise if it got deeper; otherwise
if it reached a higher character level (equal = half a win). In Crawl, level comes before depth,
since being banished to the Abyss counts as depth 25. Every pair of players (and models) meets:
the share of their run pairs each side wins is their result. A Bradley-Terry fit of those
results gives the ratings, on the Elo scale (400 points = 10:1 odds), with "the field" (all
human games of that game, as one pseudo-player) at 1000. Rating players head to head means a
win counts against other strong players' runs, not only against a field of early deaths.
Games shorter than MIN_TURNS (quits and start-scumming) are left out of everything.

Usage, from the repo root: .venv/bin/python research/humans/analyze.py [N] [MIN_GAMES] [GAME ...]
"""

import bisect
import csv
import gzip
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
sys.path.insert(0, str(HERE.parents[1]))
from roguebench.games.base import MILESTONES, _curve  # noqa: E402  (the repo's current scoring)

N = int(sys.argv[1]) if len(sys.argv) > 1 else 10
MIN_GAMES = int(sys.argv[2]) if len(sys.argv) > 2 else 20
MIN_TURNS = 100
GAMES = ["nethack", "dcss", "angband", "brogue", "adom"]


def as_int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


GAME = {"name": ""}


def key(won, depth, xl):
    if GAME["name"] == "dcss":
        depth, xl = xl, depth
    return won * 1_000_000 + min(depth, 999) * 1000 + min(xl, 999)


class Dist:
    """A player's runs as a distribution over keys, for fast pairwise comparison."""

    def __init__(self, keys):
        counts = {}
        for k in keys:
            counts[k] = counts.get(k, 0) + 1
        self.keys = sorted(counts)
        self.n = len(keys)
        cum, self.below = 0, []
        for k in self.keys:
            self.below.append(cum)
            cum += counts[k]
        self.counts = [counts[k] for k in self.keys]

    def share_beaten_by(self, k):
        """Share of this distribution's runs that a run with key k beats (ties count half)."""
        i = bisect.bisect_left(self.keys, k)
        less = self.below[i] if i < len(self.keys) else self.n
        eq = self.counts[i] if i < len(self.keys) and self.keys[i] == k else 0
        return (less + 0.5 * eq) / self.n

    def beats(self, other):
        return sum(c * other.share_beaten_by(k) for k, c in zip(self.keys, self.counts)) / self.n


def bradley_terry(names, dists, field="(field)", iters=400):
    """Fractional-result Bradley-Terry over every pair, with one virtual draw against the
    field each as a weak prior. Returns Elo with the field at 1000."""
    idx = {n: i for i, n in enumerate(names)}
    m = len(names)
    P = [[0.0] * m for _ in range(m)]
    for i in range(m):
        for j in range(i + 1, m):
            P[i][j] = dists[names[i]].beats(dists[names[j]])
            P[j][i] = 1.0 - P[i][j]
    f = idx[field]
    g = [1.0] * m
    for _ in range(iters):
        new = []
        for i in range(m):
            wins = sum(P[i]) + (0.5 if i != f else 0)
            den = sum(1.0 / (g[i] + g[j]) for j in range(m) if j != i) + (1.0 / (g[i] + g[f]) if i != f else 0)
            new.append(max(1e-9, wins) / den)
        g = [x / new[f] for x in new]
    return {n: 1000 + 400 * math.log10(g[idx[n]]) for n in names}


def rb_score(depth, xl, turns, points, won):
    """RogueBench's normalized_score (roguebench/games/base.py) for a finished game: a win is
    100; otherwise depth and character-level milestones, times 0.8 for dying or leaving.
    Turns and points no longer count; they stay in the signature for the callers."""
    if won:
        return 100.0
    depth_anchors, level_anchors = MILESTONES[GAME["name"]]
    return round(0.8 * (_curve(depth, depth_anchors) + _curve(xl or 1, level_anchors)), 2)


def elo(p):
    p = min(0.999, max(0.001, p))
    return 1000 + 400 * math.log10(p / (1 - p))


def load(game):
    path = DATA / f"{game}.csv.gz"
    if not path.exists():
        return None
    rows = []
    with gzip.open(path, "rt", newline="", encoding="utf-8", errors="replace") as fp:
        for r in csv.DictReader(fp):
            # Turns or depth can be unknown (Brogue fetched turns for wins and a sample of losses;
            # ADOM's posted characters often don't say where they died)
            turns = as_int(r["turns"]) if (r.get("turns") or "").strip() else None
            if turns is not None and turns < MIN_TURNS:
                continue
            won = 1 if as_int(r.get("won")) else 0
            depth = as_int(r["depth"]) if (r.get("depth") or "").strip() else None
            rows.append(
                {
                    "player": (r.get("player") or "").strip().lower(),
                    "won": won,
                    "turns": turns,
                    "unit": r.get("turns_unit") or "",
                    "rated": won or depth is not None,
                    "depth": depth or 0,
                    "xl": as_int(r.get("xl")),
                    "points": as_int(r.get("points")),
                    "version": r.get("version") or "",
                }
            )
    return rows


def pct(sorted_keys, k):
    lo = bisect.bisect_left(sorted_keys, k)
    hi = bisect.bisect_right(sorted_keys, k)
    return (lo + 0.5 * (hi - lo)) / len(sorted_keys)


def q(vals, f):
    vals = sorted(vals)
    return vals[min(len(vals) - 1, int(f * len(vals)))]


def model_runs(game):
    try:
        d = json.loads((DATA / "model_runs.json").read_text())
    except (OSError, ValueError):
        return []
    runs = d if isinstance(d, list) else d.get("runs", [])
    return [r for r in runs if r.get("game") == game]


def report(game, rows):
    print(f"\n## {game}")
    if not rows:
        print("No usable human data.")
        return
    all_rows, rows = rows, [r for r in rows if r["rated"]]
    keys = sorted(key(r["won"], r["depth"], r["xl"]) for r in rows)
    wins = [r for r in all_rows if r["won"] and r["turns"] is not None]
    units = sorted({r["unit"] for r in rows if r["unit"]})
    versions = sorted({r["version"] for r in rows if r["version"]})
    players = defaultdict(list)
    for r in rows:
        r["p"] = pct(keys, key(r["won"], r["depth"], r["xl"]))
        players[r["player"]].append(r)
    print(
        f"{len(rows):,} rated games (of {len(all_rows):,}; {MIN_TURNS}+ turns where known) by {len(players):,} players; "
        f"{sum(r['won'] for r in rows):,} wins ({100 * sum(r['won'] for r in rows) / len(rows):.2f}%). Versions: {', '.join(versions[:8])}"
        + (" ..." if len(versions) > 8 else "")
        + f". Turns counted in: {', '.join(units) or '?'}"
    )
    if wins:
        t = [r["turns"] for r in wins]
        print(
            f"Turns to win, all {len(t):,} wins: median {statistics.median(t):,.0f}, "
            f"middle half {q(t, 0.25):,}-{q(t, 0.75):,}, mean {statistics.mean(t):,.0f}, fastest {min(t):,}"
        )
    scores = [rb_score(r["depth"], r["xl"], r["turns"], r["points"], r["won"]) for r in rows]
    nonwin = [s for s, r in zip(scores, rows) if not r["won"]]
    print(
        f"RogueBench score on human games: mean {statistics.mean(scores):.1f}; "
        f"{100 * sum(s >= 99 for s in scores) / len(scores):.0f}% at 99-100; "
        + (
            f"non-wins median {statistics.median(nonwin):.1f}, 90th percentile {q(nonwin, 0.9):.1f}, best {max(nonwin):.1f}"
            if nonwin
            else "no non-wins"
        )
    )

    min_games = MIN_GAMES
    if sum(len(rs) >= min_games for rs in players.values()) < 3 * N:
        min_games = 5  # small datasets (Angband's uploaded ladder)
    eligible = {n: rs for n, rs in players.items() if len(rs) >= min_games and n}
    # Head-to-head pool: the strongest by share of the field beaten, and the most frequent winners
    by_field = sorted(eligible, key=lambda n: -statistics.mean(r["p"] for r in eligible[n]))[:150]
    by_wins = sorted(eligible, key=lambda n: -sum(r["won"] for r in eligible[n]))[:150]
    pool = sorted(set(by_field) | set(by_wins))
    dists = {n: Dist([key(r["won"], r["depth"], r["xl"]) for r in eligible[n]]) for n in pool}
    dists["(field)"] = Dist(keys)
    mr = model_runs(game)
    models = defaultdict(list)
    for r in mr:
        models["model: " + r["model_name"]].append(key(1 if r.get("won") else 0, as_int(r.get("max_depth")), as_int(r.get("xp_level"))))
    for name, ks in models.items():
        dists[name] = Dist(ks)
    ratings = bradley_terry(pool + ["(field)"] + list(models), dists)

    table = []
    for name in pool:
        rs = eligible[name]
        w = [r for r in rs if r["won"]]
        table.append(
            (
                ratings[name],
                name,
                len(rs),
                len(w),
                statistics.median([r["turns"] for r in w if r["turns"] is not None] or [0]) if w else None,
                statistics.median(r["depth"] for r in rs),
                statistics.mean(rb_score(r["depth"], r["xl"], r["turns"], r["points"], r["won"]) for r in rs),
            )
        )
    table.sort(reverse=True)
    print(f"\nTop {N} of {len(eligible):,} players with {min_games}+ games, rated head to head (a random human game is Elo 1000):\n")
    print("| # | Player | Elo | Games | Wins | Win rate | Median turns to win | Median depth | RogueBench score |")
    print("|---|---|---|---|---|---|---|---|---|")
    for i, (e, name, n, nw, wt, md, sc) in enumerate(table[:N], 1):
        print(
            f"| {i} | {name} | {e:.0f} | {n:,} | {nw:,} | {100 * nw / n:.0f}% | "
            f"{f'{wt:,.0f}' if wt else '-'} | {md:g} | {sc:.1f} |"
        )

    if models:
        print("\nRogueBench models on the same scale: " + ", ".join(f"{n[7:]} {ratings[n]:.0f} ({len(models[n])} runs)" for n in models))
    if mr:
        print("\nEach model run against the field:\n")
        print("| Run | Model | Status | Steps | Depth | XL | Turns | Elo |")
        print("|---|---|---|---|---|---|---|---|")
        for r in mr:
            k = key(1 if r.get("won") else 0, as_int(r.get("max_depth")), as_int(r.get("xp_level")))
            print(
                f"| {r['id']} | {r['model_name']} | {r['status']} | {r['steps']} | {r.get('max_depth')} | "
                f"{r.get('xp_level')} | {r.get('game_turns')} | {elo(pct(keys, k)):.0f} |"
            )


if __name__ == "__main__":
    for g in sys.argv[3:] or GAMES:
        GAME["name"] = g
        report(g, load(g))
