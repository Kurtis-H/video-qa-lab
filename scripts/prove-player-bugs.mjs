// Prove every planted player bug is real and caught.
//
// For each bug, run the test meant to catch it twice: without the bug it must
// pass, with it (PLAYER_BUG=<name>) it must fail. A test that passes either way
// isn't testing anything, so this exits non-zero if any bug goes uncaught.
import { spawnSync } from "node:child_process";

const BUGS = {
  "pinned-rung": "settles on a rung it can sustain",
  "no-captions": "shows the caption for each beep",
  "seek-snaps": "a seek lands where it was asked",
  "no-retry": "survives a failed segment download",
  "no-name": "the video has a name a screen reader can announce",
  "keyboard-trap": "a keyboard alone can reach the player",
};

function run(title, bug) {
  const env = { ...process.env, PLAYER_BUG: bug };
  const res = spawnSync("npx", ["playwright", "test", "-g", title, "--reporter=dot"], { env, encoding: "utf8" });
  return res.status === 0;
}

let uncaught = 0;
const rows = [];
for (const [bug, title] of Object.entries(BUGS)) {
  const clean = run(title, "");
  const buggy = run(title, bug);
  const ok = clean && !buggy;
  if (!ok) uncaught += 1;
  rows.push(`| ${bug} | ${title} | ${clean ? "pass" : "FAIL"} | ${buggy ? "pass (missed)" : "fail (caught)"} |`);
  console.log(`${ok ? "caught " : "MISSED "} ${bug}`);
}
const table = ["| Planted bug | Test | Without the bug | With the bug |", "|---|---|---|---|", ...rows].join("\n");
console.log("\n" + table);
if (process.env.GITHUB_STEP_SUMMARY) {
  const { appendFileSync } = await import("node:fs");
  appendFileSync(process.env.GITHUB_STEP_SUMMARY, `## Planted player bugs\n\n${table}\n`);
}
process.exit(uncaught ? 1 : 0);
