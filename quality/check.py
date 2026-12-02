"""Video quality gate: checks an encode the way a streaming team would before it ships.

Each check is plain ffmpeg/ffprobe, so it runs anywhere ffmpeg does:

- fidelity: SSIM and PSNR against the reference (VMAF too when ffmpeg has libvmaf)
- black: no stretch of black picture longer than 0.25 s
- frozen: no stretch of frozen picture longer than 0.5 s
- av_sync: audio within EBU R37's window of the picture (leads by at most 40 ms,
  lags by at most 60 ms), measured from the flash-and-beep marks in the test clip
- keyframes: a keyframe exactly every 2 s, so every HLS segment starts on one and
  a player can switch rungs at any segment

    python -m quality.check encode.mp4 --reference reference.mp4
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

MIN_SSIM = 0.95
MIN_PSNR = 35.0
MIN_VMAF = 85.0
MAX_BLACK_S = 0.25
MAX_FROZEN_S = 0.5
AUDIO_MAX_LEAD_MS = 40  # EBU R37
AUDIO_MAX_LAG_MS = 60
KEYFRAME_EVERY_S = 2.0


@dataclass
class Check:
    name: str
    passed: bool
    detail: str


@dataclass
class Report:
    file: str
    checks: list[Check] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def failed(self) -> set[str]:
        return {c.name for c in self.checks if not c.passed}


def _ffmpeg_stderr(*args: str) -> str:
    res = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(res.stderr[-2000:])
    return res.stderr


def _probe(*args: str) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-of", "json", *args], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def has_vmaf() -> bool:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    return " libvmaf " in out


def fidelity(encode: Path, reference: Path) -> Check:
    size = _probe("-select_streams", "v:0", "-show_entries", "stream=width,height", str(reference))["streams"][0]
    scale = f"[0:v]scale={size['width']}:{size['height']}:flags=bicubic,setsar=1[e];[1:v]setsar=1[r]"
    err = _ffmpeg_stderr("-i", str(encode), "-i", str(reference), "-lavfi", f"{scale};[e][r]ssim", "-f", "null", "-")
    ssim = float(re.search(r"All:([0-9.]+)", err).group(1))
    err = _ffmpeg_stderr("-i", str(encode), "-i", str(reference), "-lavfi", f"{scale};[e][r]psnr", "-f", "null", "-")
    psnr_text = re.search(r"average:([0-9.]+|inf)", err).group(1)
    psnr = float("inf") if psnr_text == "inf" else float(psnr_text)
    parts = [f"SSIM {ssim:.4f} (min {MIN_SSIM})", f"PSNR {psnr:.1f} dB (min {MIN_PSNR})"]
    passed = ssim >= MIN_SSIM and psnr >= MIN_PSNR
    if has_vmaf():
        err = _ffmpeg_stderr(
            "-i", str(encode), "-i", str(reference), "-lavfi", f"{scale};[e][r]libvmaf", "-f", "null", "-"
        )
        vmaf = float(re.search(r"VMAF score: ([0-9.]+)", err).group(1))
        parts.append(f"VMAF {vmaf:.1f} (min {MIN_VMAF})")
        passed = passed and vmaf >= MIN_VMAF
    return Check("fidelity", passed, ", ".join(parts))


def black(encode: Path) -> Check:
    err = _ffmpeg_stderr("-i", str(encode), "-vf", f"blackdetect=d={MAX_BLACK_S}:pix_th=0.10", "-an", "-f", "null", "-")
    found = [float(d) for d in re.findall(r"black_duration:([0-9.]+)", err)]
    if found:
        return Check("black", False, f"{len(found)} black stretch(es), longest {max(found):.2f} s")
    return Check("black", True, f"no black longer than {MAX_BLACK_S} s")


def frozen(encode: Path) -> Check:
    err = _ffmpeg_stderr("-i", str(encode), "-vf", f"freezedetect=n=-60dB:d={MAX_FROZEN_S}", "-an", "-f", "null", "-")
    found = [float(d) for d in re.findall(r"freeze_duration: ([0-9.]+)", err)]
    if found:
        return Check("frozen", False, f"{len(found)} frozen stretch(es), longest {max(found):.2f} s")
    return Check("frozen", True, f"no frozen picture longer than {MAX_FROZEN_S} s")


def flash_times(encode: Path) -> list[float]:
    """Times of the all-white marker frames: the picture half of each sync mark."""
    data = _probe(
        "-f",
        "lavfi",
        f"movie={encode},signalstats",
        "-show_entries",
        "frame=pts_time:frame_tags=lavfi.signalstats.YAVG",
    )
    times = []
    for frame in data["frames"]:
        if float(frame["tags"]["lavfi.signalstats.YAVG"]) > 200:
            t = float(frame["pts_time"])
            if not times or t - times[-1] > 0.5:
                times.append(t)
    return times


def beep_times(encode: Path) -> list[float]:
    """Onsets of the 1 kHz beeps: the sound half of each sync mark.

    silencedetect reports where each silence ends, on the stream's own timestamps.
    (Decoding to raw samples and counting them would lose the audio's start time,
    and with it exactly the delay this check is for.)
    """
    err = _ffmpeg_stderr("-i", str(encode), "-vn", "-af", "silencedetect=noise=-30dB:d=0.3", "-f", "null", "-")
    return [float(t) for t in re.findall(r"silence_end: ([0-9.]+)", err)]


def av_sync(encode: Path) -> Check:
    flashes, beeps = flash_times(encode), beep_times(encode)
    if not flashes or not beeps:
        return Check("av_sync", False, f"marks not found ({len(flashes)} flashes, {len(beeps)} beeps)")
    offsets = []
    for f in flashes:
        nearest = min(beeps, key=lambda b: abs(b - f))
        if abs(nearest - f) < 0.5:
            offsets.append((nearest - f) * 1000)
    if not offsets:
        return Check("av_sync", False, "no beep near any flash")
    ms = statistics.median(offsets)
    passed = -AUDIO_MAX_LEAD_MS <= ms <= AUDIO_MAX_LAG_MS
    side = "lags" if ms >= 0 else "leads"
    return Check(
        "av_sync",
        passed,
        f"audio {side} by {abs(ms):.0f} ms over {len(offsets)} marks "
        f"(allowed: lead {AUDIO_MAX_LEAD_MS}, lag {AUDIO_MAX_LAG_MS})",
    )


def keyframes(encode: Path) -> Check:
    data = _probe("-select_streams", "v:0", "-skip_frame", "nokey", "-show_entries", "frame=pts_time", str(encode))
    times = [float(f["pts_time"]) for f in data["frames"]]
    gaps = [round(b - a, 3) for a, b in pairwise(times)]
    off = [g for g in gaps if abs(g - KEYFRAME_EVERY_S) > 0.05]
    if off:
        return Check(
            "keyframes", False, f"{len(off)} of {len(gaps)} keyframe gaps aren't {KEYFRAME_EVERY_S} s (e.g. {off[0]} s)"
        )
    return Check("keyframes", True, f"a keyframe every {KEYFRAME_EVERY_S} s ({len(times)} keyframes)")


def check(encode: Path, reference: Path) -> Report:
    report = Report(str(encode))
    report.checks = [fidelity(encode, reference), black(encode), frozen(encode), av_sync(encode), keyframes(encode)]
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("encodes", nargs="+", type=Path)
    ap.add_argument("--reference", type=Path, required=True)
    args = ap.parse_args(argv)
    failed = 0
    for encode in args.encodes:
        report = check(encode, args.reference)
        print(f"{'PASS' if report.passed else 'FAIL'}  {encode}")
        for c in report.checks:
            print(f"  {'ok  ' if c.passed else 'FAIL'}  {c.name}: {c.detail}")
        failed += not report.passed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
