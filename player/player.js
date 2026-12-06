// An hls.js player that records quality of experience (QoE) as it plays, the
// numbers a streaming team watches: how long until the first frame, how often
// and how long playback stalls, which rung it plays and how often it switches.
//
// ?bug=<name> switches on one planted bug, so the tests can prove they catch it.
// Each bug is a real mistake made in real players.
const params = new URLSearchParams(location.search);
const BUG = params.get("bug") ?? "";
const src = params.get("src") ?? "/media/master.m3u8";

const video = document.getElementById("video");
if (BUG === "no-name") {
  // Bug: the label is dropped, so a screen reader announces only "video".
  video.removeAttribute("aria-label");
}
if (BUG === "keyboard-trap") {
  // Bug: the player is taken out of the tab order, so a keyboard can't reach it.
  video.tabIndex = -1;
}
const qoe = {
  bug: BUG,
  requestedAt: null,
  startupMs: null,
  stalls: 0,
  stalledMs: 0,
  playedMs: 0,
  switches: [],
  levels: [],
  currentHeight: null,
  errors: [],
  fatal: null,
  ended: false,
};
window.qoe = qoe;

let stalledSince = null;
let playingSince = null;

function config() {
  const base = {
    capLevelToPlayerSize: false,
    // Retry a failed segment instead of giving up on the first error.
    fragLoadPolicy: {
      default: {
        maxTimeToFirstByteMs: 8000,
        maxLoadTimeMs: 20000,
        timeoutRetry: { maxNumRetry: 2, retryDelayMs: 0, maxRetryDelayMs: 0 },
        errorRetry: { maxNumRetry: 3, retryDelayMs: 300, maxRetryDelayMs: 2000 },
      },
    },
  };
  if (BUG === "no-retry") {
    // Bug: one failed segment is fatal, so a single network hiccup ends playback.
    base.fragLoadPolicy.default.errorRetry = { maxNumRetry: 0, retryDelayMs: 0, maxRetryDelayMs: 0 };
  }
  return base;
}

const hls = new Hls(config());
window.hls = hls;

hls.on(Hls.Events.MANIFEST_PARSED, (_e, data) => {
  qoe.levels = data.levels.map((l) => ({ height: l.height, bitrate: l.bitrate }));
  if (BUG === "pinned-rung") {
    // Bug: the player pins the top rung (someone "wanted the best quality"), so
    // it never adapts down on a slow connection and stalls instead.
    hls.currentLevel = data.levels.length - 1;
  }
  if (BUG === "no-captions") {
    // Bug: subtitles are loaded but the track is never shown.
    hls.subtitleDisplay = false;
  }
});

hls.on(Hls.Events.LEVEL_SWITCHED, (_e, data) => {
  const height = hls.levels[data.level]?.height ?? null;
  qoe.switches.push({ at: video.currentTime, height });
  qoe.currentHeight = height;
});

hls.on(Hls.Events.ERROR, (_e, data) => {
  qoe.errors.push({ type: data.type, details: data.details, fatal: data.fatal });
  if (data.fatal) {
    qoe.fatal = data.details;
    hls.destroy();
  }
});

video.addEventListener("playing", () => {
  const now = performance.now();
  if (qoe.startupMs === null && qoe.requestedAt !== null) qoe.startupMs = Math.round(now - qoe.requestedAt);
  if (stalledSince !== null) {
    qoe.stalledMs += now - stalledSince;
    stalledSince = null;
  }
  playingSince = now;
});

video.addEventListener("waiting", () => {
  if (qoe.startupMs === null || video.seeking) return; // startup and seeks aren't stalls
  const now = performance.now();
  if (playingSince !== null) qoe.playedMs += now - playingSince;
  playingSince = null;
  qoe.stalls += 1;
  stalledSince = now;
});

video.addEventListener("pause", () => {
  if (playingSince !== null) qoe.playedMs += performance.now() - playingSince;
  playingSince = null;
});
video.addEventListener("ended", () => {
  qoe.ended = true;
});

// Seeking: the bug version snaps to the start of the segment, as a player does
// when it only seeks to keyframes and forgets to decode forward to the target.
window.seekTo = (seconds) => {
  video.currentTime = BUG === "seek-snaps" ? Math.floor(seconds / 2) * 2 : seconds;
};

// The rebuffering ratio: time stalled over time stalled plus time playing.
window.rebufferRatio = () => {
  const now = performance.now();
  const played = qoe.playedMs + (playingSince !== null ? now - playingSince : 0);
  const stalled = qoe.stalledMs + (stalledSince !== null ? now - stalledSince : 0);
  return played + stalled === 0 ? 0 : stalled / (played + stalled);
};

window.start = () => {
  qoe.requestedAt = performance.now();
  hls.loadSource(src);
  hls.attachMedia(video);
  hls.once(Hls.Events.MEDIA_ATTACHED, () => video.play());
};

// Show the numbers on the page for a person watching.
setInterval(() => {
  const rows = {
    "Startup": qoe.startupMs === null ? "-" : `${qoe.startupMs} ms`,
    "Rung": qoe.currentHeight ? `${qoe.currentHeight}p` : "-",
    "Switches": qoe.switches.length,
    "Stalls": qoe.stalls,
    "Rebuffering": `${(window.rebufferRatio() * 100).toFixed(1)}%`,
    "Errors": qoe.errors.length,
  };
  document.getElementById("stats").innerHTML = Object.entries(rows)
    .map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`)
    .join("");
}, 500);

if (params.get("autoplay") !== "0") window.start();
