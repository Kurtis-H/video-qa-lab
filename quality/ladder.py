"""Check an HLS ladder the way a player relies on it.

- each rung's peak segment bitrate fits under the BANDWIDTH its master playlist
  declares (the HLS spec defines BANDWIDTH as the peak; players pick rungs by it,
  so understating it makes them stall)
- each rung's real picture size is the RESOLUTION it declares
- every segment starts on a keyframe, so a player can switch rungs at any segment
- no segment is longer than #EXT-X-TARGETDURATION

    python -m quality.ladder media/out/hls/master.m3u8
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from quality.check import Check, _probe


def rungs(master: Path) -> list[dict]:
    lines = master.read_text().splitlines()
    found = []
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            uri = next(ln for ln in lines[i + 1 :] if ln.strip() and not ln.startswith("#"))
            bw = int(re.search(r"BANDWIDTH=(\d+)", line).group(1))
            res = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
            found.append({"uri": uri, "bandwidth": bw, "size": (int(res.group(1)), int(res.group(2))) if res else None})
    return found


def segments(playlist: Path) -> tuple[float, list[tuple[float, Path]]]:
    text = playlist.read_text()
    target = float(re.search(r"#EXT-X-TARGETDURATION:(\d+)", text).group(1))
    durations = [float(d) for d in re.findall(r"#EXTINF:([0-9.]+)", text)]
    uris = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    return target, [(d, playlist.parent / u) for d, u in zip(durations, uris, strict=True)]


def check_ladder(master: Path) -> list[Check]:
    checks = []
    for rung in rungs(master):
        playlist = master.parent / rung["uri"]
        target, segs = segments(playlist)
        name = rung["uri"].split("/")[0]
        # Peak over segments, video plus the audio rendition that plays with it.
        audio_bps = 0.0
        audio_dir = master.parent / "audio"
        if audio_dir.exists():
            _, asegs = segments(audio_dir / "index.m3u8")
            audio_bps = max(p.stat().st_size * 8 / d for d, p in asegs)
        peak = max(p.stat().st_size * 8 / d for d, p in segs) + audio_bps
        checks.append(
            Check(
                f"{name} bandwidth",
                peak <= rung["bandwidth"],
                f"peak {peak / 1000:.0f} kbps, declared {rung['bandwidth'] / 1000:.0f} kbps",
            )
        )
        stream = _probe("-select_streams", "v:0", "-show_entries", "stream=width,height", str(segs[0][1]))["streams"][0]
        actual = (stream["width"], stream["height"])
        checks.append(Check(f"{name} resolution", rung["size"] == actual, f"declared {rung['size']}, real {actual}"))
        not_key = []
        for _, seg in segs:
            # The first video packet's flags, no decoding needed (a segment that starts
            # between keyframes can't be decoded on its own at all).
            first = _probe(
                "-select_streams", "v:0", "-read_intervals", "%+#1", "-show_entries", "packet=flags", str(seg)
            )
            packets = first.get("packets", [])
            if not packets or "K" not in packets[0]["flags"]:
                not_key.append(seg.name)
        checks.append(
            Check(
                f"{name} keyframes",
                not not_key,
                f"{len(segs) - len(not_key)} of {len(segs)} segments start on a keyframe"
                + (f" (not: {', '.join(not_key[:3])})" if not_key else ""),
            )
        )
        long = [d for d, _ in segs if d > target + 0.001]
        checks.append(
            Check(f"{name} segment length", not long, f"longest {max(d for d, _ in segs):.2f} s, target {target:.0f} s")
        )
    return checks


def main(argv: list[str] | None = None) -> int:
    master = Path((argv or sys.argv[1:])[0])
    checks = check_ladder(master)
    for c in checks:
        print(f"{'ok  ' if c.passed else 'FAIL'}  {c.name}: {c.detail}")
    return 0 if all(c.passed for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
