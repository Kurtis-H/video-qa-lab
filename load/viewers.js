// k6: viewers watching the HLS ladder, at the pace of real playback.
//
// Each virtual user is one viewer: it loads the master playlist, picks a rung,
// then fetches one 2-second segment every 2 seconds, as a player does once its
// buffer is full. A segment that takes longer to fetch than it takes to play
// means that viewer stalls, so "late segments" is the number that matters, not
// just response time.
//
//   k6 run load/viewers.js                      # against npm run serve
//   BASE_URL=... VIEWERS=200 k6 run load/viewers.js
import http from "k6/http";
import { check, sleep } from "k6";
import { Rate, Trend } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://127.0.0.1:8600/media";
const VIEWERS = Number(__ENV.VIEWERS || 50);
const SEGMENT_SECONDS = 2;

const segmentTime = new Trend("segment_fetch_ms", true);
const late = new Rate("late_segments"); // took longer than the segment plays: a stall

export const options = {
  scenarios: {
    viewers: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: "15s", target: VIEWERS },
        { duration: "30s", target: VIEWERS },
        { duration: "5s", target: 0 },
      ],
      gracefulRampDown: "5s",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    late_segments: ["rate<0.01"],
    // A quarter of the segment's playing time leaves room for a slow connection.
    segment_fetch_ms: ["p(95)<500"],
  },
};

function uris(text) {
  return text.split("\n").filter((l) => l.trim() && !l.startsWith("#"));
}

export default function () {
  const master = http.get(`${BASE}/master.m3u8`, { tags: { kind: "playlist" } });
  check(master, { "master playlist": (r) => r.status === 200 });
  const rungs = uris(master.body);
  // Spread viewers over the rungs, as real viewers on different connections are.
  const rung = rungs[(__VU - 1) % rungs.length];
  const dir = rung.split("/")[0];
  const playlist = http.get(`${BASE}/${rung}`, { tags: { kind: "playlist" } });
  check(playlist, { "rung playlist": (r) => r.status === 200 });

  for (const seg of uris(playlist.body)) {
    const res = http.get(`${BASE}/${dir}/${seg}`, { tags: { kind: "segment" } });
    check(res, { "segment": (r) => r.status === 200 && r.body.length > 0 });
    segmentTime.add(res.timings.duration);
    late.add(res.timings.duration > SEGMENT_SECONDS * 1000);
    sleep(Math.max(0, SEGMENT_SECONDS - res.timings.duration / 1000));
  }
}
