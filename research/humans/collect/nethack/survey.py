"""Survey xlogfile keys and versions. Usage: python3 -I survey.py FILE [FILE...]"""
import collections
import lzma
import sys


def open_any(path):
    if path.endswith(".xz"):
        return lzma.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


for path in sys.argv[1:]:
    keys = collections.Counter()
    versions = collections.Counter()
    n = bad = 0
    with open_any(path) as f:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            n += 1
            parts = line.split("\t")
            d = {}
            for p in parts:
                k, sep, v = p.partition("=")
                if sep:
                    d[k] = v
            if "version" not in d:
                bad += 1
                continue
            keys.update(d.keys())
            versions[d["version"]] += 1
    print("==", path, "lines", n, "bad", bad)
    print("  versions", dict(versions))
    print("  keys", {k: c for k, c in keys.most_common()})
