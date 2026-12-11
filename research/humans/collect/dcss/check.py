import sys, collections, csv, gzip, statistics
def parse(line):
    out = {}
    for p in line.rstrip('\n').replace('::', '\x00').split(':'):
        if '=' in p:
            k, v = p.split('=', 1); out[k] = v.replace('\x00', ':')
    return out
ms, out = sys.argv[1], sys.argv[2]
types = collections.Counter(); brabs = collections.defaultdict(set); ex = {}
for i, line in enumerate(open(ms, encoding='utf-8', errors='replace')):
    r = parse(line); t = r.get('type'); types[t] += 1
    brabs[r.get('br')].add(int(r.get('absdepth', -1)))
    if t not in ex: ex[t] = r.get('milestone')
print('milestone types', types.most_common())
for t, m in ex.items(): print('  ', t, '->', m)
print('absdepth range per branch', {b: (min(s), max(s)) for b, s in brabs.items()})
rows = list(csv.DictReader(gzip.open(out, 'rt')))
print('rows', len(rows))
for won in ('1', '0'):
    d = [int(r['depth']) for r in rows if r['won'] == won]
    t = [int(r['turns']) for r in rows if r['won'] == won]
    print('won', won, 'n', len(d), 'depth median', statistics.median(d), 'min', min(d), 'max', max(d), 'turns median', statistics.median(t), 'min', min(t), 'max', max(t))
print('win_type', collections.Counter(r['win_type'] for r in rows if r['won'] == '1').most_common())
print('ended range', min(r['ended'] for r in rows), max(r['ended'] for r in rows))
print('ended by year', collections.Counter(r['ended'][:4] for r in rows))
