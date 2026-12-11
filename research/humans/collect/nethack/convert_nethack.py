"""Convert NetHack 3.6.x xlogfiles to one CSV (gzip).

Usage: python3 -I convert_nethack.py RAW_DIR OUT_CSV_GZ

Input files are untrusted text; they are only parsed (TAB-separated key=value).
"""
import collections
import csv
import datetime
import gzip
import lzma
import os
import sys

RAW, OUT = sys.argv[1], sys.argv[2]

# (server label, relative path) in priority order
SOURCES = [
    ("nao", "nao-archive/altorg-xlogfile-nh360-complete.xz"),
    ("nao", "nao-archive/altorg-xlogfile-nh361-complete.xz"),
    ("nao", "nao-archive/altorg-xlogfile-nh362-complete.xz"),
    ("nao", "nao/xlogfile.nh363plus"),
    ("hardfought-na", "hdf-na/xlogfile"),
    ("hardfought-eu", "hdf-eu/xlogfile"),
    ("hardfought-au", "hdf-au/xlogfile"),
    ("nethack.live", "nhlive/xlogfile"),
    ("us.nethack.live", "nhlive-us/xlogfile"),
    ("em.slashem.me", "esm/xlogfile"),
]

COLS = ["game", "version", "server", "player", "won", "win_type", "turns",
        "turns_unit", "depth", "xl", "points", "ended"]


def open_any(path):
    if path.endswith(".xz"):
        return lzma.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def as_int(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def iso_date(d):
    et = as_int(d.get("endtime"))
    if et and et > 0:
        return datetime.datetime.fromtimestamp(et, datetime.timezone.utc).date().isoformat(), "endtime"
    dd = d.get("deathdate", "")
    if len(dd) == 8 and dd.isdigit():
        return f"{dd[:4]}-{dd[4:6]}-{dd[6:]}", "deathdate"
    return "", "none"


stats = collections.defaultdict(collections.Counter)
dates = {}
seen = set()

tmp = OUT + ".tmp"
with gzip.open(tmp, "wt", encoding="utf-8", newline="") as gz:
    w = csv.writer(gz)
    w.writerow(COLS)
    for server, rel in SOURCES:
        path = os.path.join(RAW, rel)
        st = stats[server]
        with open_any(path) as f:
            for line in f:
                line = line.rstrip("\r\n")
                if not line.strip():
                    continue
                st["lines"] += 1
                d = {}
                for part in line.split("\t"):
                    k, sep, v = part.partition("=")
                    if sep:
                        d[k] = v
                ver = d.get("version", "")
                if not ver.startswith("3.6."):
                    st["skip_not_36"] += 1
                    continue
                flags = d.get("flags", "0x0")
                try:
                    fl = int(flags, 16)
                except ValueError:
                    fl = 0
                if fl & 0x1:
                    st["skip_wizard_mode"] += 1
                    continue
                if fl & 0x2:
                    st["skip_explore_mode"] += 1
                    continue
                death = d.get("death", "")
                if death.startswith("panic") or death == "trickery":
                    st["skip_panic_trickery"] += 1
                    continue
                key = (server, ver, d.get("name"), d.get("starttime"),
                       d.get("endtime"), d.get("points"), d.get("turns"))
                if key in seen:
                    st["skip_duplicate"] += 1
                    continue
                seen.add(key)
                won = 1 if death == "ascended" else 0
                ended, src = iso_date(d)
                st["ended_from_" + src] += 1
                w.writerow([
                    "nethack", ver, server, d.get("name", ""), won,
                    "ascended" if won else "", d.get("turns", ""),
                    "game turns", d.get("maxlvl", ""), "",
                    d.get("points", ""), ended,
                ])
                st["rows"] += 1
                st["wins"] += won
                st["ver_" + ver] += 1
                if death.startswith("quit"):
                    st["end_quit"] += 1
                elif death == "escaped":
                    st["end_escaped"] += 1
                elif not won:
                    st["end_died"] += 1
                if ended:
                    lo, hi = dates.get(server, (ended, ended))
                    dates[server] = (min(lo, ended), max(hi, ended))
os.replace(tmp, OUT)

tot = collections.Counter()
for server, st in stats.items():
    print(server, dates.get(server), dict(sorted(st.items())))
    tot.update(st)
print("TOTAL", dict(sorted(tot.items())))
