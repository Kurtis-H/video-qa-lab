import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { open, playsUntil } from "./player";

/**
 * The player for someone using a keyboard, a screen reader or captions
 * (Round 3 portfolio review, A8).
 */

test("no WCAG 2.1 AA violations, while playing", async ({ page }) => {
  await open(page);
  await playsUntil(page, 2);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((v) => `${v.id}: ${v.help}`)).toEqual([]);
});

test("the video has a name a screen reader can announce", async ({ page }) => {
  await open(page);
  await expect(page.locator("video")).toHaveAccessibleName(/test clip/i);
});

test("a keyboard alone can reach the player and pause and resume it", async ({ page }) => {
  await open(page);
  await playsUntil(page, 2);
  await page.keyboard.press("Tab");
  await expect(page.locator("video")).toBeFocused();
  await page.keyboard.press("Space");
  await expect.poll(() => page.locator("video").evaluate((v: HTMLVideoElement) => v.paused)).toBe(true);
  await page.keyboard.press("Space");
  await expect.poll(() => page.locator("video").evaluate((v: HTMLVideoElement) => v.paused)).toBe(false);
});

test("captions are on from the start, without looking for a setting", async ({ page }) => {
  await open(page);
  await playsUntil(page, 1);
  const modes = await page
    .locator("video")
    .evaluate((v: HTMLVideoElement) => Array.from(v.textTracks).map((t) => `${t.kind}:${t.mode}`));
  expect(modes.some((m) => /^(captions|subtitles):showing$/.test(m)), modes.join(", ")).toBe(true);
});
