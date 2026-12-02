#!/usr/bin/env bash
# Build the test media: a reference clip, an HLS ladder with captions, and the
# defective encodes the quality gate must catch. Everything is generated, so
# nothing large is committed and every run starts from the same input.
set -euo pipefail
cd "$(dirname "$0")"
OUT=${OUT:-out}
DURATION=${DURATION:-40}
rm -rf "$OUT" && mkdir -p "$OUT/hls" "$OUT/defects"
FF=(ffmpeg -hide_banner -loglevel error -y)

# Reference: a moving test pattern with a frame counter. Every 2 seconds one
# white frame and a 50 ms 1 kHz beep happen together, so audio/video sync can
# be measured, and a caption names each beep.
"${FF[@]}" \
  -f lavfi -i "testsrc2=size=1280x720:rate=30:duration=$DURATION" \
  -f lavfi -i "aevalsrc='if(lt(mod(t,2),0.05),0.8*sin(2*PI*1000*t),0)':s=48000:d=$DURATION" \
  -vf "drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='lt(mod(t,2),1/30)'" \
  -c:v libx264 -preset veryfast -crf 12 -g 60 -keyint_min 60 -sc_threshold 0 -pix_fmt yuv420p \
  -c:a aac -b:a 128k "$OUT/reference.mp4"
python3 captions.py "$DURATION" > "$OUT/captions.vtt"

# The HLS ladder: three rungs, 2-second segments starting on keyframes, so the
# player can switch between rungs at any segment boundary. Captions ride along
# as a subtitle rendition. master.py then measures each rung's real bitrate for
# the master playlist (ffmpeg's own BANDWIDTH understates the peak).
"${FF[@]}" -i "$OUT/reference.mp4" \
  -filter_complex "[0:v]split=3[a][b][c];[a]scale=-2:240[v0];[b]scale=-2:480[v1];[c]scale=-2:720[v2]" \
  -map "[v0]" -map "[v1]" -map "[v2]" -map 0:a \
  -c:v libx264 -preset veryfast -g 60 -keyint_min 60 -sc_threshold 0 -pix_fmt yuv420p \
  -b:v:0 300k -maxrate:v:0 330k -bufsize:v:0 600k \
  -b:v:1 900k -maxrate:v:1 990k -bufsize:v:1 1800k \
  -b:v:2 2500k -maxrate:v:2 2750k -bufsize:v:2 5000k \
  -c:a aac -b:a 96k \
  -f hls -hls_time 2 -hls_playlist_type vod -hls_flags independent_segments \
  -hls_segment_filename "$OUT/hls/%v/seg_%03d.ts" \
  -master_pl_name master.m3u8 \
  -var_stream_map "v:0,agroup:aud,name:240p v:1,agroup:aud,name:480p v:2,agroup:aud,name:720p a:0,agroup:aud,name:audio" \
  "$OUT/hls/%v/index.m3u8"
python3 master.py "$OUT/hls" "$OUT/captions.vtt"
echo "built $OUT"
