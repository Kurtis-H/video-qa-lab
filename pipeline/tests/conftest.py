from __future__ import annotations

import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pipeline.app import create_app


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


@pytest.fixture(scope="session")
def media(tmp_path_factory) -> Path:
    """Small real files to upload, made with ffmpeg."""
    d = tmp_path_factory.mktemp("media")
    src = ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=4", "-f", "lavfi", "-i", "sine=d=4"]
    ffmpeg(*src, "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / "clip.mp4"))
    ffmpeg(*src, "-c:v", "libvpx-vp9", "-deadline", "realtime", "-c:a", "libopus", str(d / "clip.webm"))
    ffmpeg(
        *src,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-f",
        "mpegts",
        str(d / "clip.ts"),
    )
    # A real, tiny file that claims a huge picture: 8000x8000.
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=black:size=8000x8000:rate=1:duration=1",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        str(d / "huge.mp4"),
    )
    ffmpeg("-f", "lavfi", "-i", "sine=d=3", "-c:a", "aac", str(d / "audio-only.mp4"))
    ffmpeg("-f", "lavfi", "-i", "testsrc2=size=320x240:duration=1", "-frames:v", "1", str(d / "photo.jpg"))
    return d


@pytest.fixture
def service(tmp_path: Path):
    with TestClient(create_app(tmp_path / "uploads")) as client:
        yield client


@pytest.fixture
def canary():
    """An HTTP server standing in for an internal address. Records every request it gets."""
    hits: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            hits.append(self.path)
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", hits
    server.shutdown()
