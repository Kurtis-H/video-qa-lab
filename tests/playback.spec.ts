import { expect, test } from "@playwright/test";
import { open, playsUntil, qoe, throttle } from "./player";

// Budgets for a 40 s clip served from localhost. A real service sets these from
// its own data; the point is that each one is a number a test fails on.
const STARTUP_BUDGET_MS = 2500;
const SLOW_LINK_KBPS = 700; // the 240p rung needs about 440, the 720p one about 2,860
const MAX_REBUFFER_RATIO = 0.1;

test("starts within budget and plays without stalling", async ({ page }) => {
  await open(page);
  await playsUntil(page, 4);
  const q = await qoe(page);
  expect(q.startupMs, "time to first frame").not.toBeNull();
  expect(q.startupMs!).toBeLessThan(STARTUP_BUDGET_MS);
  expect(q.stalls).toBe(0);
  expect(q.errors.filter((e) => e.fatal)).toEqual([]);
});

test("climbs to the 720p rung on a fast connection", async ({ page }) => {
  await open(page);
  await expect
    .poll(async () => (await qoe(page)).currentHeight, { timeout: 30_000, message: "should reach 720p" })
    .toBe(720);
});

test("on a slow connection, settles on a rung it can sustain instead of stalling", async ({ page }) => {
  // Slow from the first request. (Slowing it mid-play proves little on a short
  // clip: by then the player has buffered most of it at the top rung.)
  await throttle(page, SLOW_LINK_KBPS);
  await open(page);
  await playsUntil(page, 2, 30_000);
  const watchedFrom = Date.now();
  while (Date.now() - watchedFrom < 20_000) await page.waitForTimeout(1000);
  const q = await qoe(page);
  const ratio = await page.evaluate(() => (window as any).rebufferRatio());
  expect(q.currentHeight, "rung playing on the slow link").toBeLessThan(720);
  expect(ratio, "share of time spent stalled").toBeLessThan(MAX_REBUFFER_RATIO);
});

test("a seek lands where it was asked and playback carries on", async ({ page }) => {
  await open(page);
  await playsUntil(page, 1);
  await page.evaluate(() => (window as any).seekTo(25.5));
  await expect
    .poll(() => page.evaluate(() => (document.getElementById("video") as HTMLVideoElement).seeking), { timeout: 15_000 })
    .toBe(false);
  const landed = await page.evaluate(() => (document.getElementById("video") as HTMLVideoElement).currentTime);
  expect(Math.abs(landed - 25.5), "seek accuracy in seconds").toBeLessThan(0.5);
  await playsUntil(page, 27);
});

test("shows the caption for each beep while it plays", async ({ page }) => {
  await open(page);
  await playsUntil(page, 8.3);
  // Beep 5 is at 8.0 s; its caption runs from 8.1 to 9.5 s.
  const shown = await page.evaluate(() => {
    const video = document.getElementById("video") as HTMLVideoElement;
    return Array.from(video.textTracks)
      .filter((t) => t.mode === "showing")
      .flatMap((t) => Array.from(t.activeCues ?? []).map((c) => (c as VTTCue).text));
  });
  expect(shown).toContain("Beep 5");
});

test("survives a failed segment download", async ({ page }) => {
  let failed = 0;
  // The first request for segment 3 of any rung fails once, like a dropped connection.
  await page.route(/seg_003\.ts$/, async (route) => {
    if (failed === 0) {
      failed += 1;
      await route.abort("connectionreset");
    } else {
      await route.continue();
    }
  });
  await open(page);
  await playsUntil(page, 9);
  const q = await qoe(page);
  expect(failed, "the failure was injected").toBe(1);
  expect(q.fatal, "no fatal error").toBeNull();
});
