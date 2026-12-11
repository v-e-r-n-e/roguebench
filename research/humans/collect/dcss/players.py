import sys, collections, statistics
def parse(line):
    out = {}
    for p in line.rstrip('\n').replace('::', '\x00').split(':'):
        if '=' in p:
            k, v = p.split('=', 1); out[k] = v.replace('\x00', ':')
    return out
games = collections.defaultdict(list)
for path in sys.argv[1:]:
    srv = path.split('/')[-1].split('.')[0]
    for line in open(path, encoding='utf-8', errors='replace'):
        if not line.strip(): continue
        r = parse(line)
        games[r['name'].lower()].append((srv, r['ktyp'], int(r.get('turn', 0)), int(r.get('dur', 0))))
rows = []
for name, gs in games.items():
    wins = sum(1 for g in gs if g[1] == 'winning')
    ratios = [g[3] / g[2] for g in gs if g[2] >= 1000]
    med = statistics.median(ratios) if ratios else None
    rows.append((len(gs), wins, med, name, collections.Counter(g[0] for g in gs).most_common(3)))
print('players', len(rows))
print('-- top by games')
for r in sorted(rows, key=lambda r: -r[0])[:25]: print(r)
print('-- fastest median sec/turn (>=20 games with >=1000 turns)')
cand = [r for r in rows if r[2] is not None and r[0] >= 20]
for r in sorted(cand, key=lambda r: r[2])[:25]: print(r)
print('-- any name containing bot/qw')
for r in rows:
    if 'bot' in r[3] or r[3].startswith('qw') or r[3].endswith('qw'): print(r)
