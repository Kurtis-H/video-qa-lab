import { expect, type Page } from "@playwright/test";

/** The planted bug to switch on, from PLAYER_BUG (used by scripts/prove-player-bugs.mjs). */
export const BUG = process.env.PLAYER_BUG ?? "";

export type Qoe = {
  startupMs: number | null;
  stalls: number;
  stalledMs: number;
  switches: { at: number; height: number | null }[];
  currentHeight: number | null;
  errors: { type: string; details: string; fatal: boolean }[];
  fatal: string | null;
};

export async function open(page: Page, extra = ""): Promise<void> {
  const bug = BUG ? `&bug=${BUG}` : "";
  await page.goto(`/index.html?autoplay=1${bug}${extra}`);
}

export const qoe = (page: Page): Promise<Qoe> => page.evaluate(() => (window as any).qoe);
export const now = (page: Page): Promise<number> => page.evaluate(() => (document.getElementById("video") as HTMLVideoElement).currentTime);

/** Limit the page's download speed, in kilobits per second (Chrome DevTools Protocol). */
export async function throttle(page: Page, kbps: number | null): Promise<void> {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: kbps === null ? 0 : 40,
    downloadThroughput: kbps === null ? -1 : (kbps * 1000) / 8,
    uploadThroughput: -1,
  });
}

export async function playsUntil(page: Page, seconds: number, timeout = 60_000): Promise<void> {
  await expect.poll(() => now(page), { timeout, message: `playback should reach ${seconds}s` }).toBeGreaterThan(seconds);
}
