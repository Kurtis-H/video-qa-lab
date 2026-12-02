"""Hostile and broken files are refused before ffmpeg can be tricked by them.

The attack: a "video" that is really an HLS playlist (or an ffmpeg concat list)
pointing at an internal address. ffmpeg follows it, so the upload service makes
requests on the attacker's behalf: server-side request forgery. Modern ffmpeg
blocks the simple version by default, so the attack needs a service that loosened
those defaults; the protocol whitelist commonly suggested online to "make HLS
input work" does exactly that. UNSAFE_UPLOADS=1 is that service.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pipeline.tests.test_uploads import upload


def playlist(url: str) -> bytes:
    return f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2.0,\n{url}/internal-admin.ts\n#EXT-X-ENDLIST\n".encode()


def test_the_playlist_attack_works_on_a_loosened_service(service: TestClient, canary, monkeypatch) -> None:
    """Proof the attack is real: on the misconfigured service, the internal address is reached."""
    url, hits = canary
    monkeypatch.setenv("UNSAFE_UPLOADS", "1")
    upload_id = upload(service, playlist(url), "video.m3u8")
    service.post(f"/uploads/{upload_id}/finish")
    assert hits == ["/internal-admin.ts"]


def test_the_playlist_attack_is_refused_before_ffmpeg_opens_it(service: TestClient, canary) -> None:
    url, hits = canary
    for name in ("video.m3u8", "video.mp4"):
        upload_id = upload(service, playlist(url), name)
        r = service.post(f"/uploads/{upload_id}/finish")
        assert r.status_code == 422 and "not an MP4" in r.json()["detail"], (name, r.text)
    assert hits == []  # nothing was ever requested


@pytest.mark.parametrize(
    ("name", "content", "reason"),
    [
        ("list.mp4", b"ffconcat version 1.0\nfile /etc/passwd\n", "not an MP4"),
        ("photo.mp4", None, "not an MP4"),  # a JPEG with a video's name
        ("empty.mp4", b"\x00" * 64, "not an MP4"),
    ],
)
def test_things_that_are_not_videos_are_refused(service: TestClient, media: Path, name, content, reason) -> None:
    data = content if content is not None else (media / "photo.jpg").read_bytes()
    upload_id = upload(service, data, name)
    r = service.post(f"/uploads/{upload_id}/finish")
    assert r.status_code == 422 and reason in r.json()["detail"]


def test_a_tiny_file_claiming_a_huge_picture_is_refused(service: TestClient, media: Path) -> None:
    data = (media / "huge.mp4").read_bytes()
    assert len(data) < 200_000  # small to upload, enormous to decode
    upload_id = upload(service, data, "huge.mp4")
    r = service.post(f"/uploads/{upload_id}/finish")
    assert r.status_code == 422 and "8000x8000" in r.json()["detail"]


def test_audio_without_video_is_refused(service: TestClient, media: Path) -> None:
    upload_id = upload(service, (media / "audio-only.mp4").read_bytes(), "song.mp4")
    r = service.post(f"/uploads/{upload_id}/finish")
    assert r.status_code == 422 and "one video stream" in r.json()["detail"]


def test_a_truncated_video_is_refused_cleanly(service: TestClient, media: Path) -> None:
    """Its header still says 4 s and 120 frames; half the data is missing.

    ffmpeg logs "partial file" and still exits 0, so before -xerror this test
    failed: the service published a 2-second video and called it ready.
    """
    data = (media / "clip.mp4").read_bytes()
    upload_id = upload(service, data[: len(data) // 2], "cut.mp4")
    r = service.post(f"/uploads/{upload_id}/finish")
    assert r.status_code == 422
    assert service.get(f"/uploads/{upload_id}/hls/master.m3u8").status_code == 404
