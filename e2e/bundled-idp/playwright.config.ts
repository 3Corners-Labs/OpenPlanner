/**
 * The first login to the bundled identity provider (ADR 0090 step 3, ADR 0095 step 5). Not part of
 * `npm test`: it needs the stack of scripts/run-bundled-idp-stack.sh, whose realm is rendered from
 * deploy/keycloak/realm.template.json, not the development realm the other specs use. Run with
 * `npm run bundled-idp` (see the spec for the variables).
 */
import { defineConfig, devices } from '@playwright/test';

// The address the stack's Keycloak is reached on (../keycloak.ts reads it); the stack script's default.
process.env.KEYCLOAK_URL ??= 'http://127.0.0.1:18081';

export default defineConfig({
  testDir: '.',
  testMatch: 'bundled-idp.spec.ts',
  forbidOnly: !!process.env.CI,
  retries: 0,
  // One account, one authenticator: the steps of the spec build on each other.
  workers: 1,
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  use: {
    baseURL: process.env.BASE_URL ?? 'http://127.0.0.1:18000',
    // No trace: it records what is typed, and CI uploads test-results/ on a failure, which would
    // carry the first password, the new one and the authenticator's secret of this stack.
    trace: 'off',
    screenshot: 'only-on-failure',
    locale: 'nl-NL',
  },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'], channel: process.env.PLAYWRIGHT_CHROMIUM_CHANNEL } },
  ],
});
