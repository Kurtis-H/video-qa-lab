"""Video upload service: resumable uploads, checked and transcoded to HLS.

Uploads follow the core of the tus protocol (tus.io): create an upload with its
total size, then append chunks at an offset. A dropped connection resumes from
the offset the server reports, so a large file never starts over.

When the upload is complete, the file is checked before ffmpeg opens it:

- its real container, from its first bytes (MP4, Matroska/WebM or MPEG-TS),
  whatever its name says. Playlists and ffmpeg concat lists are refused: they
  make ffmpeg open other files or URLs, which is how upload services get used to
  reach internal addresses (server-side request forgery).
- one video stream no bigger than 3840x2160 and no longer than 10 minutes, so a
  tiny file can't claim to be enormous and tie up the transcoder.

Then ffmpeg makes a 2-rung HLS ladder from it, limited to local files, stopped at
the first decode error (a truncated file must not become a shorter video), and
given a time limit.

UNSAFE_UPLOADS=1 turns the checks off and adds the protocol whitelist commonly
suggested online to "make HLS input work". It exists so the tests can prove the
attack is real.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request, Response

MAX_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", 200 * 1024 * 1024))
MAX_WIDTH, MAX_HEIGHT = 3840, 2160
MAX_SECONDS = 600
TRANSCODE_TIMEOUT_S = 120
TUS_VERSION = "1.0.0"


@dataclass
class Upload:
    id: str
    name: str
    length: int
    offset: int = 0
    state: str = "receiving"  # receiving, ready, rejected
    reason: str = ""


def unsafe() -> bool:
    return os.environ.get("UNSAFE_UPLOADS") == "1"


def sniff(head: bytes) -> str | None:
    """The container a file really is, from its first bytes. None if it's none we accept."""
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "matroska"
    if len(head) >= 377 and head[0] == 0x47 and head[188] == 0x47 and head[376] == 0x47:
        return "mpegts"
    return None


def probe(path: Path, fmt: str | None) -> dict:
    args = ["ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_format"]
    if not unsafe():
        args += ["-protocol_whitelist", "file", "-f", {"mp4": "mov", "matroska": "matroska", "mpegts": "mpegts"}[fmt]]
    res = subprocess.run([*args, str(path)], capture_output=True, text=True, timeout=30)
    if res.returncode != 0:
        raise ValueError("not a readable video")
    return json.loads(res.stdout)


def check(path: Path) -> None:
    """Raise ValueError with a reason a person can act on if the file can't be accepted."""
    with path.open("rb") as f:
        head = f.read(512)
    fmt = sniff(head)
    if fmt is None:
        raise ValueError("not an MP4, WebM/Matroska or MPEG-TS video")
    info = probe(path, fmt)
    video = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    if len(video) != 1:
        raise ValueError(f"expected one video stream, found {len(video)}")
    width, height = int(video[0].get("width", 0)), int(video[0].get("height", 0))
    if width <= 0 or height <= 0 or width > MAX_WIDTH or height > MAX_HEIGHT:
        raise ValueError(f"picture is {width}x{height}; the most allowed is {MAX_WIDTH}x{MAX_HEIGHT}")
    duration = float(info.get("format", {}).get("duration") or 0)
    if not 0 < duration <= MAX_SECONDS:
        raise ValueError(f"duration {duration:.0f} s; it must be between 0 and {MAX_SECONDS} s")


def transcode(src: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    # -xerror: stop at the first decode error. Without it ffmpeg finishes a truncated
    # file "successfully" and the service would publish half a video.
    guard = [] if unsafe() else ["-xerror", "-protocol_whitelist", "file"]
    loose = ["-protocol_whitelist", "file,http,https,tcp,tls,crypto"] if unsafe() else []
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        *guard,
        *loose,
        "-i",
        str(src),
        "-filter_complex",
        "[0:v]split=2[a][b];[a]scale=-2:240[v0];[b]scale=-2:480[v1]",
        "-map",
        "[v0]",
        "-map",
        "[v1]",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-g",
        "60",
        "-keyint_min",
        "60",
        "-sc_threshold",
        "0",
        "-b:v:0",
        "300k",
        "-b:v:1",
        "900k",
        "-f",
        "hls",
        "-hls_time",
        "2",
        "-hls_playlist_type",
        "vod",
        "-master_pl_name",
        "master.m3u8",
        "-var_stream_map",
        "v:0 v:1",
        "-hls_segment_filename",
        str(out / "%v_%03d.ts"),
        str(out / "%v.m3u8"),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=TRANSCODE_TIMEOUT_S)
    if res.returncode != 0:
        raise ValueError("the video couldn't be transcoded")


def create_app(root: Path) -> FastAPI:
    app = FastAPI(title="Video upload service")
    uploads: dict[str, Upload] = {}
    root.mkdir(parents=True, exist_ok=True)

    def get(upload_id: str) -> Upload:
        if upload_id not in uploads:
            raise HTTPException(404, "no such upload")
        return uploads[upload_id]

    def data_path(u: Upload) -> Path:
        return root / u.id / "upload.bin"

    @app.post("/uploads", status_code=201)
    def create(
        response: Response,
        upload_length: int = Header(..., alias="Upload-Length"),
        filename: str = Header("video", alias="Upload-Filename"),
    ) -> dict:
        if upload_length <= 0:
            raise HTTPException(400, "Upload-Length must be positive")
        if upload_length > MAX_BYTES:
            raise HTTPException(413, f"uploads are limited to {MAX_BYTES} bytes")
        u = Upload(uuid.uuid4().hex, Path(filename).name[:100], upload_length)
        uploads[u.id] = u
        (root / u.id).mkdir()
        data_path(u).touch()
        response.headers["Location"] = f"/uploads/{u.id}"
        response.headers["Tus-Resumable"] = TUS_VERSION
        return {"id": u.id}

    @app.head("/uploads/{upload_id}")
    def offset(upload_id: str, response: Response) -> None:
        u = get(upload_id)
        response.headers["Upload-Offset"] = str(u.offset)
        response.headers["Upload-Length"] = str(u.length)
        response.headers["Cache-Control"] = "no-store"

    @app.patch("/uploads/{upload_id}", status_code=204)
    async def append(
        upload_id: str, request: Request, response: Response, upload_offset: int = Header(..., alias="Upload-Offset")
    ) -> None:
        u = get(upload_id)
        if u.state != "receiving":
            raise HTTPException(409, "upload is already complete")
        if upload_offset != u.offset:
            # The client's idea of where it is differs from ours: it must ask (HEAD) and resume.
            raise HTTPException(409, f"offset is {u.offset}, not {upload_offset}")
        body = await request.body()
        if u.offset + len(body) > u.length:
            raise HTTPException(413, "more data than Upload-Length")
        with data_path(u).open("ab") as f:
            f.write(body)
        u.offset += len(body)
        response.headers["Upload-Offset"] = str(u.offset)

    @app.post("/uploads/{upload_id}/finish")
    def finish(upload_id: str) -> dict:
        u = get(upload_id)
        if u.offset != u.length:
            raise HTTPException(409, f"only {u.offset} of {u.length} bytes received")
        src = data_path(u)
        if unsafe():
            # The mistake: trust the name the user gave, and let ffmpeg work out the rest.
            named = src.with_name(u.name)
            shutil.copy(src, named)
            src = named
        else:
            try:
                check(src)
            except (ValueError, subprocess.TimeoutExpired) as exc:
                u.state, u.reason = "rejected", str(exc)
                raise HTTPException(422, u.reason) from exc
        try:
            transcode(src, root / u.id / "hls")
        except (ValueError, subprocess.TimeoutExpired) as exc:
            u.state, u.reason = "rejected", "the video couldn't be transcoded"
            raise HTTPException(422, u.reason) from exc
        u.state = "ready"
        return {"id": u.id, "state": u.state, "playlist": f"/uploads/{u.id}/hls/master.m3u8"}

    @app.get("/uploads/{upload_id}/hls/{name}")
    def hls(upload_id: str, name: str) -> Response:
        u = get(upload_id)
        path = root / u.id / "hls" / Path(name).name
        if u.state != "ready" or not path.is_file():
            raise HTTPException(404, "not found")
        kind = "application/vnd.apple.mpegurl" if path.suffix == ".m3u8" else "video/mp2t"
        return Response(path.read_bytes(), media_type=kind)

    return app


app = create_app(Path(os.environ.get("UPLOAD_ROOT") or Path(tempfile.gettempdir()) / "video-uploads"))
