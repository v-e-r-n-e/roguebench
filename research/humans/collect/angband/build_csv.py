"""Build angband.csv.gz from ladder index (browse JSON), dumpstore listing and parsed dumps.

usage: python3 -I build_csv.py <browse.json> <dumpstore_ids.tsv> <dumps.json> <out.csv.gz> [version_prefix]
"""
import collections
import csv
import gzip
import hashlib
import json
import re
import sys

browse_path, ids_path, dumps_path, out_path = sys.argv[1:5]
vprefix = sys.argv[5] if len(sys.argv) > 5 else "4.2"

RANK = {"alive": 0, "dead": 1, "winner": 2}
browse = {}
for x in json.load(open(browse_path)):
    # An entry can appear in several snapshots: keep the most advanced status
    # (alive < dead < winner), and the latest 'updated' date seen.
    cur = browse.get(x["id"])
    if cur is None:
        browse[x["id"]] = dict(x)
        continue
    if RANK[x["status"]] > RANK[cur["status"]]:
        cur["status"] = x["status"]
    if x["updated"] > cur["updated"]:
        for k in ("updated", "level", "exp", "turncount", "max_depth", "variant"):
            cur[k] = x[k]
    if not cur["by"] and x["by"]:
        cur["by"], cur["by_kind"] = x["by"], x["by_kind"]

mtime = {}
for line in open(ids_path):
    i, mt, sz = line.rstrip("\n").split("\t")
    mtime[int(i)] = mt

dumps = {int(k): v for k, v in json.load(open(dumps_path)).items()}

# Ladder entries whose dump file is missing from the dumpstore (HTTP 404):
# fall back to the ladder's own columns (its 'turncount' equals the dump's
# Standard turns for 4.2 dumps; checked on all fetched 4.2 dumps).
stats0 = collections.Counter()
for i, b in browse.items():
    if i in dumps or i in mtime:
        continue
    if not b["variant"].startswith("Angband " + vprefix) or b["status"] == "alive":
        continue
    dumps[i] = {
        "version": b["variant"].replace("Angband ", "", 1), "header": b["variant"],
        "turns_standard": int(b["turncount"]) if b["turncount"].isdigit() else None,
        "turns_game": None, "level": int(b["level"]) if b["level"].isdigit() else None,
        "max_depth": int(b["max_depth"]) if b["max_depth"].isdigit() else None,
        "name": b["name"], "race": b["race_class"], "class": "", "bg": "",
        "killed_by": "", "winner_title": False, "killed_morgoth": False,
    }
    stats0["ladder_only_rows"] += 1


def player_of(b):
    if not b:
        return ""
    by = b["by"].strip().strip("<>").strip()
    if b["by_kind"] == "email" or re.fullmatch(r"[^@\s]+@[^@\s]+", by):
        return "email-" + hashlib.sha1(by.lower().encode()).hexdigest()[:10]
    return by


rows = []
stats = collections.Counter(stats0)
for i, d in dumps.items():
    b = browse.get(i)
    ver = d["version"] or (b["variant"].replace("Angband ", "", 1) if b else "")
    if not d["header"].startswith("Angband ") and not (b and b["variant"].startswith("Angband ")):
        stats["not_angband"] += 1
        continue
    if not ver.startswith(vprefix):
        stats["other_version"] += 1
        continue
    won = bool(d["winner_title"] or d["killed_morgoth"] or (b and b["status"] == "winner"))
    dead = bool(d["killed_by"] or (b and b["status"] == "dead"))
    if not (won or dead):
        stats["alive_nonwinner"] += 1
        continue
    if d["turns_standard"] is not None:
        turns, unit = d["turns_standard"], "standard turns"
    elif d["turns_game"] is not None:
        turns, unit = d["turns_game"], "game turns"
    else:
        turns, unit = "", ""
    depth = d.get("max_depth")
    if depth is None and b and b["max_depth"].isdigit():
        depth = int(b["max_depth"])
    xl = d.get("level")
    if xl is None and b and b["level"].isdigit():
        xl = int(b["level"])
    mt = mtime.get(i, "")
    if mt and mt[:10] > "2023-12-20":
        ended = mt[:10]
    elif b and b["updated"]:
        ended = b["updated"]
    else:
        ended = ""
    rows.append({
        "game": "angband",
        "version": ver,
        "server": "angband.live/ladder",
        "player": player_of(b),
        "won": 1 if won else 0,
        "win_type": "morgoth" if won else "",
        "turns": turns,
        "turns_unit": unit,
        "depth": "" if depth is None else depth,
        "xl": "" if xl is None else xl,
        "points": "",
        "ended": ended,
        "_id": i,
        "_name": d["name"],
        "_rc": (d.get("race", "") + " " + d.get("class", "")).lower(),
        "_bg": d.get("bg", ""),
        "_alive_winner": won and not dead,
    })

# Drop repeat uploads of the same character (same player, name, version, outcome);
# keep the one with the most turns (the latest state of that character).
groups = collections.defaultdict(list)
for r in rows:
    # Same character = same name, race/class and birth background text.
    key = ((r["_name"].lower(), r["_rc"], r["_bg"]) if r["_bg"] else ("", r["_id"]))
    groups[key].append(r)
final = []
for key, g in groups.items():
    g.sort(key=lambda r: (r["turns"] if r["turns"] != "" else -1))
    keep = dict(g[-1])
    if any(r["won"] for r in g):
        keep["won"], keep["win_type"] = 1, "morgoth"
    final.append(keep)
    stats["dup_dropped"] += len(g) - 1
final.sort(key=lambda r: (r["ended"], r["_id"]))

cols = ["game", "version", "server", "player", "won", "win_type", "turns", "turns_unit",
        "depth", "xl", "points", "ended"]
with gzip.open(out_path, "wt", newline="") as f:
    w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in final:
        w.writerow(r)

stats["rows"] = len(final)
stats["wins"] = sum(r["won"] for r in final)
stats["alive_winners"] = sum(1 for r in final if r["_alive_winner"])
stats["no_player"] = sum(1 for r in final if not r["player"])
stats["no_turns"] = sum(1 for r in final if r["turns"] == "")
stats["game_turn_rows"] = sum(1 for r in final if r["turns_unit"] == "game turns")
dates = sorted(r["ended"] for r in final if r["ended"])
print(dict(stats))
print("date range", dates[0] if dates else None, dates[-1] if dates else None)
print("versions", collections.Counter(r["version"] for r in final).most_common())
