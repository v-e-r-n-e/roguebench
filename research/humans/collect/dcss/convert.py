"""Convert DCSS xlog logfiles (+ milestones for deepest depth) to one CSV.

Usage: python3 -I convert.py RAW_DIR OUT_CSV_GZ EXTRA_CSV_GZ
RAW_DIR holds <server>.logfile and <server>.milestones (untrusted data; only parsed).
"""
import collections
import csv
import gzip
import os
import sys

SERVER_LABEL = {
    'cao': 'CAO', 'cbr2': 'CBRO', 'cue': 'CUE', 'cxc': 'CXC',
    'lld': 'LLD', 'cpo': 'CPO', 'cnc': 'CNC',
}
COLS = ['game', 'version', 'server', 'player', 'won', 'win_type', 'turns',
        'turns_unit', 'depth', 'xl', 'points', 'ended']
EXTRA = ['server', 'player', 'version', 'start_utc', 'end_utc', 'ktyp', 'turn',
         'aut', 'time_turns', 'dur_seconds', 'end_place', 'end_absdepth',
         'milestone_max_absdepth', 'nrune', 'urune', 'char', 'god']


def parse(line):
    out = {}
    for p in line.rstrip('\n').replace('::', '\x00').split(':'):
        if '=' in p:
            k, v = p.split('=', 1)
            out[k] = v.replace('\x00', ':')
    return out


def xdate(s, with_time=False):
    # DCSS xlog dates: YYYYMMDDHHMMSS[S|D], month is 0-based.
    d = s[:14]
    y, mo, da = int(d[0:4]), int(d[4:6]) + 1, int(d[6:8])
    if not with_time:
        return '%04d-%02d-%02d' % (y, mo, da)
    return '%04d-%02d-%02dT%s:%s:%sZ' % (y, mo, da, d[8:10], d[10:12], d[12:14])


def to_int(s, default=0):
    try:
        return int(s)
    except (TypeError, ValueError):
        return default


def milestone_depths(path):
    best = {}
    types = collections.Counter()
    if not os.path.exists(path):
        return best, types
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if not line.strip():
                continue
            r = parse(line)
            name, start = r.get('name'), r.get('start')
            if not name or not start:
                continue
            types[r.get('type')] += 1
            a = to_int(r.get('absdepth'), None)
            if a is None:
                continue
            k = (name, start)
            if a > best.get(k, -1):
                best[k] = a
    return best, types


def main(raw, out_path, extra_path):
    stats = collections.OrderedDict()
    excluded = collections.Counter()
    no_ms = 0
    with gzip.open(out_path, 'wt', newline='', encoding='utf-8') as fo, \
            gzip.open(extra_path, 'wt', newline='', encoding='utf-8') as fe:
        w = csv.writer(fo)
        we = csv.writer(fe)
        w.writerow(COLS)
        we.writerow(EXTRA)
        for code in ['cao', 'cbr2', 'cue', 'cxc', 'cpo', 'lld', 'cnc']:
            lf = os.path.join(raw, code + '.logfile')
            if not os.path.exists(lf):
                continue
            ms, types = milestone_depths(os.path.join(raw, code + '.milestones'))
            label = SERVER_LABEL[code]
            st = stats.setdefault(label, collections.Counter())
            st['milestone_lines'] = sum(types.values())
            with open(lf, encoding='utf-8', errors='replace') as f:
                for line in f:
                    if not line.strip():
                        continue
                    r = parse(line)
                    v = r.get('v', '')
                    if not v.startswith('0.28'):
                        excluded['not 0.28'] += 1
                        continue
                    if r.get('wiz') or r.get('explore') or r.get('ktyp') == 'wizmode':
                        excluded['wizard/explore'] += 1
                        continue
                    if 'sprint' in r.get('lv', '') or r.get('name') is None:
                        excluded['sprint/bad'] += 1
                        continue
                    won = 1 if r.get('ktyp') == 'winning' else 0
                    urune = to_int(r.get('urune'))
                    nrune = to_int(r.get('nrune'))
                    win_type = ('orb-%drunes' % urune) if won else ''
                    end_abs = to_int(r.get('absdepth'))
                    key = (r['name'], r['start'])
                    m = ms.get(key)
                    if m is None:
                        no_ms += 1
                    depth = max(end_abs, m if m is not None else -1)
                    w.writerow(['dcss', v, label, r['name'], won, win_type,
                                r.get('turn', ''), 'player turns', depth,
                                r.get('xl', ''), r.get('sc', ''), xdate(r['end'])])
                    aut = r.get('aut', '')
                    we.writerow([label, r['name'], v, xdate(r['start'], True),
                                 xdate(r['end'], True), r.get('ktyp', ''),
                                 r.get('turn', ''), aut,
                                 ('%.1f' % (int(aut) / 10)) if aut else '',
                                 r.get('dur', ''), r.get('place', ''), end_abs,
                                 '' if m is None else m, nrune, urune,
                                 r.get('char', ''), r.get('god', '')])
                    st['games'] += 1
                    st['wins'] += won
                    st['v=' + v] += 1
                    if won and urune != nrune:
                        st['win_urune_ne_nrune'] += 1
                    if won and m is None:
                        st['win_no_milestone'] += 1
    print('excluded', dict(excluded), 'games without any milestone', no_ms)
    tg = tw = 0
    for label, st in stats.items():
        tg += st['games']
        tw += st['wins']
        print(label, dict(st))
    print('TOTAL games', tg, 'wins', tw)


if __name__ == '__main__':
    main(*sys.argv[1:4])
