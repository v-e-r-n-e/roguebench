"""Build brogue.csv.gz from web-brogue API listings and .broguerec headers (parse only).

Usage: python3 -I build_brogue.py <raw_brogue_dir> <out_csv_gz>
"""
import csv
import gzip
import json
import os
import sys
from collections import Counter

raw = sys.argv[1]
out = sys.argv[2]

COLS = ["game", "version", "server", "player", "won", "win_type", "turns", "turns_unit",
        "depth", "xl", "points", "ended"]
VERSIONS = {"BROGUECEV160": "CE 1.16", "BROGUECEV151": "CE 1.15.1", "BROGUECEV140": "CE 1.14",
            "BROGUECEV130": "CE 1.13", "BROGUECEV120": "CE 1.12", "BROGUECEV111": "CE 1.11.1",
            "BROGUECEV110": "CE 1.10"}
RESULT = {0: (0, "quit"), 1: (0, "died"), 2: (1, "escaped"), 3: (1, "mastery")}
TURNS_UNIT = ("player turns: recording-header playerTurnNumber (+1 per player action of any tick "
              "length, +1 per level change, not counted while paralyzed)")


def read_header(path):
    """Brogue CE .broguerec header: 15-byte version string, mode byte, 8-byte seed,
    4-byte playerTurnNumber, 4-byte deepestLevel, 4-byte file length (big-endian)."""
    b = open(path, "rb").read(36)
    if len(b) < 36:
        return None
    ver = b[:15].split(b"\0")[0].decode("ascii", "replace")
    if not ver.startswith("CE "):
        return None
    return dict(version=ver, mode=b[15], seed=int.from_bytes(b[16:24], "big"),
                turns=int.from_bytes(b[24:28], "big"), deepest=int.from_bytes(b[28:32], "big"))


rows = []
stats = Counter()


def add_games(games, server, hdir):
    for g in games:
        v = g.get("variant")
        if v not in VERSIONS:
            stats["skip_variant"] += 1
            continue
        if g.get("easyMode"):
            stats["skip_easy_" + v] += 1
            continue
        res = g.get("result")
        if res not in RESULT:
            stats["skip_result_%s" % res] += 1
            continue
        won, wtype = RESULT[res]
        hdr = None
        hp = os.path.join(hdir, g["_id"] + ".bin")
        if os.path.exists(hp):
            hdr = read_header(hp)
            if hdr is None:
                stats["bad_header"] += 1
            elif g.get("seed") not in (None, "") and hdr["seed"] != int(g["seed"]):
                stats["seed_mismatch"] += 1  # header does not belong to this game record
                hdr = None
        if hdr is not None:
            stats["with_header"] += 1
            if hdr["version"][3:].split(".")[:2] != VERSIONS[v][3:].split(".")[:2]:
                stats["header_version_differs"] += 1
        depth = hdr["deepest"] if hdr else (g.get("level") or None)  # API level is 0 for escapes
        rows.append(dict(game="brogue", version=VERSIONS[v] + (" seeded" if g.get("seeded") else ""), server=server, player=g.get("username", ""),
                         won=won, win_type=wtype, turns=hdr["turns"] if hdr else "",
                         turns_unit=TURNS_UNIT if hdr else "", depth=depth if depth is not None else "",
                         xl="", points=g.get("score", ""), ended=(g.get("date") or "")[:10]))
        stats["rows_" + server] += 1


# web-brogue main server
games = {}
ldir = os.path.join(raw, "listing")
for fn in sorted(os.listdir(ldir)):
    for g in json.load(open(os.path.join(ldir, fn))).get("data", []):
        games[g["_id"]] = g
add_games(sorted(games.values(), key=lambda g: g["date"]), "brogue.roguelikelike.com", os.path.join(raw, "headers"))

# roguelikes.gg web-brogue instance
rl = json.load(open(os.path.join(raw, "rlgg", "all_p1.json")))["data"]
add_games(sorted(rl, key=lambda g: g["date"]), "brogue.roguelikes.gg", os.path.join(raw, "rlgg", "headers"))

with gzip.open(out, "wt", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=COLS)
    w.writeheader()
    for r in rows:
        w.writerow(r)

print("rows", len(rows))
for k, v in sorted(stats.items()):
    print(" ", k, v)
print("by version", sorted(Counter(r["version"] for r in rows).items()))
print("wins by version", sorted(Counter((r["version"], r["win_type"]) for r in rows if r["won"] == 1).items()))
print("win_type", Counter(r["win_type"] for r in rows))
wt = [r for r in rows if r["won"] == 1]
print("wins with turns", sum(1 for r in wt if r["turns"] != ""), "of", len(wt))
print("losses with turns", sum(1 for r in rows if r["won"] == 0 and r["turns"] != ""))
print("date range", min(r["ended"] for r in rows), max(r["ended"] for r in rows))
