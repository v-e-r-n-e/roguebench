"""Crawl web-brogue (brogue.roguelikelike.com) game records and recording headers.

Throttled to ~1 request/second; hard cap on total requests.
Usage: python3 -I brogue_crawl.py <rawdir> <max_requests>
"""
import json
import os
import random
import subprocess
import sys
import time

BASE = "https://brogue.roguelikelike.com"
UA = "Mozilla/5.0 (research script)"
VARIANTS = ["BROGUECEV160", "BROGUECEV151", "BROGUECEV140", "BROGUECEV130",
            "BROGUECEV120", "BROGUECEV111", "BROGUECEV110"]

rawdir = sys.argv[1]
max_requests = int(sys.argv[2])
already_used = int(sys.argv[3]) if len(sys.argv) > 3 else 0
state = {"n": already_used, "last": 0.0}
logf = open(os.path.join(rawdir, "crawl.log"), "a")


def log(msg):
    logf.write(time.strftime("%H:%M:%S ") + msg + "\n")
    logf.flush()


def throttle():
    if state["n"] >= max_requests:
        raise SystemExit("request cap reached")
    dt = time.time() - state["last"]
    if dt < 1.05:
        time.sleep(1.05 - dt)
    state["last"] = time.time()
    state["n"] += 1


def get_json(url):
    for attempt in range(3):
        throttle()
        p = subprocess.run(["curl", "-sS", "-m", "60", "-A", UA, url],
                           capture_output=True)
        if p.returncode == 0:
            try:
                return json.loads(p.stdout)
            except ValueError:
                log("bad json %s" % url)
        else:
            log("curl err %s %s" % (url, p.stderr[:200]))
        time.sleep(5 * (attempt + 1))
    return None


def get_header(rec_id, n=64):
    for attempt in range(2):
        throttle()
        p = subprocess.Popen(["curl", "-sS", "-m", "60", "-A", UA,
                              "%s/api/recordings/%s" % (BASE, rec_id)],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        data = b""
        while len(data) < n:
            chunk = p.stdout.read(n - len(data))
            if not chunk:
                break
            data += chunk
        p.kill()
        p.wait()
        if data:
            return data
        time.sleep(3)
    return None


def crawl_listing():
    listdir = os.path.join(rawdir, "listing")
    os.makedirs(listdir, exist_ok=True)
    for v in VARIANTS:
        page = 1
        while True:
            fn = os.path.join(listdir, "%s_p%05d.json" % (v, page))
            if os.path.exists(fn):
                d = json.load(open(fn))
            else:
                url = "%s/api/games?variant=%s&limit=50&page=%d&sort=date&order=asc" % (BASE, v, page)
                d = get_json(url)
                if d is None:
                    log("FAILED page %s %d" % (v, page))
                    page += 1
                    continue
                json.dump(d, open(fn, "w"))
            pc = d.get("pageCount", 0)
            if page % 50 == 0:
                log("%s page %d/%d (requests %d)" % (v, page, pc, state["n"]))
            if page >= pc or not d.get("data"):
                break
            page += 1


def load_games():
    games = {}
    listdir = os.path.join(rawdir, "listing")
    for fn in sorted(os.listdir(listdir)):
        d = json.load(open(os.path.join(listdir, fn)))
        for g in d.get("data", []):
            games[g["_id"]] = g
    return games


def crawl_headers(games):
    hdir = os.path.join(rawdir, "headers")
    os.makedirs(hdir, exist_ok=True)
    elig = [g for g in games.values() if not g.get("easyMode") and g.get("download")]
    wins = [g for g in elig if g["result"] in (2, 3)]
    loss160 = [g for g in elig if g["result"] not in (2, 3) and g["variant"] == "BROGUECEV160"]
    loss151 = [g for g in elig if g["result"] not in (2, 3) and g["variant"] == "BROGUECEV151"]
    rng = random.Random(20261211)
    rng.shuffle(loss151)
    order = sorted(wins, key=lambda g: g["date"]) + sorted(loss160, key=lambda g: g["date"]) + loss151
    log("header queue: wins %d, loss160 %d, loss151 %d" % (len(wins), len(loss160), len(loss151)))
    sampled = []
    for g in order:
        fn = os.path.join(hdir, g["_id"] + ".bin")
        if os.path.exists(fn):
            sampled.append(g["_id"])
            continue
        try:
            data = get_header(g["_id"])
        except SystemExit:
            break
        if data is None:
            log("no header %s" % g["_id"])
            open(fn + ".missing", "w").close()
            continue
        open(fn, "wb").write(data)
        sampled.append(g["_id"])
        if len(sampled) % 100 == 0:
            log("headers %d (requests %d)" % (len(sampled), state["n"]))
    json.dump(sampled, open(os.path.join(rawdir, "header_ids.json"), "w"))


if __name__ == "__main__":
    log("start, cap %d, used %d" % (max_requests, state["n"]))
    crawl_listing()
    games = load_games()
    log("listing done: %d games, requests %d" % (len(games), state["n"]))
    crawl_headers(games)
    log("done, requests %d" % state["n"])
