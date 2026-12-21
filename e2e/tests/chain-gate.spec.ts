/**
 * A group whose video chain is down takes no video bookings (ADR 0139 steps 3 and 5): the three
 * states a participant can meet, on the pages of the seeded organisation "Keten-acme"
 * (app/adapters/chain_gate_seed.py, written by `python -m app.cli seed-closures`).
 *
 *   no host          no chain to hold: the page takes bookings as before
 *   failed check     a host and a fresh failed check: the page offers no times and says so
 *   working chain    a host, a passed check, a provider and a worker: the page is bookable
 *
 * Public pages only, so no login. axe (WCAG 2.2 AA) on each, in Dutch and in English.
 */
import { expect, test } from '@playwright/test';

import { expectNoAxeViolations, tabTo } from '../helpers';
import { chainGate } from '../pages';

const REFUSED = { nl: 'Boeken is tijdelijk niet mogelijk', en: 'Booking is temporarily unavailable' };

for (const locale of ['nl', 'en'] as const) {
  test.describe(`chain gate (${locale})`, () => {
    test('a group without a host takes bookings as before', async ({ page }) => {
      await page.goto(`${chainGate().noHost}?lang=${locale}`);
      await expect(page.getByRole('grid')).toBeVisible();
      await expect(page.getByText(REFUSED[locale])).toHaveCount(0);
      await expectNoAxeViolations(page);
    });

    test('a failed check closes the group and says so', async ({ page }) => {
      await page.goto(`${chainGate().failed}?lang=${locale}`);
      await expect(page.getByRole('heading', { level: 1 })).toHaveText(REFUSED[locale]);
      await expect(page.getByRole('grid')).toHaveCount(0);
      await expect(page.getByRole('button', { name: /\d{2}:\d{2}/ })).toHaveCount(0);
      await expectNoAxeViolations(page);
    });

    test('a working chain offers the calendar and lets a time through', async ({ page }) => {
      await page.goto(`${chainGate().working}?lang=${locale}`);
      await expect(page.getByText(REFUSED[locale])).toHaveCount(0);
      const grid = page.getByRole('grid');
      await expect(grid).toBeVisible();
      await expectNoAxeViolations(page);
      // A free day, its times, and a time: the form comes next, not a refusal.
      await tabTo(page, grid.locator('.calendar__day[tabindex="0"]'));
      await page.keyboard.press('Enter');
      await expect(page.locator('#times-heading')).toBeFocused();
      await page.locator('button.time-button').first().click();
      await expect(page.getByLabel(/Voornaam|First name/)).toBeVisible();
      await expectNoAxeViolations(page);
    });
  });
}
