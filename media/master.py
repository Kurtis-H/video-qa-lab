"""Finish the master playlist ffmpeg wrote.

- BANDWIDTH is measured: the HLS spec defines it as the peak segment bitrate, and
  ffmpeg's own figure was below the real peak on every rung (240p declared 436
  kbps and peaked at 644). AVERAGE-BANDWIDTH is added too.
- The captions are added as a subtitle rendition.
- The audio-only variant is dropped.

One WebVTT segment covers the whole clip. Its X-TIMESTAMP-MAP ties caption time 0
to the first video segment's real start (MPEG-TS starts at 1.4 s, not 0), read
with ffprobe, so captions line up with the picture.
"""

import json
import math
import re
import subprocess
import sys
from pathlib import Path

hls, vtt = Path(sys.argv[1]), Path(sys.argv[2])
first = sorted(hls.glob("240p/seg_*.ts"))[0]
probe = subprocess.run(
    ["ffprobe", "-v", "error", "-show_entries", "format=start_time", "-of", "json", str(first)],
    check=True,
    capture_output=True,
    text=True,
)
start = float(json.loads(probe.stdout)["format"]["start_time"])
duration = float(
    json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(hls.parent / "reference.mp4"),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )["format"]["duration"]
)

subs = hls / "subs"
subs.mkdir(exist_ok=True)
body = vtt.read_text().split("\n", 1)[1]
(subs / "captions.vtt").write_text(f"WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:{round(start * 90000)},LOCAL:00:00:00.000\n{body}")
(subs / "index.m3u8").write_text(
    "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:"
    f"{int(duration) + 1}\n#EXT-X-PLAYLIST-TYPE:VOD\n#EXT-X-MEDIA-SEQUENCE:0\n"
    f"#EXTINF:{duration:.3f},\ncaptions.vtt\n#EXT-X-ENDLIST\n"
)

master = hls / "master.m3u8"
lines = master.read_text().splitlines()


def bitrates(playlist: Path) -> list[float]:
    text = playlist.read_text()
    durations = [float(d) for d in re.findall(r"#EXTINF:([0-9.]+)", text)]
    uris = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    return [(playlist.parent / u).stat().st_size * 8 / d for d, u in zip(durations, uris, strict=True)]


AUDIO = bitrates(hls / "audio" / "index.m3u8")


def measure(playlist: Path) -> tuple[int, int]:
    """Peak and average bitrate of a rung plus the audio that plays with it, rounded up to 1 kbps."""
    video = bitrates(playlist)
    peak = max(video) + max(AUDIO)
    average = sum(video) / len(video) + sum(AUDIO) / len(AUDIO)
    return math.ceil(peak / 1000) * 1000, math.ceil(average / 1000) * 1000


out = []
skip_uri = False
pending_inf = None
for line in lines:
    if skip_uri:
        skip_uri = line.strip() == ""  # blank lines until the URI
        continue
    if line.startswith("#EXT-X-STREAM-INF"):
        if "RESOLUTION=" not in line:
            # ffmpeg also lists the audio group as a variant. A player could pick that
            # audio-only "rung" as its lowest, so it goes; audio stays as a rendition.
            skip_uri = True
            continue
        line += ',SUBTITLES="subs"'
        pending_inf = line
        continue
    if pending_inf is not None and line.strip() and not line.startswith("#"):
        peak, average = measure(hls / line.strip())
        pending_inf = re.sub(r"BANDWIDTH=\d+", f"BANDWIDTH={peak}", pending_inf, count=1)
        pending_inf = pending_inf.replace(f"BANDWIDTH={peak}", f"BANDWIDTH={peak},AVERAGE-BANDWIDTH={average}", 1)
        out.append(pending_inf)
        pending_inf = None
    out.append(line)
out.insert(
    2,
    '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",LANGUAGE="en",'
    'DEFAULT=YES,AUTOSELECT=YES,URI="subs/index.m3u8"',
)
master.write_text("\n".join(out) + "\n")
print(f"captions mapped to MPEG-TS start {start:.3f}s")
