"""Resumable uploads: a dropped connection resumes, and the file arrives intact."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

CHUNK = 64 * 1024


def start(service: TestClient, data: bytes, name: str = "clip.mp4") -> str:
    r = service.post("/uploads", headers={"Upload-Length": str(len(data)), "Upload-Filename": name})
    assert r.status_code == 201, r.text
    assert r.headers["Location"] == f"/uploads/{r.json()['id']}"
    return r.json()["id"]


def send(service: TestClient, upload_id: str, data: bytes, offset: int) -> int:
    r = service.patch(f"/uploads/{upload_id}", content=data, headers={"Upload-Offset": str(offset)})
    assert r.status_code == 204, r.text
    return int(r.headers["Upload-Offset"])


def upload(service: TestClient, data: bytes, name: str = "clip.mp4") -> str:
    upload_id = start(service, data, name)
    offset = 0
    while offset < len(data):
        offset = send(service, upload_id, data[offset : offset + CHUNK], offset)
    return upload_id


def test_an_interrupted_upload_resumes_and_arrives_intact(service: TestClient, media: Path, tmp_path: Path) -> None:
    data = (media / "clip.mp4").read_bytes()
    upload_id = start(service, data)
    offset = send(service, upload_id, data[:CHUNK], 0)

    # The connection drops after the server stored the second chunk, so the client never
    # heard back. It retries the same chunk at the offset it last knew, and is told no.
    send(service, upload_id, data[CHUNK : 2 * CHUNK], offset)
    stale = service.patch(
        f"/uploads/{upload_id}", content=data[CHUNK : 2 * CHUNK], headers={"Upload-Offset": str(offset)}
    )
    assert stale.status_code == 409

    # So it asks where the server is, and carries on from there.
    offset = int(service.head(f"/uploads/{upload_id}").headers["Upload-Offset"])
    assert offset == 2 * CHUNK
    while offset < len(data):
        offset = send(service, upload_id, data[offset : offset + CHUNK], offset)

    stored = tmp_path / "uploads" / upload_id / "upload.bin"
    assert hashlib.sha256(stored.read_bytes()).hexdigest() == hashlib.sha256(data).hexdigest()
    done = service.post(f"/uploads/{upload_id}/finish")
    assert done.status_code == 200, done.text
    master = service.get(done.json()["playlist"])
    assert master.status_code == 200 and master.text.count("#EXT-X-STREAM-INF") == 2


def test_each_accepted_container_transcodes(service: TestClient, media: Path) -> None:
    for name in ("clip.mp4", "clip.webm", "clip.ts"):
        upload_id = upload(service, (media / name).read_bytes(), name)
        r = service.post(f"/uploads/{upload_id}/finish")
        assert r.status_code == 200, (name, r.text)


def test_limits_on_size_and_order(service: TestClient, media: Path, monkeypatch) -> None:
    from pipeline import app as service_module

    too_big = service_module.MAX_BYTES + 1
    assert service.post("/uploads", headers={"Upload-Length": str(too_big)}).status_code == 413
    assert service.post("/uploads", headers={"Upload-Length": "0"}).status_code == 400

    data = (media / "clip.mp4").read_bytes()
    upload_id = start(service, data)
    past_the_end = service.patch(f"/uploads/{upload_id}", content=data + b"x", headers={"Upload-Offset": "0"})
    assert past_the_end.status_code == 413
    send(service, upload_id, data[:CHUNK], 0)
    early = service.post(f"/uploads/{upload_id}/finish")
    assert early.status_code == 409 and "bytes received" in early.json()["detail"]
    assert service.head("/uploads/nope").status_code == 404


def test_a_finished_upload_takes_no_more_data(service: TestClient, media: Path) -> None:
    data = (media / "clip.mp4").read_bytes()
    upload_id = upload(service, data)
    assert service.post(f"/uploads/{upload_id}/finish").status_code == 200
    late = service.patch(f"/uploads/{upload_id}", content=b"x", headers={"Upload-Offset": str(len(data))})
    assert late.status_code == 409
