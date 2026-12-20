/**
 * The live wallboard (ADR 0117 step 13): complete with scripts off, the old-data state in words after
 * three failed polls (R11), pause, nothing that moves, text size for a 1080p screen. Needs Keycloak and
 * the demo seed like admin-reports.spec.ts.
 */
import { expect, test, type Page } from '@playwright/test';

import { expectNoAxeViolations } from '../helpers';
import { loginAs, requireKeycloak } from '../keycloak';

requireKeycloak();

const GROUP = '/admin/groups/demo/usage';
const BOARD = `${GROUP}?view=wallboard`;
const KIOSK = `${BOARD}&layout=kiosk`;
const LIVE = `${GROUP}/wallboard/live`;

async function openAs(page: Page, path: string): Promise<void> {
  await loginAs(page, 'super', GROUP);
  await page.goto(path);
}

test('the board shows six tiles with an as-of each, and is complete with scripts off', async ({ browser }) => {
  const context = await browser.newContext({ javaScriptEnabled: false });
  const page = await context.newPage();
  await loginAs(page, 'super', GROUP);
  await page.goto(BOARD);

  await expect(page.locator('.wb__tile')).toHaveCount(6);
  await expect(page.locator('.wb__asof')).toHaveCount(6);
  await expect(page.getByRole('link', { name: /Nu verversen|Refresh now/ })).toBeVisible();
  await expect(page.locator('.wb__pause')).toBeHidden();
  await context.close();
});

test('the full screen layout has no menu and no axe violations', async ({ page }) => {
  await openAs(page, KIOSK);

  await expect(page.locator('.admin-nav')).toHaveCount(0);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expectNoAxeViolations(page);
});

test('the figures are 3.4 rem or more and nothing on the board moves', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await openAs(page, KIOSK);

  const size = await page.locator('.wb__n').first().evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
  expect(size).toBeGreaterThanOrEqual(3.4 * 16);
  const moving = await page.locator('.wb__tiles *, .wb__strip *').evaluateAll(
    (els) =>
      els.filter((el) => {
        const style = getComputedStyle(el);
        return style.animationName !== 'none' || style.transitionDuration !== '0s';
      }).length,
  );
  expect(moving).toBe(0);
});

test('three failed polls in a row show the old-data state in words, and a good answer ends it', async ({ page }) => {
  test.setTimeout(120_000);
  let failing = false;
  await page.route(`**${LIVE}*`, (route) => (failing ? route.fulfill({ status: 500, body: '' }) : route.continue()));
  await openAs(page, BOARD);
  const board = page.locator('.wb');
  const seconds = Number(await board.locator('[data-live-fragment]').getAttribute('data-poll-seconds'));
  const stale = page.locator('.wb__banner--stale');
  await expect(stale).toBeHidden();

  failing = true;
  await expect(stale).toBeVisible({ timeout: (3 * seconds + 5) * 1000 });
  await expect(stale).toContainText(/\d{2}:\d{2}:\d{2}/);
  await expect(board).toHaveAttribute('data-stale', '');
  await expect(page.locator('[data-live-announce]')).toContainText(/oud sinds|old since/);

  failing = false;
  await expect(stale).toBeHidden({ timeout: (seconds + 5) * 1000 });
  await expect(board).not.toHaveAttribute('data-stale', '');
});

test('pausing stops the asking and says so, resuming asks again', async ({ page }) => {
  let asked = 0;
  await page.route(`**${LIVE}*`, (route) => {
    asked += 1;
    return route.continue();
  });
  await openAs(page, BOARD);
  // The name changes while paused, so the button is found by its class, not by its name.
  const pause = page.locator('.wb__pause');

  await pause.click();
  await expect(pause).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.wb__banner--paused')).toBeVisible();
  const before = asked;
  await page.waitForTimeout(12000);
  expect(asked).toBe(before);

  await pause.click();
  await expect(pause).toHaveAttribute('aria-pressed', 'false');
  await expect.poll(() => asked).toBeGreaterThan(before);
});

test.describe('a display link and its screen (ADR 0117 point 20)', () => {
  const ORG = '/admin/organisations/demo';
  test.describe.configure({ timeout: 150_000 });

  /** Switch the organisation's display links on and make one through the form; returns the page that shows its address. */
  async function makeLink(page: Page): Promise<string> {
    // The organisation's own admin: a superuser follows the platform values, so the form would show
    // the organisation's switch as it was before it was set.
    await loginAs(page, 'orgadmin', `${ORG}/usage`);
    const origin = new URL(page.url()).origin;
    const switched = await page.request.post(`${ORG}/settings/reporting_wallboard_display_links_enabled`, {
      form: { value: 'true' },
      headers: { origin },
      maxRedirects: 0,
    });
    expect(switched.status()).toBe(303);
    // The web process follows a stored value on its next reload of the portal values, not at once.
    await expect(async () => {
      await page.goto(`${ORG}/usage?view=wallboard`);
      await expect(page.locator('#link-name')).toBeVisible({ timeout: 1_000 });
    }).toPass({ timeout: 90_000, intervals: [3_000] });
    await page.locator('#link-name').fill('e2e screen');
    await page.getByRole('button', { name: /Link maken|Make link/ }).click();
    return page.locator('#display-link').inputValue();
  }

  test('the copy button appears with the script, says what happened, and the address stays a field', async ({
    browser,
    browserName,
  }) => {
    // Only Chromium takes the clipboard permissions by name; the others say 'copied' or, when they
    // refuse the write, 'selected': both are the island's two honest answers.
    const chromium = browserName === 'chromium';
    const context = await browser.newContext(chromium ? { permissions: ['clipboard-read', 'clipboard-write'] } : {});
    const page = await context.newPage();
    const address = await makeLink(page);
    expect(address).toContain('/display/start/');

    const button = page.locator('[data-copy-button]');
    await expect(button).toBeVisible();
    await button.focus();
    await page.keyboard.press('Enter');
    await expect(page.locator('[data-copy-status]')).toHaveText(
      chromium ? /gekopieerd|copied/i : /gekopieerd|copied|geselecteerd|selected/i,
    );
    if (chromium) expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(address);
    await expectNoAxeViolations(page);
    await context.close();
  });

  test('with scripts off the address is a field and the copy button stays hidden', async ({ browser }) => {
    const context = await browser.newContext({ javaScriptEnabled: false });
    const page = await context.newPage();
    const address = await makeLink(page);
    expect(address).toContain('/display/start/');

    await expect(page.locator('#display-link')).toBeVisible();
    await expect(page.locator('[data-copy-button]')).toBeHidden();
    await context.close();
  });

  test('the screen of a display link has no axe violations and no menu', async ({ browser }) => {
    const admin = await browser.newContext();
    const address = await makeLink(await admin.newPage());

    const screen = await browser.newContext();
    const page = await screen.newPage();
    // The address is built on the public address of the installation; the stack under test is the one at hand.
    await page.goto(new URL(address).pathname);
    await expect(page).toHaveURL(/\/display$/);
    await expect(page.locator('.admin-nav')).toHaveCount(0);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await expectNoAxeViolations(page);
    await screen.close();
    await admin.close();
  });
});
