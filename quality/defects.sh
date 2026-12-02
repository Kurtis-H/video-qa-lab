#!/usr/bin/env bash
# Make one clean encode and one encode per defect, all from the reference clip.
# Each defect is a real way an encode goes wrong.
set -euo pipefail
REF=${1:?reference.mp4}
OUT=${2:?output dir}
mkdir -p "$OUT"
FF=(ffmpeg -hide_banner -loglevel error -y)
X264=(-c:v libx264 -preset veryfast -pix_fmt yuv420p -g 60 -keyint_min 60 -sc_threshold 0)
AAC=(-c:a aac -b:a 96k)

# Clean: what a correct 720p rung looks like.
"${FF[@]}" -i "$REF" "${X264[@]}" -b:v 2500k "${AAC[@]}" "$OUT/clean.mp4"
# Starved bitrate: blocky picture.
"${FF[@]}" -i "$REF" "${X264[@]}" -b:v 120k "${AAC[@]}" "$OUT/blocky.mp4"
# A second and a half of black, as when a source drops out.
"${FF[@]}" -i "$REF" -vf "drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='between(t,10.2,11.7)'" \
  "${X264[@]}" -b:v 2500k "${AAC[@]}" "$OUT/black.mp4"
# Two seconds of a frozen picture, as when an encoder repeats frames.
"${FF[@]}" -i "$REF" -filter_complex "[0:v]split[a][b];[a][b]freezeframes=first=391:last=450:replace=390[v]" \
  -map "[v]" -map 0:a "${X264[@]}" -b:v 2500k "${AAC[@]}" "$OUT/frozen.mp4"
# Audio 200 ms late, as when one stream's delay isn't compensated.
"${FF[@]}" -i "$REF" -itsoffset 0.2 -i "$REF" -map 0:v -map 1:a \
  "${X264[@]}" -b:v 2500k "${AAC[@]}" "$OUT/av-offset.mp4"
# Keyframes every 5 s, so 2 s segments can't each start on one.
"${FF[@]}" -i "$REF" -c:v libx264 -preset veryfast -pix_fmt yuv420p -g 150 -keyint_min 150 -sc_threshold 0 \
  -b:v 2500k "${AAC[@]}" "$OUT/bad-keyframes.mp4"
echo "encodes in $OUT"
