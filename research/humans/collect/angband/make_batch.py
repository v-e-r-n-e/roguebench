"""List ladder IDs whose dump is needed: Angband 4.2.x entries that are dead or winners.

usage: python3 -I make_batch.py <crawl.json> <dumpdir> <out_ids.txt>
"""
import json
import os
import sys

rows = json.load(open(sys.argv[1]))
have = {f[4:-4] for f in os.listdir(sys.argv[2]) if f.startswith("dump") and f.endswith(".txt")}
need = sorted({
    x["id"] for x in rows
    if x["variant"].startswith("Angband 4.2") and x["status"] in ("dead", "winner")
    and str(x["id"]) not in have
})
open(sys.argv[3], "w").write("".join(f"{i}\n" for i in need))
print(len(need), "needed")
