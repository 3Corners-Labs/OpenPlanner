/**
 * The trust page of openplanner.nl (ADR 0087 point 12), in both locales, held to the same bar as the
 * other pages of the site (tests/site.spec.ts): axe-core with zero violations in light and dark
 * colours, the skip link and the list of topics worked with the keyboard alone, content that reflows
 * at 320 px (1.4.10), and the privacy rules of point 3: no cookie, no storage, no request to another
 * origin. The page has no script of its own; it loads the site's script like every page.
 *
 * GitHub is answered by the test, never reached, as in tests/site.spec.ts. The build must exist; see
 * the header of that file.
 */
import { expect, test } from '@playwright/test';

import { tabTo } from '../helpers';
import { SITE_PAGES, SITE_TRUST_PAGES, SITE_URL } from '../site';
import { expectNoAxeViolationsAtRest, open, requireSiteBuild, stubGitHub } from '../site-steps';

requireSiteBuild();
// The page asks GitHub nothing; the answer is there so that a request would be seen, not sent.
stubGitHub(() => []);

for (const site of SITE_TRUST_PAGES) {
  test.describe(site.title, () => {
    for (const colorScheme of ['light', 'dark'] as const) {
      test(`axe: zero violations of WCAG 2.2 AA (${colorScheme} colours)`, async ({ page }) => {
        await page.emulateMedia({ colorScheme });
        await open(page, site);
        await expect(page.locator('html')).toHaveAttribute('lang', site.locale);
        await expectNoAxeViolationsAtRest(page);
      });
    }

    test('every topic says what is built, how it is tested and what is not done yet', async ({ page }) => {
      await open(page, site);
      const topics = page.locator('article.topic');
      // One article per entry of the list of topics, the section on checking it yourself included.
      await expect(topics).toHaveCount(await page.locator('.notes__toc a').count());
      for (const topic of await topics.all()) {
        if ((await topic.getAttribute('id')) === 'verify') {
          // Checking it yourself is a list of steps, each with a link to what to check.
          await expect(topic.locator('h3')).toHaveCount(0);
          await expect(topic.locator('ol > li').first()).toBeVisible();
          await expect(topic.locator('ol > li a').first()).toBeVisible();
          continue;
        }
        // The three parts, in this order: built, tested, not done yet.
        const parts = topic.locator('h3');
        await expect(parts).toHaveCount(3);
        await expect(parts.nth(0)).toHaveClass(/topic__part--built/);
        await expect(parts.nth(1)).toHaveClass(/topic__part--tested/);
        await expect(parts.nth(2)).toHaveClass(/topic__part--open/);
        await expect(topic.locator('.topic__sources a').first()).toBeVisible();
      }
    });

    test('keyboard: the skip link comes first, the list of topics leads to a topic', async ({ page }) => {
      // Without the smooth scroll the jump is done at once, so the check below reads where it lands
      // and not a scroll still on its way.
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await open(page, site);
      await page.keyboard.press('Tab');
      await expect(page.locator('a.skip')).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page).toHaveURL(/#main$/);
      const last = page.locator('.notes__toc a').last();
      await tabTo(page, last);
      await page.keyboard.press('Enter');
      await expect(page).toHaveURL(/#verify$/);
      await expect(page.locator('#verify')).toBeInViewport();
    });

    test('320 px: the content reflows without scrolling sideways (1.4.10)', async ({ page }) => {
      await page.setViewportSize({ width: 320, height: 640 });
      await open(page, site);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow).toBeLessThanOrEqual(0);
      await expectNoAxeViolationsAtRest(page);
    });

    test('a phone: the header keeps its button, below the menu, inside the screen', async ({ page }) => {
      await page.setViewportSize({ width: 375, height: 812 });
      await open(page, site);
      const button = page.locator('.top__tools .btn--primary');
      await expect(button).toBeVisible();
      const [nav, box] = [await page.locator('.top__nav').boundingBox(), await button.boundingBox()];
      expect(box && nav && box.y >= nav.y + nav.height - 1 && box.x + box.width <= 375).toBe(true);
    });

    test('privacy: no cookie, no storage, no request beyond the page itself', async ({ page, context }) => {
      const origins = new Set<string>();
      page.on('request', (request) => {
        if (request.url().startsWith('data:')) return;
        origins.add(new URL(request.url()).origin);
      });
      await open(page, site);
      expect(await context.cookies()).toEqual([]);
      expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
      expect([...origins]).toEqual([new URL(SITE_URL).origin]);
    });
  });
}

test('the main page leads to the trust page from its built-and-tested section, in both languages', async ({ page }) => {
  for (const [home, trust] of SITE_PAGES.map((p, i) => [p, SITE_TRUST_PAGES[i]] as const)) {
    await page.goto(`${SITE_URL}${home.path}`);
    await page.locator('#standards a[href="' + trust.path + '"]').first().click();
    await expect(page).toHaveURL(`${SITE_URL}${trust.path}`);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await page.locator('a.lang').click();
    const other = SITE_TRUST_PAGES.find((p) => p.locale !== home.locale)!;
    await expect(page).toHaveURL(`${SITE_URL}${other.path}`);
    await expect(page.locator('html')).toHaveAttribute('lang', other.locale);
  }
});
