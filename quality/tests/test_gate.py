"""The quality gate passes clean media and catches every planted defect.

A gate that never fails proves nothing, so each defect is a real encode made by
quality/defects.sh (or a broken copy of the ladder), and each must fail the check
built for it, while the clean encode and the real ladder pass everything.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from quality.check import check
from quality.ladder import check_ladder

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT / "media" / "out" / "reference.mp4"
HLS = ROOT / "media" / "out" / "hls"

ENCODE_DEFECTS = {
    "blocky": "fidelity",
    "black": "black",
    "frozen": "frozen",
    "av-offset": "av_sync",
    "bad-keyframes": "keyframes",
}


@pytest.fixture(scope="session")
def encodes(tmp_path_factory) -> Path:
    if not REFERENCE.exists():
        pytest.fail("run media/make.sh first")
    out = tmp_path_factory.mktemp("encodes")
    subprocess.run(["bash", str(ROOT / "quality" / "defects.sh"), str(REFERENCE), str(out)], check=True)
    return out


def test_a_clean_encode_passes_every_check(encodes: Path) -> None:
    report = check(encodes / "clean.mp4", REFERENCE)
    assert report.passed, [f"{c.name}: {c.detail}" for c in report.checks if not c.passed]


@pytest.mark.parametrize("defect", ENCODE_DEFECTS)
def test_each_planted_defect_fails_its_check(encodes: Path, defect: str) -> None:
    report = check(encodes / f"{defect}.mp4", REFERENCE)
    assert ENCODE_DEFECTS[defect] in report.failed(), [f"{c.name}: {c.detail}" for c in report.checks]


def test_the_real_ladder_passes(tmp_path: Path) -> None:
    failed = [f"{c.name}: {c.detail}" for c in check_ladder(HLS / "master.m3u8") if not c.passed]
    assert failed == []


def _copy_ladder(tmp_path: Path) -> Path:
    copy = tmp_path / "hls"
    shutil.copytree(HLS, copy)
    return copy / "master.m3u8"


def test_an_understated_bandwidth_is_caught(tmp_path: Path) -> None:
    master = _copy_ladder(tmp_path)
    text = master.read_text()
    # What ffmpeg itself declared for 720p before the build measured it.
    master.write_text(
        re.sub(r"BANDWIDTH=\d+(,AVERAGE-BANDWIDTH=\d+,RESOLUTION=1280x720)", r"BANDWIDTH=2855600\1", text)
    )
    failed = {c.name for c in check_ladder(master) if not c.passed}
    assert failed == {"720p bandwidth"}


def test_a_wrong_resolution_is_caught(tmp_path: Path) -> None:
    master = _copy_ladder(tmp_path)
    master.write_text(master.read_text().replace("RESOLUTION=854x480", "RESOLUTION=1280x720"))
    failed = {c.name for c in check_ladder(master) if not c.passed}
    assert failed == {"480p resolution"}


def test_segments_cut_between_keyframes_are_caught(tmp_path: Path, encodes: Path) -> None:
    """Keyframes every 5 s, cut every 2 s anyway: most segments can't be switched into."""
    rung = tmp_path / "hls" / "720p"
    rung.mkdir(parents=True)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(encodes / "bad-keyframes.mp4"),
            "-map",
            "0:v",
            "-c",
            "copy",
            "-f",
            "hls",
            "-hls_time",
            "2",
            "-hls_flags",
            "split_by_time",
            "-hls_playlist_type",
            "vod",
            "-hls_segment_filename",
            str(rung / "seg_%03d.ts"),
            str(rung / "index.m3u8"),
        ],
        check=True,
    )
    master = tmp_path / "hls" / "master.m3u8"
    master.write_text("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=99000000,RESOLUTION=1280x720\n720p/index.m3u8\n")
    failed = {c.name for c in check_ladder(master) if not c.passed}
    assert "720p keyframes" in failed
