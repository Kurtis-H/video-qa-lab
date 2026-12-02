import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "tests",
  timeout: 90_000,
  retries: 0,
  workers: 1, // network throttling is per page, but CPU contention skews startup times
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: "http://127.0.0.1:8600",
    // Playwright's own Chromium can't decode H.264 or AAC; real Chrome can.
    channel: "chrome",
    launchOptions: { args: ["--autoplay-policy=no-user-gesture-required"] },
    trace: "retain-on-failure",
  },
  webServer: {
    command: "node player/serve.mjs",
    url: "http://127.0.0.1:8600/index.html",
    reuseExistingServer: !process.env.CI,
  },
});
