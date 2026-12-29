/**
 * Admin steps through the development identity provider (Keycloak, dev/keycloak/): skip or
 * fail when it is not running, log in as a test user, log out with the keyboard.
 */
import { expect, type Page, test } from '@playwright/test';

import { holdCookie, tabTo } from './helpers';
import type { Variant } from './pages';

export const KEYCLOAK_URL = process.env.KEYCLOAK_URL ?? 'http://127.0.0.1:8080';
// Test users exist only in the development realm (dev/keycloak/openplanner-realm.json).
const PASSWORD = process.env.KEYCLOAK_TEST_PASSWORD ?? 'dev-only-password';

export type TestUser = 'super' | 'orgadmin' | 'groupadmin' | 'auditor' | 'agent' | 'outsider' | 'norole';

/** Skip the spec outside CI when Keycloak is not running; in CI that is a failure. */
export function requireKeycloak(): void {
  test.beforeAll(async ({ request }) => {
    const discovery = `${KEYCLOAK_URL}/realms/openplanner/.well-known/openid-configuration`;
    const reachable = await request
      .get(discovery)
      .then((response) => response.ok())
      .catch(() => false);
    if (!reachable && process.env.CI) throw new Error(`Keycloak not reachable at ${discovery}`);
    test.skip(!reachable, 'Keycloak not running; start it with docker compose --profile dev up');
  });
}

/**
 * Whether the login asks for an address first. Without that question the same address shows a
 * page that moves on to the provider by itself, so wait for whichever of the two comes: a look at
 * one moment can fall between the two pages.
 */
export async function asksForAddress(page: Page): Promise<boolean> {
  const asked = page.locator('#identifier').waitFor({ timeout: 10_000 }).then(() => true);
  const left = page
    .waitForURL((url) => url.pathname !== '/admin/login', { timeout: 10_000 })
    .then(() => false);
  // Neither within the time: the rate limiter's refusal page. The caller's next step says so.
  return Promise.any([asked, left]).catch(() => true);
}

/**
 * Answer the e-mail-first question (ADR 0083 point 13) when organisation providers route
 * logins; a platform user name such as `super` goes to the platform provider.
 */
async function passIdentifierPage(page: Page, identifier: string): Promise<void> {
  if (!(await asksForAddress(page))) return;
  // The rate limiter answers this address with a refusal page that has no field: say so at once
  // instead of waiting out the test's time limit.
  await expect(
    page.locator('#identifier'),
    'the login page asks for an address; a refusal page here means the read limit was hit',
  ).toBeVisible({ timeout: 5_000 });
  await page.locator('#identifier').fill(identifier);
  await page.locator('#identifier').press('Enter');
}

/** Open `path`, sign in at Keycloak as `user` and wait until the portal answers. */
export async function loginAs(page: Page, user: TestUser, path = '/admin/'): Promise<void> {
  await page.goto(path);
  await passIdentifierPage(page, user);
  await expect(page).toHaveURL(new RegExp(`^${KEYCLOAK_URL}/`));
  await page.locator('#username').fill(user);
  await page.locator('#password').fill(PASSWORD);
  await page.locator('#password').press('Enter');
  await page.waitForURL((url) => url.pathname.startsWith('/admin'));
}

/**
 * Answer the provider's question for the password before a heavy change (ADR 0162), which it asks
 * although the person is logged in; wait until the portal is back.
 */
export async function loginAgain(page: Page): Promise<void> {
  await expect(page).toHaveURL(new RegExp(`^${KEYCLOAK_URL}/`));
  await page.locator('#password').fill(PASSWORD);
  await page.locator('#password').press('Enter');
  await page.waitForURL((url) => url.pathname.startsWith('/admin'));
}

/**
 * End the admin session after every test of the spec that calls this. A person keeps at most
 * admin_max_sessions_per_person sessions (5 by default) and a new sign-in ends the one idle
 * longest, so a sweep of sign-ins would otherwise end the session of a test still running in
 * another worker. The context's own request API carries the session cookie and, unlike a fetch in
 * the page, is not held by the page's content security policy (no connect-src).
 */
export function endSessionAfterEach(): void {
  test.afterEach(async ({ page }) => {
    await page.request.post('/admin/logout', { maxRedirects: 0 }).catch(() => undefined);
  });
}

/** Open a page of pages.json as its reader sees it: signed in, or with the cookie it needs. */
export async function openVariant(page: Page, variant: Variant): Promise<void> {
  await holdCookie(page, variant, test.info().project.use.baseURL);
  if (variant.user) {
    await loginAs(page, variant.user, variant.path);
    // The sign-in keeps the path and the view query only; open the page as listed.
    if (!page.url().endsWith(variant.path)) await page.goto(variant.path);
    return;
  }
  // networkidle: the widget pages render after their API calls (ADR 0035).
  const response = await page.goto(variant.path, { waitUntil: 'networkidle' });
  // A page behind a cookie (pages.json `cookie`) must be the page itself, not the refusal.
  if (variant.cookie) expect(response?.status()).toBe(200);
}

/**
 * Log out with the keyboard: open the profile menu in the top bar (ADR 0047), press the log-out
 * button, confirm at Keycloak and land on the logged-out page.
 */
export async function logout(page: Page): Promise<void> {
  await tabTo(page, page.locator('details.admin-profile > summary'));
  await page.keyboard.press('Enter');
  await tabTo(page, page.getByRole('button', { name: 'Uitloggen' }));
  await page.keyboard.press('Enter');
  await page.waitForURL(new RegExp(`^${KEYCLOAK_URL}/.*/logout`));
  await page.locator('#kc-logout').click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('U bent uitgelogd');
}

/** The portal's side navigation. */
export function adminMenu(page: Page) {
  return page.getByRole('navigation', { name: 'Beheermenu' });
}

/** Open `path` and expect the portal's refusal page. */
export async function expectForbidden(page: Page, path: string): Promise<void> {
  const response = await page.goto(path);
  expect(response?.status()).toBe(403);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Geen toegang');
}

/**
 * Sign in through the e-mail-first page with `identifier` at the realm the portal routes it to,
 * as `user` with the development password.
 */
export async function loginByAddress(page: Page, identifier: string, user: string): Promise<void> {
  await page.goto('/admin/login');
  // The rate limiter answers this address with a refusal page that has no field: say so at once
  // instead of waiting out the test's time limit.
  await expect(
    page.locator('#identifier'),
    'the login page asks for an address; a refusal page here means the read limit was hit',
  ).toBeVisible({ timeout: 5_000 });
  await page.locator('#identifier').fill(identifier);
  await page.locator('#identifier').press('Enter');
  await expect(page).toHaveURL(new RegExp(`^${KEYCLOAK_URL}/`));
  await page.locator('#username').fill(user);
  await page.locator('#password').fill(PASSWORD);
  await page.locator('#password').press('Enter');
}
