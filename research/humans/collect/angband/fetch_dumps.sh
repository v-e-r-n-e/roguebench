#!/bin/bash
# usage: fetch_dumps.sh <idfile> <outdir>
# Download raw ladder dumps (static text files) at about 1 request/second.
# Skips files already present. Appends a line per request to <outdir>/../dumps_fetch.log
ids="$1"; out="$2"
log="$out/../dumps_fetch.log"
mkdir -p "$out"
while read -r id; do
  [ -z "$id" ] && continue
  f="$out/dump$id.txt"
  if [ -s "$f" ]; then continue; fi
  code=$(curl -sS -m 60 -A "Mozilla/5.0 (research script)" -o "$f" -w "%{http_code}" "https://angband.live/ladder/dumpstore/dump$id.txt" 2>/dev/null)
  echo "$id $code $(wc -c < "$f" 2>/dev/null)" >> "$log"
  if [ "$code" != "200" ]; then mv -f "$f" "$f.err" 2>/dev/null; fi
  sleep 1
done < "$ids"
