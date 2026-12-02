# video-qa-lab

Testing video the way a streaming team does: the player and the encodes.

- **Player tests.** An [hls.js](https://github.com/video-dev/hls.js) player plays an HLS ladder (240p, 480p, 720p) in real Chrome, driven by Playwright. Tests check what viewers notice: how fast it starts, whether it stalls, whether it picks a rung the connection can carry, whether seeks land, whether captions show, and whether it survives a dropped segment. The player records quality-of-experience numbers as it plays (startup time, stalls, rebuffering ratio, rung switches), and the tests fail on them.
- **Quality gate.** Plain ffmpeg checks on an encode: picture fidelity against the reference (SSIM, PSNR, and VMAF when ffmpeg has it), black and frozen picture, audio/video sync, keyframe spacing. A second check covers the ladder itself: real peak bitrate against the declared `BANDWIDTH`, real against declared resolution, every segment starting on a keyframe.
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

`scripts/prove-player-bugs.mjs` runs each bug's test twice. Without the bug it must pass; with it (`?bug=<name>` on the player) it must fail. All four are caught:

| Planted bug | Without the bug | With the bug |
|---|---|---|
| pinned-rung | pass | fail (caught) |
| no-captions | pass | fail (caught) |
| seek-snaps | pass | fail (caught) |
| no-retry | pass | fail (caught) |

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

## Run it

Needs ffmpeg, Node 22, Python 3.12 and Google Chrome.

```
bash media/make.sh                          # the test media
npm ci && npx playwright test               # player tests
node scripts/prove-player-bugs.mjs          # each planted bug caught
pip install -r requirements.txt && python -m pytest quality   # the gate, and each defect caught
npm run serve                               # the player at http://127.0.0.1:8600
```

## CI

- **lint:** ruff, and the shell scripts parse.
- **Quality gate catches every defect:** builds the media, checks the ladder, runs the gate tests.
- **Player tests and planted bugs:** builds the media, runs the player tests in Chrome, then proves each planted bug is caught.

## Limits

- One player (hls.js) in one browser. Safari plays HLS natively and would need its own run.
- Throttling is Chrome's network emulation: steady bandwidth and latency, not real packet loss or a connection that comes and goes.
- The budgets (2.5 s startup, 10% rebuffering) fit a 40-second clip served from localhost. A real service sets them from its own viewing data.
- VMAF runs only when ffmpeg is built with libvmaf; SSIM and PSNR always run.
