#!/usr/bin/env bash
# Convert a Playwright .webm recording into a compact, high-quality GIF using
# ffmpeg's two-pass palettegen/paletteuse (same approach as the terminal demo).
#
# Usage: scripts/webm-to-gif.sh <input.webm> [output.gif] [fps] [width]
set -euo pipefail

IN="${1:?usage: webm-to-gif.sh <input.webm> [output.gif] [fps] [width]}"
OUT="${2:-${IN%.webm}.gif}"
FPS="${3:-10}"
WIDTH="${4:-900}"

PALETTE="$(mktemp -t palette).png"
trap 'rm -f "$PALETTE"' EXIT

FILTERS="fps=${FPS},scale=${WIDTH}:-1:flags=lanczos"

# Size tuning (these GIFs are committed, and GIF versions don't delta-compress):
# the UI is mostly static, so frame rate barely matters. A 128-color palette and
# a coarser ordered dither (bayer_scale=5) save ~25% with no visible change at 900px.
# Going to 800px saves ~40% but makes small table text noticeably harder to read.
MAX_COLORS=128

ffmpeg -v warning -y -i "$IN" -vf "${FILTERS},palettegen=stats_mode=diff:max_colors=${MAX_COLORS}" "$PALETTE"
ffmpeg -v warning -y -i "$IN" -i "$PALETTE" \
  -lavfi "${FILTERS} [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle" \
  "$OUT"

echo "Wrote $OUT ($(du -h "$OUT" | cut -f1))"
