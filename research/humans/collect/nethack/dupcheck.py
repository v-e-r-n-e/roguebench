"""Inspect duplicate records in an xlogfile. Usage: python3 -I dupcheck.py FILE"""
import collections
import sys

first = {}
exact = near = 0
examples = []
by_ver = collections.Counter()
by_death = collections.Counter()
gap = collections.Counter()
with open(sys.argv[1], "rt", encoding="utf-8", errors="replace") as f:
    for i, line in enumerate(f):
        line = line.rstrip("\n")
        d = dict(p.split("=", 1) for p in line.split("\t") if "=" in p)
        key = (d.get("version"), d.get("name"), d.get("starttime"), d.get("endtime"),
               d.get("points"), d.get("turns"))
        if key in first:
            j, prev = first[key]
            if prev == line:
                exact += 1
            else:
                near += 1
                if len(examples) < 3:
                    a = dict(p.split("=", 1) for p in prev.split("\t") if "=" in p)
                    examples.append({k: (a.get(k), d.get(k)) for k in set(a) | set(d) if a.get(k) != d.get(k)})
            by_ver[d.get("version")] += 1
            by_death[d.get("death", "")[:12]] += 1
            g = i - j
            gap["1" if g == 1 else "2-10" if g <= 10 else "11-1000" if g <= 1000 else ">1000"] += 1
        else:
            first[key] = (i, line)
print("exact", exact, "near", near)
print("by_ver", dict(by_ver))
print("by_death", by_death.most_common(8))
print("line gap", dict(gap))
print("near examples", examples)
