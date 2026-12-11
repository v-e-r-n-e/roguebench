#!/bin/bash
# usage: fetch_list.sh <listfile: name ts url> <outdir> <prefixfilter> [maxpage]
# Fetch archived pages from the Wayback Machine politely (>=2 s apart),
# retrying with backoff when the archive refuses or errors.
list="$1"; out="$2"; filt="$3"; maxo="${4:-99999}"
mkdir -p "$out"
grep "^${filt}" "$list" | while read -r name ts url; do
  o="${name##*_o}"
  if [ "$o" -gt "$maxo" ]; then continue; fi
  f="$out/$name.html"
  if [ -s "$f" ]; then continue; fi
  for attempt in 1 2 3 4 5; do
    code=$(curl -sS --compressed -L -m 90 -A "Mozilla/5.0 (research script)" -o "$f" -w "%{http_code}" "https://web.archive.org/web/${ts}id_/${url}" 2>/dev/null)
    if [ "$code" = "200" ] && [ -s "$f" ]; then break; fi
    rm -f "$f"
    sleep $((attempt * 20))
  done
  echo "$name $code attempt=$attempt $( [ -f "$f" ] && wc -c < "$f")"
  sleep 2
done
