/**
 * The first login to the bundled identity provider (ADR 0090 step 3, ADR 0095 step 5). Not part of
 * `npm test`: it needs the stack of scripts/run-bundled-idp-stack.sh, whose realm is rendered from
 * deploy/keycloak/realm.template.json, not the development realm the other specs use. Run with
 * `npm run bundled-idp` (see the spec for the variables).
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { defineConfig, devices } from '@playwright/test';

/**
 * The addresses of the stack, from the file its realm was rendered with, so that the script's ports
 * are the only place they are chosen: Keycloak's public address (KC_HOSTNAME; ../keycloak.ts reads
 * it as KEYCLOAK_URL) and the portal's (KC_OPENPLANNER_BASE_URL).
 */
function stackAddress(key: string): string | undefined {
  const dir = process.env.BUNDLED_IDP_E2E_DIR;
  if (!dir) return undefined;
  const file = readFileSync(join(dir, 'secrets', 'keycloak.env'), 'utf8');
  return file.split('\n').find((line) => line.startsWith(`${key}=`))?.slice(key.length + 1);
}

process.env.KEYCLOAK_URL = stackAddress('KC_HOSTNAME') ?? process.env.KEYCLOAK_URL;

export default defineConfig({
  testDir: '.',
  testMatch: 'bundled-idp.spec.ts',
  forbidOnly: !!process.env.CI,
  retries: 0,
  // One account, one authenticator: the steps of the spec build on each other.
  workers: 1,
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  use: {
    baseURL: stackAddress('KC_OPENPLANNER_BASE_URL'),
    // No trace and no screenshot: the first would record what is typed and the second may show
    // the authenticator's secret, and CI uploads test-results/ on a failure.
    trace: 'off',
    locale: 'nl-NL',
  },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'], channel: process.env.PLAYWRIGHT_CHROMIUM_CHANNEL } },
  ],
});
