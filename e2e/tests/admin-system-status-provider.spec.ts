/**
 * System status names the platform's identity provider and points the superuser to the
 * runbook for the admin console, which is not published (ADR 0095 point 6, ADR 0126).
 *
 * Needs the development realm `openplanner`, whose realm path is the bundled provider's
 * (the CI e2e stack). The organisation admin does not get the hint: it is the superuser's.
 */
import { expect, test } from '@playwright/test';

import { expectNoAxeViolations } from '../helpers';
import { loginAs, requireKeycloak } from '../keycloak';

requireKeycloak();

test('the superuser reads whose identity provider signs staff in, and where the console is', async ({
  page,
}) => {
  await loginAs(page, 'super', '/admin/settings');

  await expect(page.getByRole('heading', { name: 'Identiteitsprovider van het platform' })).toBeVisible();
  await expect(page.getByText('De meegeleverde identiteitsprovider (Keycloak)')).toBeVisible();
  await expect(page.getByText('De beheerconsole van de provider is niet openbaar')).toBeVisible();
  // The console is on the host's loopback: the page links to no console address.
  await expect(page.locator('a[href*="/idp/admin"]')).toHaveCount(0);
  await expectNoAxeViolations(page);
});
