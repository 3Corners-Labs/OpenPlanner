/**
 * Playwright configuration. The app under test is started outside Playwright (CI starts the
 * container; locally `docker compose up`), and its address is passed in BASE_URL.
 * Set PLAYWRIGHT_CHROMIUM_CHANNEL=chrome to use an installed Google Chrome instead of the
 * downloaded Chromium (useful where the browser download is blocked).
 */
import { defineConfig, devices } from '@playwright/test';

import { SITE_URL } from './site';

export default defineConfig({
  testDir: './tests',
  // ADR 0121 gate item G06: the immediate request pages need a request and a claim first.
  globalSetup: './requests.ts',
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  use: {
    baseURL: process.env.BASE_URL ?? 'http://127.0.0.1:8000',
    trace: 'retain-on-failure',
    // Dutch browser by default; specs that test detection override it.
    locale: 'nl-NL',
  },
  webServer: [
    {
      command: 'node host/serve.mjs',
      url: process.env.WIDGET_HOST_URL ?? 'http://localhost:8001/',
      reuseExistingServer: true,
    },
    {
      // ADR 0087 step 2: the public website's build (site/dist), for tests/site.spec.ts.
      command: 'node host/serve-site.mjs',
      // /__up answers 200 even without a build, so the start never depends on it; the spec says so.
      url: `${SITE_URL}/__up`,
      reuseExistingServer: true,
    },
  ],
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        channel: process.env.PLAYWRIGHT_CHROMIUM_CHANNEL,
        // The browser's own fake camera and microphone, with the permission prompt answered: the call
        // page's device check (tests/call-page-device-check.spec.ts) needs devices; no other spec asks.
        launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
      },
    },
    { name: 'firefox', use: { ...devices['Desktop Firefox'] } },
    { name: 'webkit', use: { ...devices['Desktop Safari'] } },
  ],
});
