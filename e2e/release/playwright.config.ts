/**
 * The release scenarios (ADR 0147): a participant and a staff member played by the machine on a
 * real installation, the `regressie` organisation of the test cluster. Not part of `npm test`
 * (whose config reads `tests/` only): `npm run release` runs it, the cluster's Job does that after
 * cloning the commit the installation runs (deploy/kubernetes/transip-test/release-scenarios.sh).
 * What it reads from the environment is in env.ts and docs/release-scenarios.md.
 *
 * Evidence holds no booking-link token, no password and no participant value (CLAUDE.md, Privacy
 * rules): no trace, no video and no automatic screenshot, which would show them unmasked; each
 * step attaches its own masked screenshot (fixtures.ts), and scrub.mjs rewrites what the runner
 * itself writes on a failure before any report is built.
 */
import { defineConfig, devices } from '@playwright/test';

import { commitUnderTest, runId, versionUnderTest } from './env';

// One id for the whole run: workers start after the config and inherit it.
process.env.RELEASE_RUN_ID = runId();
const results = process.env.RELEASE_RESULTS_DIR ?? 'release/allure-results';

export default defineConfig({
  testDir: './tests',
  forbidOnly: true,
  retries: 0,
  // One at a time: A1, A2 and A5 book the first free time of the same service and count the
  // agenda's rows at that time, so two at once would see each other's appointments.
  workers: 1,
  timeout: 5 * 60_000,
  expect: { timeout: 20_000 },
  outputDir: 'test-results',
  reporter: [
    ['list'],
    ['html', { open: 'never', outputFolder: 'playwright-report' }],
    [
      'allure-playwright',
      {
        resultsDir: results,
        // Playwright's own steps name the addresses they open; only our test.step titles go in.
        detail: false,
        suiteTitle: false,
        globalLabels: [{ name: 'version', value: versionUnderTest() }],
        environmentInfo: {
          version: versionUnderTest(),
          commit: commitUnderTest(),
          run: process.env.RELEASE_RUN_ID,
        },
        categories: [
          {
            name: 'Installation not reachable (network or cluster)',
            messageRegex: '.*(net::ERR_|ECONNREFUSED|ENOTFOUND|EAI_AGAIN|socket hang up).*',
            matchedStatuses: ['broken', 'failed'],
          },
          { name: 'Product failure', matchedStatuses: ['failed'] },
        ],
      },
    ],
  ],
  use: {
    baseURL: process.env.RELEASE_BASE_URL,
    locale: 'nl-NL',
    timezoneId: 'Europe/Amsterdam',
    trace: 'off',
    video: 'off',
    screenshot: 'off',
    actionTimeout: 20_000,
    navigationTimeout: 45_000,
  },
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        // Chrome for Testing in its new headless mode (`chromium`), not the headless shell: the
        // call page needs a full browser's media stack. PLAYWRIGHT_CHROMIUM_CHANNEL=chrome picks
        // an installed Google Chrome instead.
        channel: process.env.PLAYWRIGHT_CHROMIUM_CHANNEL || 'chromium',
        // The browser's own fake camera and microphone, with the permission prompt answered.
        launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
      },
    },
  ],
});
