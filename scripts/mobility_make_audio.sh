#!/usr/bin/env bash
# mobility_make_audio.sh — make the mobility timer's spoken cues (macOS `say` + ffmpeg).
# Generic pose names only. Run after adding a pose to config/mobility_catalog.json, then commit the
# new clips. Existing clips are kept; pass --all to remake every one.
#   bash scripts/mobility_make_audio.sh [--all]
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=site/mobility/audio
VOICE="${MOBILITY_VOICE:-Samantha}"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
ALL="${1:-}"
mkdir -p "$OUT"
encode() { ffmpeg -nostdin -loglevel error -y "$@" -ac 1 -ar 22050 -b:a 40k -map_metadata -1; }
clip() {
  if [ -f "$OUT/$1.mp3" ] && [ "$ALL" != "--all" ]; then return; fi
  say -v "$VOICE" -o "$TMP/$1.aiff" "$2"
  encode -i "$TMP/$1.aiff" -af "loudnorm=I=-16:TP=-1.5" "$OUT/$1.mp3"
}
python3 -c "
import json
for p in json.load(open('config/mobility_catalog.json'))['poses']: print(p['id'] + '|' + p.get('spoken', p['name']))
" > "$TMP/names"
while IFS='|' read -r id name; do clip "$id" "$name"; done < "$TMP/names"
clip left "left side"; clip right "right side"; clip switch "switch"; clip done "session complete"
for n in $(seq 5 20); do clip "reps_$n" "$n reps"; done
encode -f lavfi -i "sine=f=880:d=0.12" -af "volume=3.5,afade=t=out:st=0.04:d=0.08" "$OUT/tick.mp3"
encode -f lavfi -i "sine=f=660:d=0.9" -af "volume=5,afade=t=out:st=0.1:d=0.8" "$OUT/chime.mp3"
echo "$(ls "$OUT" | wc -l | tr -d ' ') clips, $(du -sh "$OUT" | cut -f1)"
