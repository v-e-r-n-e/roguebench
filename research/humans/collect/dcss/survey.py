import sys, collections
def parse(line):
    line = line.rstrip('\n')
    # xlog: fields separated by ':'; literal ':' escaped as '::'
    out = {}
    parts = line.replace('::', '\x00').split(':')
    for p in parts:
        if '=' not in p: continue
        k, v = p.split('=', 1)
        out[k] = v.replace('\x00', ':')
    return out
for path in sys.argv[1:]:
    keys = collections.Counter(); vers = collections.Counter(); kt = collections.Counter(); bad = 0; n = 0
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if not line.strip(): continue
            r = parse(line); n += 1
            if 'name' not in r: bad += 1; continue
            keys.update(r.keys()); vers[r.get('v')] += 1; kt[r.get('ktyp')] += 1
    print('==', path.split('/')[-1], 'records', n, 'bad', bad)
    print(' versions', vers.most_common(12))
    print(' ktyp', kt.most_common())
    print(' keys', sorted(((k, c) for k, c in keys.items() if c < n), key=lambda x: -x[1]))
