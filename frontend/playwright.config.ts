import { defineConfig } from "@playwright/test"

export default defineConfig({
  testDir: "./e2e",
  reporter: [["list"], ["html", { outputFolder: "playwright-report" }]],
  // Every spec shares one backend and one SQLite database, and bookings
  // consume owner-wide availability. Parallel workers would race for the
  // same wall-clock slots, so tests must run sequentially.
  workers: 1,
  use: {
    baseURL: "http://127.0.0.1:5173",
    browserName: "chromium",
    // PR E2E artifacts include successful traces as well as failure traces.
    trace: process.env.GITHUB_EVENT_NAME === "pull_request" ? "on" : "retain-on-failure",
  },
  webServer: [
    {
      command: "bash e2e/start-backend.sh",
      url: "http://127.0.0.1:5000/api/health",
      reuseExistingServer: true,
      timeout: 120_000,
    },
    {
      command: "pnpm dev",
      url: "http://127.0.0.1:5173",
      reuseExistingServer: true,
    },
  ],
})
