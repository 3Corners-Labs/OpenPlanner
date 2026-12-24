/**
 * Shared steps of the website's specs (tests/site.spec.ts, tests/site-trust.spec.ts): the guard on the
 * build, the fixed answer for GitHub, opening a page and axe on a page at rest. Apart from site.ts, which
 * scripts/lighthouse.mjs imports and which must not pull in Playwright's test runner.
 */
import { expect, test, type Page } from '@playwright/test';

import { expectNoAxeViolations } from './helpers';
import { SITE_URL, siteBuilt, type SitePage } from './site';

export const GITHUB_API = 'https://api.github.com';

/**
 * Skip every test of the file without a build on a developer's machine; fail in CI (CI=true), never a
 * silent pass. Call it once at the top of a spec.
 */
export function requireSiteBuild(): void {
  test.beforeAll(() => {
    if (!siteBuilt()) {
      if (process.env.CI) throw new Error('site/dist is missing: build the site first');
      test.skip(true, 'site/dist is missing: see the header of tests/site.spec.ts');
    }
  });
}

/**
 * Answer GitHub in place of the network for every test of the file: the page asks GitHub in the
 * visitor's browser (ADR 0110), the run must not depend on it. `answer` gives the body per request URL.
 */
export function stubGitHub(answer: (url: string) => unknown): void {
  test.beforeEach(async ({ page }) => {
    await page.route(`${GITHUB_API}/**`, (route) =>
      route.fulfill({
        contentType: 'application/json',
        headers: { 'access-control-allow-origin': '*' },
        body: JSON.stringify(answer(route.request().url())),
      }),
    );
  });
}

/** Open the page and wait until its script has run (it marks the document `is-js`). */
export async function open(page: Page, site: SitePage): Promise<void> {
  await page.goto(`${SITE_URL}${site.path}`, { waitUntil: 'networkidle' });
  await expect(page.locator('html.is-js')).toHaveCount(1);
}

/**
 * axe on the page in its final state. The page reveals sections as they scroll into view and fades the
 * confirmation's list in, and a scan in the middle of an animation reads a colour that is only on its way
 * (a dark band half transparent over a light page). Under `prefers-reduced-motion` the page has no animation
 * and shows every section as it ends up (`site.css`), so the scan runs there and the setting is put back.
 * The animated states are not skipped: the same colours are what the animation ends on.
 */
export async function expectNoAxeViolationsAtRest(page: Page): Promise<void> {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  try {
    await expectNoAxeViolations(page);
  } finally {
    await page.emulateMedia({ reducedMotion: null });
  }
}
