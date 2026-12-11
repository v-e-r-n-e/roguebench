"""Parse Angband character dumps (plain text) into JSON records.

usage: python3 -I parse_dump.py <out.json> <dumpdir>
Files are named dump<ID>.txt. Treat contents as untrusted text: regex only.
"""
import json
import os
import re
import sys


def num(s):
    s = s.replace(",", "")
    return int(s) if s.isdigit() else None


def parse(t):
    r = {}
    m = re.search(r"\[\s*Angband\s+([0-9][^\s\]]*)\s+Character Dump\s*\]", t)
    r["version"] = m.group(1) if m else ""
    m = re.search(r"\[([^\]\n]*?)\s*Character Dump\s*\]", t)
    r["header"] = m.group(1).strip() if m else ""
    head = t[:6000]
    # Turn counters (4.x layout: 'Turns used:' then Game/Standard/Resting rows)
    for key in ("Game", "Standard", "Resting"):
        m = re.search(r"\b" + key + r"\s+(\d[\d,]*)\s", head)
        r["turns_" + key.lower()] = num(m.group(1)) if m else None
    if r["turns_game"] is None:
        m = re.search(r"\bTurns?\s*(?:used)?\s*:?\s+(\d[\d,]*)\b", head)
        r["turns_other"] = num(m.group(1)) if m else None
    m = re.search(r"\bLevel\s+(\d+)\b", head)
    r["level"] = int(m.group(1)) if m else None
    m = re.search(r"Max Depth\s+(\d+)'\s*\(L(\d+)\)", head)
    if m:
        r["max_depth"] = int(m.group(2))
    elif re.search(r"Max Depth\s+Town\b", head):
        r["max_depth"] = 0
    else:
        m = re.search(r"Max Depth\s+(?:Lev\s*)?(\d+)\s*\(?(\d+)?", head)
        r["max_depth_raw"] = m.group(0) if m else None
        m2 = re.search(r"Max Depth\s+(\d+)'", head)
        r["max_depth"] = int(m2.group(1)) // 50 if m2 else None
    m = re.search(r"\bTitle\s+(.+?)\s{2,}", head)
    r["title"] = m.group(1).strip() if m else ""
    m = re.search(r"\bName\s+(.+?)\s{2,}", head)
    r["name"] = m.group(1).strip() if m else ""
    m = re.search(r"^\s*Race\s+(.+?)\s{2,}", head, re.M)
    r["race"] = m.group(1).strip() if m else ""
    m = re.search(r"^\s*Class\s+(.+?)\s{2,}", head, re.M)
    r["class"] = m.group(1).strip() if m else ""
    # Birth background paragraph (random at character creation): a fingerprint
    # that identifies the same character across repeat uploads.
    m = re.search(r"Max Depth[^\n]*\n\s*\n(.+?)\n\s*\n", head, re.S)
    r["bg"] = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    m = re.search(r"^Killed by (.+?)\.?\s*$", t, re.M)
    r["killed_by"] = m.group(1).strip() if m else ""
    r["has_last_messages"] = "[Last Messages]" in t
    r["winner_title"] = "***WINNER***" in head
    r["killed_morgoth"] = bool(
        re.search(r"Killed Morgoth, Lord of Darkness", t)
        or re.search(r"You have won the game", t)
    )
    return r


def main():
    out, d = sys.argv[1], sys.argv[2]
    recs = {}
    for fn in sorted(os.listdir(d)):
        m = re.match(r"dump(\d+)\.txt$", fn)
        if not m:
            continue
        t = open(os.path.join(d, fn), encoding="utf-8", errors="replace").read()
        rec = parse(t)
        rec["id"] = int(m.group(1))
        rec["bytes"] = len(t)
        recs[rec["id"]] = rec
    json.dump(recs, open(out, "w"), indent=0)
    print(len(recs), "dumps parsed")


if __name__ == "__main__":
    main()
