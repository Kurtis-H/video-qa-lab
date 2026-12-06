# video-qa-lab

Testing video the way a streaming team does: the player and the encodes.

- **Player tests.** An [hls.js](https://github.com/video-dev/hls.js) player plays an HLS ladder (240p, 480p, 720p) in real Chrome, driven by Playwright. Tests check what viewers notice: how fast it starts, whether it stalls, whether it picks a rung the connection can carry, whether seeks land, whether captions show, and whether it survives a dropped segment. The player records quality-of-experience numbers as it plays (startup time, stalls, rebuffering ratio, rung switches), and the tests fail on them.
- **Quality gate.** Plain ffmpeg checks on an encode: picture fidelity against the reference (SSIM, PSNR, and VMAF when ffmpeg has it), black and frozen picture, audio/video sync, keyframe spacing. A second check covers the ladder itself: real peak bitrate against the declared `BANDWIDTH`, real against declared resolution, every segment starting on a keyframe.
- **Upload pipeline.** A service that takes resumable uploads, refuses hostile and broken files before ffmpeg opens them, and transcodes the rest to HLS.
- **Streaming load.** k6 viewers that watch in real time, where a segment slower to fetch than to play counts as a stall.
- **Proof.** Every test has a planted bug or defect it must catch, and CI checks that each one is caught while clean media passes.

Everything runs from generated media, so nothing large is committed and every run starts from the same input.

## The test clip

`media/make.sh` builds a 40-second reference clip with ffmpeg: a moving test pattern with a frame counter, and every 2 seconds one white frame together with a 50 ms 1 kHz beep. Those flash-and-beep marks are what the sync check measures. A caption names each beep ("Beep 5" at 8 s), so the caption test can check timing too.

From the reference it builds the HLS ladder: three rungs with 2-second segments, a keyframe every 2 seconds so every segment starts on one, audio as its own rendition, and the captions as a WebVTT subtitle rendition.

## Player tests

| Test | What it checks | Planted bug it catches |
|---|---|---|
| starts within budget and plays without stalling | First frame in under 2.5 s, no stalls, no fatal errors | |
| climbs to the 720p rung on a fast connection | Adaptive bitrate goes up when it can | |
| on a slow connection, settles on a rung it can sustain | At 700 kbps (via the Chrome DevTools Protocol), plays below 720p and stalls less than 10% of the time | `pinned-rung`: the top rung is forced, so it stalls instead of adapting |
| a seek lands where it was asked | A seek to 25.5 s lands within 0.5 s and playback carries on | `seek-snaps`: seeks snap back to the segment start |
| shows the caption for each beep | "Beep 5" is an active, showing cue at 8.3 s | `no-captions`: subtitles load but never show |
| survives a failed segment download | One segment request is reset; playback continues with no fatal error | `no-retry`: one failed segment is fatal |
| no WCAG 2.1 AA violations, while playing | axe finds no WCAG 2.1 A or AA violation on the playing page | |
| the video has a name a screen reader can announce | The video's accessible name describes the clip (it had none: a screen reader said only "video") | `no-name`: the label is dropped |
| a keyboard alone can reach the player and pause and resume it | Tab focuses the player; Space pauses, then resumes | `keyboard-trap`: the player leaves the tab order |
| captions are on from the start | A captions or subtitles track is showing with no setting changed | |

`scripts/prove-player-bugs.mjs` runs each bug's test twice. Without the bug it must pass; with it (`?bug=<name>` on the player) it must fail. All six are caught:

| Planted bug | Without the bug | With the bug |
|---|---|---|
| pinned-rung | pass | fail (caught) |
| no-captions | pass | fail (caught) |
| seek-snaps | pass | fail (caught) |
| no-retry | pass | fail (caught) |
| no-name | pass | fail (caught) |
| keyboard-trap | pass | fail (caught) |

The tests use Google Chrome, not Playwright's bundled Chromium, which can't decode H.264 or AAC.

## Quality gate

```
python -m quality.check encode.mp4 --reference media/out/reference.mp4
python -m quality.ladder media/out/hls/master.m3u8
```

| Check | Fails when | Threshold |
|---|---|---|
| fidelity | the picture is too far from the reference | SSIM 0.95, PSNR 35 dB, VMAF 85 (when available) |
| black | black picture lasts too long | 0.25 s |
| frozen | the picture freezes too long | 0.5 s |
| av_sync | audio is too far from the picture | [EBU R37](https://tech.ebu.ch/publications/r037): audio leads by at most 40 ms, lags by at most 60 ms |
| keyframes | keyframes aren't exactly 2 s apart | 2 s, so 2-second segments each start on one |
| ladder bandwidth | a segment's real bitrate is above the declared `BANDWIDTH` | the HLS spec defines `BANDWIDTH` as the peak |
| ladder resolution | the declared `RESOLUTION` isn't the real picture size | exact |
| ladder keyframes | a segment doesn't start on a keyframe | every segment |
| ladder segment length | a segment is longer than `#EXT-X-TARGETDURATION` | the target |

`quality/defects.sh` makes a clean 720p encode and one encode per defect. Each defect is a real way encodes go wrong:

| Encode | Defect | Caught by | Measured |
|---|---|---|---|
| clean | none | passes everything | SSIM 0.994, PSNR 43 dB, sync 0 ms |
| blocky | starved bitrate (120 kbps) | fidelity | SSIM 0.880, PSNR 25 dB |
| black | 1.5 s of black | black (also frozen and fidelity) | 1.53 s |
| frozen | 2 s of repeated frames | frozen (also fidelity) | 1.03 s stretches |
| av-offset | audio 200 ms late | av_sync | audio lags by 199 ms |
| bad-keyframes | keyframes every 5 s | keyframes | 5.0 s gaps |

The ladder tests break copies of the real ladder: an understated `BANDWIDTH`, a wrong `RESOLUTION`, and segments cut every 2 s from an encode with keyframes every 5 s. Each is caught by its own check.

### What the gate found

The first time the ladder check ran, **every rung failed**. ffmpeg's HLS muxer had declared a `BANDWIDTH` below the real peak: 436 kbps for a 240p rung that peaked at 644 kbps, 2,856 for a 720p rung that peaked at 2,931. A player picks rungs by that number, so understating it makes the player choose rungs the connection can't carry. Now `media/master.py` measures each rung after encoding and writes the real peak as `BANDWIDTH`, with `AVERAGE-BANDWIDTH` beside it, the way packaging tools do. The test `test_an_understated_bandwidth_is_caught` puts ffmpeg's original figure back and requires the check to fail.

The audio/video sync check had a bug of its own at first. It decoded the audio to raw samples and counted them, which drops the stream's start time, and with it exactly the 200 ms delay it was meant to catch: it measured 21 ms. It now finds the beeps with ffmpeg's `silencedetect`, which works on the stream's real timestamps.

## Upload pipeline

`pipeline/app.py` is a FastAPI service. Uploads follow the core of the [tus](https://tus.io) protocol: create an upload with its size, append chunks at an offset, and after a dropped connection ask the server for its offset and carry on.

When an upload is complete, the file is checked before ffmpeg opens it. Its real container must be MP4, WebM/Matroska or MPEG-TS, judged by its first bytes, not its name. It must have one video stream, at most 3840x2160 and at most 10 minutes. ffmpeg then makes a 2-rung HLS ladder, limited to local files and stopped at the first decode error.

| Test | Shows |
|---|---|
| an interrupted upload resumes and arrives intact | A retried chunk is refused with 409; the client asks for the offset, resumes, and the stored file's SHA-256 matches |
| each accepted container transcodes | MP4, WebM and MPEG-TS each become a 2-rung ladder |
| limits on size and order | Too large: 413. Past the declared length: 413. Finishing early: 409 |
| the playlist attack works on a loosened service | With `UNSAFE_UPLOADS=1`, an HLS playlist uploaded as `video.m3u8` makes ffmpeg request an internal address (a local canary server records it) |
| the playlist attack is refused | The same file, named `.m3u8` or `.mp4`, is refused with 422, and the canary gets no request |
| things that aren't videos are refused | An ffmpeg concat list pointing at `/etc/passwd`, a JPEG named `.mp4`, an empty file |
| a tiny file claiming a huge picture is refused | A small file that decodes to 8000x8000 |
| audio without video, a truncated video | Each refused with a reason |

Two things came out of building it:

- **Modern ffmpeg already blocks the simple attack.** ffmpeg 6.1 won't treat a `.mp4` as a playlist, and a playlist read from a local file may only open local files. The attack needs a service that loosened those defaults; the protocol whitelist often suggested online to "make HLS input work" does exactly that. So the test proves the attack against that configuration, and the safe service doesn't rely on ffmpeg's defaults: it checks the container itself.
- **A truncated MP4 was published as a shorter video.** Its index sits at the front, so the header still promised 4 seconds; ffmpeg logged "partial file" and exited 0, and the service called the half-video ready. The test failed until the transcode ran with `-xerror`.

## Streaming load

`load/viewers.js` is a k6 test in which each virtual user watches one rung in real time: one 2-second segment every 2 seconds, as a player does once its buffer is full. A segment that takes longer to fetch than to play would make that viewer stall, so the main threshold is late segments under 1%, with segment fetch p95 under 500 ms and failed requests under 1%.

CI runs 100 viewers against the local origin. Then it slows every segment to 2.5 s (`SEGMENT_DELAY_MS`) and requires the test to fail. It does: every segment is late.

## Run it

Needs ffmpeg, Node 22, Python 3.12 and Google Chrome.

```
bash media/make.sh                          # the test media
npm ci && npx playwright test               # player tests
node scripts/prove-player-bugs.mjs          # each planted bug caught
pip install -r requirements.txt && python -m pytest quality   # the gate, and each defect caught
npm run serve                               # the player at http://127.0.0.1:8600
python -m pytest pipeline                   # the upload pipeline
k6 run load/viewers.js                      # viewers against npm run serve
```

## CI

- **lint:** ruff, and the shell scripts parse.
- **Quality gate catches every defect:** builds the media, checks the ladder, runs the gate tests.
- **Player tests and planted bugs:** builds the media, runs the player tests in Chrome, then proves each planted bug is caught.
- **Upload pipeline refuses hostile files:** the pipeline tests.
- **Streaming load test:** 100 viewers on a healthy origin, then proof the test fails on a slow one.

## Limits

- One player (hls.js) in one browser. Safari plays HLS natively and would need its own run.
- Throttling is Chrome's network emulation: steady bandwidth and latency, not real packet loss or a connection that comes and goes.
- The budgets (2.5 s startup, 10% rebuffering) fit a 40-second clip served from localhost. A real service sets them from its own viewing data.
- VMAF runs only when ffmpeg is built with libvmaf; SSIM and PSNR always run.
- The upload service keeps uploads in memory and transcodes while the request waits. A real one would queue the work and keep state in a database; the checks would be the same.
- The load test runs against a local Node server, so it shows the test works, not what a CDN can carry.
