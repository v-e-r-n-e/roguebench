"""Build adom.csv.gz from downloaded ADOM records (parse only; never executes downloaded content).

Usage: python3 -I build_adom.py <raw_adom_dir> <out_csv_gz>
"""
import csv
import gzip
import html
import os
import re
import sys
from collections import Counter

raw = sys.argv[1]
out = sys.argv[2]

COLS = ["game", "version", "server", "player", "won", "win_type", "turns", "turns_unit",
        "depth", "xl", "points", "ended"]
TURNS_UNIT = "ADOM game turns (turn count printed in the game's end-of-game summary)"

VERSION_NAMES = {}
for line in open(os.path.join(raw, "brinkster_hof_new.html"), encoding="latin-1"):
    for m in re.finditer(r'<option value="display.asp\?version=([^"]*)">([^<&]*)', line):
        VERSION_NAMES[m.group(1)] = m.group(2).strip()


def clean(s):
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def parse_date(s):
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b", s)
    if not m:
        return ""
    a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 1900 if y >= 90 else 2000
    if a > 12 and b <= 12:
        d, mo = a, b
    else:
        mo, d = a, b  # site convention is month/day/year
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return ""
    return "%04d-%02d-%02d" % (y, mo, d)


def classify(section, ending):
    """Return (won, win_type) from HoF section and the ending sentence."""
    e = ending.lower()
    if "snuffed out" in e or "ultimate sacrifice" in e:
        return 1, "chaos_knight_sacrifice"
    if "after winning" in e or "after saving" in e:
        return 0, "died_after_winning"
    if re.search(r"become the ultimate chaos god", e):
        return 1, "ultra_chaotic"
    if re.search(r"into an avatar of order", e):
        return 1, "ultra_lawful"
    if re.search(r"into an avatar of balance", e):
        return 1, "ultra_neutral"
    if re.search(r"become a chaos god", e):
        return 1, "chaos_god"
    if "saved the world" in e or "saved his world" in e:
        return 1, "closed_gate"
    if "left the drakalor chain" in e:
        return 0, "left_game"
    if section in ("winner",):
        return 1, "closed_gate"
    return 0, "died"


def depth_from(ending, won):
    if won:
        return "50"  # every winning ending passes the Chaos Gate on D:50 of the Caverns of Chaos
    m = re.search(r"level (\d+) of the (?:caverns?|cavernes) of (?:chaos|caos)", ending, flags=re.I)
    if m:
        return m.group(1)
    if re.search(r"on level \d+ of CoC", ending):
        return re.search(r"on level (\d+) of CoC", ending).group(1)
    return ""


END_RE = re.compile(r"\b(?:Won|Ascended|Died|Left)\b\s*(?:on)?\s*(\[unknown\]|\d{1,2}/\d{1,2}/(?:\d{4}|\d{2})\b)?\.?",
                    flags=re.I)


def parse_entry(details):
    """details: cleaned text 'Name. L50 race class (M). N xps. T turns. Won on D. ending'"""
    me = END_RE.search(details)
    if not me:  # e.g. date given without a verb
        me = re.search(r"(\d{1,2}/\d{1,2}/\d{4})\.?", details)
    head = details[:me.start()] if me else details
    ending = details[me.end():].strip(" .") if me else details
    date = parse_date(me.group(0)) if me else ""
    mx = re.search(r"\bL(?:vl)?\s*\.?\s*(\d{1,2})\b", head)
    xl = mx.group(1) if mx else ""
    mt = re.search(r"([\d']+)\s*turns?\b", head)
    if not mt:  # turn count written without the word "turns", just before "Won/Ascended/Died"
        mt = re.search(r"xps[.,]?\s*([\d']{4,})\s*$", head)
    turns = mt.group(1).replace("'", "") if mt else ""
    return xl, turns, date, ending


rows = []
stats = Counter()

# --- A. ADOM Hall of Fame (adom.brinkster.net/hof), one listing page per version
vdir = os.path.join(raw, "hof", "versions")
seen = set()
for fn in sorted(os.listdir(vdir)):
    t = open(os.path.join(vdir, fn), encoding="latin-1").read()
    vkey = fn[:-5]
    vname = None
    for k, v in VERSION_NAMES.items():
        if k.replace(" ", "_").replace("(", "_").replace(")", "_") == vkey:
            vname = v
    vname = vname or vkey
    secs = [(m.start(), m.group(1)) for m in re.finditer(r'<A NAME="([a-z_]+)"></A><FONT SIZE="\+2">', t)]
    for i, (pos, sec) in enumerate(secs):
        end = secs[i + 1][0] if i + 1 < len(secs) else len(t)
        for tr in re.findall(r'<TR><TD BGCOLOR="#312213"><CENTER>(.*?)</TR>', t[pos:end], flags=re.S):
            tds = re.findall(r"<TD[^>]*>(.*?)</TD>", tr, flags=re.S)
            if len(tds) < 3:
                continue
            score = re.sub(r"\D", "", clean(tds[0]))
            details = clean(tds[1])
            player = clean(tds[2])
            xl, turns, date, ending = parse_entry(details)
            won, wtype = classify(sec, ending)
            name = details.split(".")[0].strip().lower()
            seen.add((name, turns))
            stats["hof_" + sec] += 1
            rows.append(dict(game="adom", version=vname, server="adom.brinkster.net/hof (ADOM Hall of Fame)",
                             player=player, won=won, win_type=wtype, turns=turns,
                             turns_unit=TURNS_UNIT if turns else "", depth=depth_from(ending, won), xl=xl,
                             points=score, ended=date))

# --- B. Russian ADOM Hall of Fame (trismegist.narod.ru), same text format
rdir = os.path.join(raw, "ruhof")
for p, sec in [("adom_hof_ruler_eng", "winner"), ("adom_hof_avatar_eng", "avatar"),
               ("adom_hof_chaosgod_eng", "ultimate_chaos"), ("adom_hof_corpse_eng", "death")]:
    t = open(os.path.join(rdir, p + ".html"), encoding="utf-8", errors="replace").read()
    t = re.sub(r"<script.*?</script>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<!--.*?-->", " ", t, flags=re.S)  # skip commented-out entries
    txt = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    txt = re.sub(r"</t[dr]>", "\n", txt, flags=re.I)
    txt = html.unescape(re.sub(r"<[^>]+>", " ", txt))
    # entries: "<score>\n <details> Author: <player> ."
    for m in re.finditer(r"\n\s*([\d']{5,})\s*\n(.*?)Author:\s*(.*?)\s*\.\s*Log-file", txt, flags=re.S):
        score = m.group(1).replace("'", "")
        details = re.sub(r"\s+", " ", m.group(2)).strip()
        player = re.sub(r"\s+", " ", m.group(3)).strip()
        xl, turns, date, ending = parse_entry(details)
        won, wtype = classify(sec, ending)
        name = details.split(".")[0].strip().lower()
        if (name, turns) in seen:
            stats["ruhof_duplicate_skipped"] += 1
            continue
        seen.add((name, turns))
        stats["ruhof_" + sec] += 1
        rows.append(dict(game="adom", version="unknown (pre-2008; likely 1.0.0-1.1.1)",
                         server="trismegist.narod.ru (Russian ADOM Hall of Fame)", player=player, won=won,
                         win_type=wtype, turns=turns, turns_unit=TURNS_UNIT if turns else "",
                         depth=depth_from(ending, won), xl=xl, points=score, ended=date))

# --- C. Victory posts on the Steam ADOM forum (ADOM Deluxe / 3.x era); values copied from the
# pasted end-of-game summaries in each thread's first post.
steam = [
    # thread, player, version, win_type, turns, xl, points, date, depth
    ("1/492378265885729448", "Epic Fail Guy", "r61-r63 (Steam)", "closed_gate", 115887, 42, 20337968, "2015-11-21", 50),
    ("1/492378265891702403", "Anxarcule", "Steam, version not stated", "ultra_chaotic", 133848, 50, 132536935, "2015-11-23", 50),
    ("1/492379439670915123", "Anxarcule", "Steam, version not stated", "ultra_neutral", 140002, 50, 26439248, "2015-12-03", 50),
    ("0/154642901281224817", "BluePsion", "Steam, version not stated", "closed_gate", 110553, 36, 7128804, "2016-12-05", 50),
    ("1/1520386297687589516", "Wrathfool", "Steam, version not stated", "ultra_neutral", 210941, 50, 22854088, "2017-09-29", 50),
    ("1/1621726179565917803", "VoidEngineer", "3.0.6 (Steam)", "closed_gate", 157983, 43, 10118252, "2018-01-04", 50),
    ("1/1693795812307422519", "darkshadow64540", "Steam, version not stated", "chaos_knight_sacrifice", 70280, 37, 2980298, "2018-05-21", 50),
    ("1/1733213724905779796", "QCPolmer", "Steam, version not stated", "chaos_knight_sacrifice", 17032, 21, 6412672, "2018-09-23", 50),
]
for thread, player, ver, wtype, turns, xl, pts, date, depth in steam:
    stats["steam_" + wtype] += 1
    rows.append(dict(game="adom", version=ver,
                     server="steamcommunity.com/app/333300/discussions/%s (victory post)" % thread,
                     player=player, won=1, win_type=wtype, turns=turns, turns_unit=TURNS_UNIT, depth=depth,
                     xl=xl, points=pts, ended=date))

with gzip.open(out, "wt", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=COLS)
    w.writeheader()
    for r in rows:
        w.writerow(r)

print("rows", len(rows))
print(stats)
print("won", Counter(r["won"] for r in rows))
print("win_type", Counter(r["win_type"] for r in rows))
print("missing turns", sum(1 for r in rows if not r["turns"]), "missing date", sum(1 for r in rows if not r["ended"]),
      "missing xl", sum(1 for r in rows if not r["xl"]), "missing points", sum(1 for r in rows if not r["points"]))
wins = sorted(int(r["turns"]) for r in rows if r["won"] == 1 and r["turns"])
print("win turns n", len(wins), "min", wins[:8], "max", wins[-5:])
dates = sorted(r["ended"] for r in rows if r["ended"])
print("dates", dates[0], dates[-1])
print("versions", Counter(r["version"] for r in rows).most_common())
