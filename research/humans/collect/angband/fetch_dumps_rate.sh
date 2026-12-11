#!/bin/bash
# usage: fetch_dumps_rate.sh <idfile> <outdir>
# One curl process, reused connection, at most 1 request per second.
# Skips IDs already downloaded. Logs to <outdir>/../dumps_fetch.log
ids="$1"; out="$2"
log="$out/../dumps_fetch.log"
mkdir -p "$out"
cfg="$(mktemp "${TMPDIR:-/tmp}/curlcfg.XXXXXX")"
printf 'write-out = "%%{url} %%{http_code} %%{size_download}\\n"\n' > "$cfg"
n=0
while read -r id; do
  [ -z "$id" ] && continue
  [ -s "$out/dump$id.txt" ] && continue
  printf 'url = "https://angband.live/ladder/dumpstore/dump%s.txt"\noutput = "%s/dump%s.txt"\n' "$id" "$out" "$id" >> "$cfg"
  n=$((n+1))
done < "$ids"
echo "fetching $n dumps"
[ "$n" -eq 0 ] && exit 0
curl -sS -m 60 --rate 1/s -A "Mozilla/5.0 (research script)" -K "$cfg" >> "$log" 2>&1
rm -f "$cfg"
# set aside error bodies so they are not parsed as dumps
for f in "$out"/dump*.txt; do
  head -c 400 "$f" | grep -q -i "<html" && mv -f "$f" "$f.err"
done
exit 0
