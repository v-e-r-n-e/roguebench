"""Parse Angband ladder browse pages (ladder-browse.php) into a JSON list.

usage: python3 -I parse_browse.py <out.json> <page.html> [<page.html> ...]
Each row: id, name, race_class, level, exp, turncount, max_depth, variant,
updated (ISO date), updated_flag, by (raw uploader string), status.
"""
import html
import json
import re
import sys

STATUS = {
    "rgb(61,91,61)": "winner",
    "rgb(120,60,41)": "dead",
}

ROW_RE = re.compile(r"<tr([^>]*)>(.*?)</tr>", re.S)
TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S)


def text(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def parse(path):
    t = open(path, encoding="utf-8", errors="replace").read()
    j = t.find("Found ")
    if j < 0:
        return []
    k = t.find("</table>", j)
    out = []
    for attrs, body in ROW_RE.findall(t[j:k]):
        m = re.search(r"ladder-show\.php\?id=(\d+)", body)
        if not m:
            continue
        tds = TD_RE.findall(body)
        if len(tds) < 12:
            continue
        status = "alive"
        for key, val in STATUS.items():
            if key in attrs.replace(" ", ""):
                status = val
        upd = text(tds[10])
        dm = re.match(r"(\d+)\.(\d+)\.(\d{4})\s+(\d+):(\d+)", upd)
        iso = ""
        if dm:
            d, mo, y, hh, mi = dm.groups()
            iso = f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
        by_html = tds[11]
        bm = re.search(r'href="mailto:([^"]+)"', by_html)
        fm = re.search(r"member\.php\?u=(\d+)", by_html)
        out.append({
            "id": int(m.group(1)),
            "name": text(tds[2]),
            "race_class": text(tds[3]),
            "level": text(tds[4]),
            "exp": text(tds[5]).replace(",", ""),
            "turncount": text(tds[6]).replace(",", ""),
            "max_depth": text(tds[7]),
            "variant": text(tds[8]),
            "updated": iso,
            "updated_flag": "updated" in upd,
            "by": text(by_html),
            "by_kind": "email" if bm else ("forum" if fm else "text"),
            "status": status,
            "src": path.rsplit("/", 1)[-1],
        })
    return out


def main():
    rows = []
    for p in sys.argv[2:]:
        rows.extend(parse(p))
    json.dump(rows, open(sys.argv[1], "w"), indent=0)
    print(len(rows), "rows from", len(sys.argv) - 2, "pages")


if __name__ == "__main__":
    main()
