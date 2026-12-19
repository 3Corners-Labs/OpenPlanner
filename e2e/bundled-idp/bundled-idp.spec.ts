/**
 * The first login to the bundled identity provider, the way its owner does it (ADR 0090 point 2
 * and 3, ADR 0095 step 5): the realm is the one an installation gets, rendered from
 * deploy/keycloak/realm.template.json with generated secrets by scripts/run-bundled-idp-stack.sh.
 * `super` opens the portal with the first password from `secrets/keycloak.env`, must choose a new
 * one and register an authenticator app, lands in the portal as the superuser with the second
 * factor the portal requires (ADR 0100), logs out, and logs in again with the new password and a
 * one-time code.
 *
 * Variable: BUNDLED_IDP_E2E_DIR, the work directory the script printed; the config reads the
 * stack's two addresses from the file the realm was rendered with. A failed fill may still print
 * a value in Playwright's log: the stack is a throwaway one. Nothing here prints one itself.
 */
import { createHmac, randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { expect, type Page, test } from '@playwright/test';

import { adminMenu, KEYCLOAK_URL, logout } from '../keycloak';

const WORK_DIR = process.env.BUNDLED_IDP_E2E_DIR;
const PERIOD_SECONDS = 30;

test.describe.configure({ mode: 'serial' });
test.skip(!WORK_DIR, 'BUNDLED_IDP_E2E_DIR names the work directory of scripts/run-bundled-idp-stack.sh');

/** The first password of `super`, as the render script wrote it. */
function firstPassword(): string {
  const file = readFileSync(join(WORK_DIR ?? '', 'secrets', 'keycloak.env'), 'utf8');
  const line = file.split('\n').find((entry) => entry.startsWith('KC_SUPER_PASSWORD='));
  if (!line) throw new Error('secrets/keycloak.env holds no KC_SUPER_PASSWORD');
  return line.slice('KC_SUPER_PASSWORD='.length);
}

/** Decode the base32 secret Keycloak shows when the authenticator cannot scan its code (RFC 4648). */
function base32Decode(text: string): Buffer {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  const bytes: number[] = [];
  let bits = 0;
  let value = 0;
  for (const character of text.replace(/[\s=]/g, '').toUpperCase()) {
    value = (value << 5) | alphabet.indexOf(character);
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      bytes.push((value >> bits) & 0xff);
    }
  }
  return Buffer.from(bytes);
}

/**
 * The one-time code of `secret` (RFC 6238: SHA-1, 6 digits, 30 seconds, the realm's policy) for
 * the period `offset` periods from now. A code Keycloak has accepted is spent (RFC 6238 §5.2),
 * so the second login asks for the next period, which the realm's look-ahead window accepts.
 */
function oneTimeCode(secret: Buffer, offset = 0): string {
  const counter = Math.floor(Date.now() / 1000 / PERIOD_SECONDS) + offset;
  const message = Buffer.alloc(8);
  message.writeBigUInt64BE(BigInt(counter));
  const digest = createHmac('sha1', secret).update(message).digest();
  const start = digest[digest.length - 1] & 0x0f;
  const number = digest.readUInt32BE(start) & 0x7fffffff;
  return String(number % 1_000_000).padStart(6, '0');
}

/** Open the portal and sign in at Keycloak as `super` with `password`; stops at the next page. */
async function signIn(page: Page, password: string): Promise<void> {
  await page.goto('/admin/');
  await expect(page).toHaveURL(new RegExp(`^${KEYCLOAK_URL}/`));
  await page.locator('#username').fill('super');
  await page.locator('#password').fill(password);
  await page.locator('#password').press('Enter');
}

const chosenPassword = `Op-${randomBytes(12).toString('hex')}`;
let authenticatorSecret: Buffer;

/**
 * Complete the two required actions of `super`, a new password and an authenticator, in whichever
 * order Keycloak asks for them, and keep the authenticator's secret for the second login.
 */
async function completeRequiredActions(page: Page): Promise<void> {
  const newPassword = page.locator('#password-new');
  const code = page.locator('#totp');
  for (let step = 0; step < 2; step += 1) {
    await expect(newPassword.or(code)).toBeVisible();
    if (await newPassword.isVisible()) {
      await newPassword.fill(chosenPassword);
      await page.locator('#password-confirm').fill(chosenPassword);
      await page.locator('#password-confirm').press('Enter');
      await expect(newPassword).toBeHidden();
    } else {
      await page.locator('#mode-manual').click();
      const shown = await page.locator('#kc-totp-secret-key').innerText();
      authenticatorSecret = base32Decode(shown);
      expect(authenticatorSecret.length).toBeGreaterThanOrEqual(16);
      await code.fill(oneTimeCode(authenticatorSecret));
      await page.locator('#saveTOTPBtn').click();
      await expect(code).toBeHidden();
    }
  }
}

test('super changes the first password and registers an authenticator at the first login', async ({ page }) => {
  await signIn(page, firstPassword());

  // The two required actions of the realm, in the order Keycloak shows them (it orders them by
  // its own priority, the authenticator before the password): each page is recognised by its form.
  await completeRequiredActions(page);

  // The portal accepts the login: its token carries the second factor (ADMIN_MFA_REQUIRED) and
  // the superuser's role, so the menu and the page of the person's own rights are there.
  await page.waitForURL((url) => url.pathname.startsWith('/admin') && url.origin !== KEYCLOAK_URL);
  await expect(adminMenu(page)).toBeVisible();
  await adminMenu(page).getByRole('link', { name: 'Mijn rechten' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Mijn rechten');

  await logout(page);
});

// Every test has a browser of its own, so this one starts without the first test's cookies.
test('the first password is spent: the new password and a one-time code open the portal', async ({ page }) => {
  await signIn(page, firstPassword());
  // Refused: the form is shown again and the portal is not reached.
  await expect(page.locator('#password')).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`^${KEYCLOAK_URL}/`));

  await signIn(page, chosenPassword);
  await page.locator('#otp').fill(oneTimeCode(authenticatorSecret, 1));
  await page.locator('#otp').press('Enter');
  await page.waitForURL((url) => url.pathname.startsWith('/admin') && url.origin !== KEYCLOAK_URL);
  await expect(adminMenu(page)).toBeVisible();
});
