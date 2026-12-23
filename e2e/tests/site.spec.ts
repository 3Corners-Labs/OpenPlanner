/**
 * The public website, openplanner.nl (ADR 0087 point 11, step 2): the build of `site/`, served from
 * `site/dist/` by host/serve-site.mjs, held to the same bar as the product, in both locales:
 * axe-core with zero violations of WCAG 2.2 AA (at rest, with the live release list filled in and
 * with the booking demo open at its last step), the page worked with the keyboard alone (the skip
 * link, the demo from the first day to the confirmation, the tour's controls), reduced motion
 * honoured (2.2.2, 2.3.1), content that reflows at 320 px (1.4.10), and the privacy rules of point 3:
 * no cookie, no storage, and no request to an origin other than the page's own and GitHub's public
 * release list (ADR 0110). The release notes pages (ADR 0144) are held to the same bar with their own
 * tests: the versions published after the build are added from GitHub's answer, as text. Lighthouse reads the same pages in scripts/lighthouse.mjs.
 *
 * GitHub is answered by the test, never reached: the live release list is filled from a fixed answer,
 * so the run does not depend on the network or on GitHub's anonymous rate limit.
 *
 * The build must exist, made with the fixed release list of `e2e/site-releases.json` so that the live
 * list has something to replace:
 *   python -m scripts.build_site --out site/dist --releases e2e/site-releases.json --commit local
 * (the CI step before this one does the same). On a developer's machine without a build the tests
 * skip; in CI (CI=true) a missing build fails them.
 */
import { expect, test, type Page } from '@playwright/test';

import { expectNoAxeViolations, tabTo } from '../helpers';
import { SITE_NOTES_PAGES, SITE_PAGES, SITE_URL, siteBuilt, type SitePage } from '../site';

const GITHUB_API = 'https://api.github.com';

/**
 * What GitHub's release list answers: one stable release and a newer candidate. Deliberately not the
 * baked list of e2e/site-releases.json (other tags, other dates): the test must see the live list replace it.
 */
const RELEASES = [
  {
    tag_name: 'v9.1.0-rc.3',
    html_url: 'https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v9.1.0-rc.3',
    published_at: '2030-02-02T10:00:00Z',
    prerelease: true,
    draft: false,
    // ADR 0144: a release's text opens with its notes as data (app.domain.release_notes, `announcement`).
    // The second note has a kind the page does not know and must be left out; the first carries markup
    // that must arrive as text.
    body:
      '<!-- openplanner-release-notes/1 {"notes":[' +
      '{"kind":"fixed","nl":"Een fout met \\u003cb\\u003evet\\u003c/b\\u003e is weg.","en":"A fault with \\u003cb\\u003ebold\\u003c/b\\u003e is gone.","pr":77},' +
      '{"kind":"toString","nl":"Hoort hier niet.","en":"Does not belong here."}' +
      ']} -->\n## Release notes\n\n- **Fixed:** A fault is gone. (#77)\n',
  },
  {
    tag_name: 'v9.0.0',
    html_url: 'https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v9.0.0',
    published_at: '2030-01-01T10:00:00Z',
    prerelease: false,
    draft: false,
  },
  // A release with its notes, and one of its candidates: after the release the notes are with the
  // version itself, so the candidate gets no heading and a link to it goes to the release.
  {
    tag_name: 'v8.9.0',
    html_url: 'https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v8.9.0',
    published_at: '2029-12-01T10:00:00Z',
    prerelease: false,
    draft: false,
    body: '<!-- openplanner-release-notes/1 {"notes":[{"kind":"new","nl":"Iets nieuws.","en":"Something new.","pr":70}]} -->\n',
  },
  {
    tag_name: 'v8.9.0-rc.2',
    html_url: 'https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v8.9.0-rc.2',
    published_at: '2029-11-30T10:00:00Z',
    prerelease: true,
    draft: false,
    body: '<!-- openplanner-release-notes/1 {"notes":[{"kind":"new","nl":"Iets nieuws.","en":"Something new.","pr":70}]} -->\n',
  },
];

// A page of this size under three browsers and axe is slow on a loaded machine; the walks press real keys.
test.describe.configure({ timeout: 120_000 });

test.beforeAll(() => {
  if (!siteBuilt()) {
    if (process.env.CI) throw new Error('site/dist is missing: build the site first');
    test.skip(true, 'site/dist is missing: see the header of this file');
  }
});

test.beforeEach(async ({ page }) => {
  // The page asks GitHub in the visitor's browser (ADR 0110); here the answer is fixed.
  await page.route(`${GITHUB_API}/**`, (route) => {
    const latest = route.request().url().includes('/releases/latest');
    return route.fulfill({
      contentType: 'application/json',
      headers: { 'access-control-allow-origin': '*' },
      body: JSON.stringify(latest ? RELEASES[1] : RELEASES),
    });
  });
});

/** Open the page and wait until its script has run (it marks the document `is-js`). */
async function open(page: Page, site: SitePage): Promise<void> {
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
async function expectNoAxeViolationsAtRest(page: Page): Promise<void> {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  try {
    await expectNoAxeViolations(page);
  } finally {
    await page.emulateMedia({ reducedMotion: null });
  }
}

/** The demo's day buttons that can be chosen (a closed or full day is disabled). */
const freeDay = (page: Page) => page.locator('[data-demo-panel] .demo__day:not([disabled])');

/**
 * Put the keyboard's starting point at the heading of a section, as a visitor who has scrolled
 * there does: Tab then continues from it, so a test does not press Tab through everything before.
 */
async function startAt(page: Page, heading: string): Promise<void> {
  await page.locator(heading).click();
}

/** Walk the booking demo with the keyboard alone, from the first free day to the confirmation. */
async function bookDemoByKeyboard(page: Page): Promise<void> {
  const panel = page.locator('[data-demo-panel]');
  await startAt(page, '#demo-title');
  await tabTo(page, freeDay(page).first());
  await page.keyboard.press('Enter');
  // Every step moves focus to its own heading, so the keyboard user lands where the change is.
  await expect(panel.locator('h3')).toBeFocused();
  await tabTo(page, panel.locator('.demo__slot').first());
  await page.keyboard.press('Enter');
  await expect(panel.locator('h3')).toBeFocused();
  await tabTo(page, page.locator('#demo-first_name'));
  await page.keyboard.type('Sam');
  await page.keyboard.press('Tab');
  await page.keyboard.type('Voorbeeld');
  await page.keyboard.press('Tab');
  await page.keyboard.type('sam@example.org');
  await page.keyboard.press('Enter');
  await expect(panel.locator('.demo__done')).toBeVisible();
  await expect(panel.locator('h3')).toBeFocused();
}

for (const site of SITE_PAGES) {
  test.describe(site.title, () => {
    // The page follows the visitor's colour scheme (`light-dark()`), so both are scanned: a heading that is
    // white on the dark band must not be white on a light section too (ADR 0116 step 9 put one there).
    for (const colorScheme of ['light', 'dark'] as const) {
      test(`axe: zero violations of WCAG 2.2 AA (${colorScheme} colours)`, async ({ page }) => {
        await page.emulateMedia({ colorScheme });
        await open(page, site);
        await expect(page.locator('html')).toHaveAttribute('lang', site.locale);
        await expectNoAxeViolationsAtRest(page);
      });
    }

    test('axe: the release list read live from GitHub, and the demo at its last step', async ({ page }) => {
      await open(page, site);
      // The live list replaced the baked one: the newest candidate and stable release are the answer's.
      const releases = page.locator('[data-releases]');
      await expect(releases.getByRole('link', { name: 'v9.1.0-rc.3' }).first()).toBeVisible();
      await expect(releases.getByRole('link', { name: 'v9.0.0' }).first()).toBeVisible();
      await bookDemoByKeyboard(page);
      await expectNoAxeViolationsAtRest(page);
    });

    test('keyboard: the skip link comes first and the demo books', async ({
      page,
    }) => {
      await open(page, site);
      await page.keyboard.press('Tab');
      const skip = page.locator('a.skip');
      await expect(skip).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page).toHaveURL(/#main$/);
      await bookDemoByKeyboard(page);
      // "Again" starts over from the first step and puts focus on its heading.
      await tabTo(page, page.locator('[data-demo-panel] .btn'));
      await page.keyboard.press('Enter');
      await expect(freeDay(page).first()).toBeVisible();
      await expect(page.locator('[data-demo-panel] h3')).toBeFocused();
    });

    test('keyboard: the tour is stepped and paused with its buttons', async ({ page }) => {
      // A clock that can be moved on, so the wait for the next scene is not real time.
      await page.clock.install();
      await open(page, site);
      await startAt(page, '#tour-title');
      // The tour plays once 40 % of it is in view; it is taller than half a screen, so bring it up.
      // At once: the page scrolls smoothly, and moving the focus next would cut that scroll short.
      await page.locator('[data-tour]').evaluate((el) => el.scrollIntoView({ behavior: 'instant' }));
      const picks = page.locator('[data-tour-go]');
      const second = picks.nth(1);
      await tabTo(page, second);
      await page.keyboard.press('Enter');
      await expect(second).toHaveAttribute('aria-pressed', 'true');
      await expect(picks.first()).toHaveAttribute('aria-pressed', 'false');
      // It plays by itself once in view and says so; one press stops it (WCAG 2.2.2).
      const toggle = page.locator('[data-tour-toggle]');
      await expect(toggle).toBeVisible();
      await expect(toggle).toHaveAttribute('aria-pressed', 'true');
      // While it plays the scene advances every 6 s; without that, "paused" below would prove nothing.
      const scene = () => picks.evaluateAll((els) => els.findIndex((el) => el.getAttribute('aria-pressed') === 'true'));
      const playing = await scene();
      await page.clock.fastForward(7000);
      expect(await scene()).not.toBe(playing);
      await tabTo(page, toggle);
      await page.keyboard.press('Enter');
      await expect(toggle).toHaveAttribute('aria-pressed', 'false');
      // Past the next 6 s a paused tour has not moved.
      const before = await scene();
      await page.clock.fastForward(7000);
      expect(await scene()).toBe(before);
    });

    test('reduced motion: the tour does not play and offers no play control, the video does not autoplay', async ({
      page,
    }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await open(page, site);
      // The tour and its (hidden) control are on the page: absent elements would pass the checks below.
      await expect(page.locator('[data-tour]')).toHaveCount(1);
      await expect(page.locator('[data-tour-toggle]')).toHaveCount(1);
      await expect(page.locator('[data-tour-toggle]')).toBeHidden();
      await expect(page.locator('[data-tour]')).not.toHaveClass(/is-playing/);
      expect(await page.locator('video[autoplay]').count()).toBe(0);
      await expectNoAxeViolationsAtRest(page);
    });

    test('320 px: the content reflows without scrolling sideways (1.4.10)', async ({ page }) => {
      await page.setViewportSize({ width: 320, height: 640 });
      await open(page, site);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow).toBeLessThanOrEqual(0);
      await expectNoAxeViolationsAtRest(page);
    });

    test('privacy: no cookie, no storage, no request beyond the page and GitHub', async ({ page, context }) => {
      const origins = new Set<string>();
      page.on('request', (request) => {
        if (request.url().startsWith('data:')) return;
        origins.add(new URL(request.url()).origin);
      });
      await open(page, site);
      await bookDemoByKeyboard(page);
      expect(await context.cookies()).toEqual([]);
      expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
      expect([...origins].sort()).toEqual([GITHUB_API, new URL(SITE_URL).origin].sort());
    });
  });
}

test('the two pages link to each other', async ({ page }) => {
  await page.goto(`${SITE_URL}/`);
  await page.locator('a.lang').click();
  await expect(page).toHaveURL(`${SITE_URL}/en/`);
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  await page.locator('a.lang').click();
  await expect(page).toHaveURL(`${SITE_URL}/`);
  await expect(page.locator('html')).toHaveAttribute('lang', 'nl');
});

/** The heading of the version that only GitHub's answer knows, on a release notes page. */
const LIVE = 'v9.1.0-rc.3';
const liveEntry = (page: Page) => page.locator(`article[id="${LIVE}"]`);

for (const site of SITE_NOTES_PAGES) {
  test.describe(site.title, () => {
    for (const colorScheme of ['light', 'dark'] as const) {
      test(`axe: zero violations of WCAG 2.2 AA, with a version added from GitHub (${colorScheme} colours)`, async ({
        page,
      }) => {
        await page.emulateMedia({ colorScheme });
        await open(page, site);
        await expect(page.locator('html')).toHaveAttribute('lang', site.locale);
        await expect(liveEntry(page)).toBeVisible();
        await expectNoAxeViolationsAtRest(page);
      });
    }

    test('a version published after the build is added on top, as text and with its own links', async ({ page }) => {
      await open(page, site);
      const entry = liveEntry(page);
      // Newest first: above everything the build knew, in the list and in the contents.
      await expect(page.locator('[data-notes] article').first()).toHaveAttribute('id', LIVE);
      await expect(page.locator('[data-notes-toc] a').first()).toHaveAttribute('href', `#${LIVE}`);
      await expect(entry.getByRole('heading', { level: 2 })).toContainText('9.1.0-rc.3');
      // The note in the page's language; its markup is text, never an element.
      const note = entry.locator('li');
      await expect(note).toHaveCount(1);
      await expect(note).toContainText(site.locale === 'nl' ? 'Een fout met <b>vet</b> is weg.' : 'A fault with <b>bold</b> is gone.');
      await expect(entry.locator('b')).toHaveCount(0);
      // The links are the page's own: the release by its tag, the pull request by its number.
      await expect(entry.locator('.entry__meta a')).toHaveAttribute(
        'href',
        'https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v9.1.0-rc.3',
      );
      await expect(entry.locator('.entry__pr')).toHaveAttribute('href', 'https://github.com/3Corners-Labs/OpenPlanner/pull/77');
      // What the build listed as merged but in no candidate yet is in the newer version by now,
      // so it is not shown a second time as waiting.
      await expect(page.locator('[data-notes] #unreleased')).toHaveCount(0);
      await expect(page.locator('[data-notes-toc] a[href="#unreleased"]')).toHaveCount(0);
      // A release without the block (v9.0.0 in the answer) adds nothing.
      await expect(page.locator('article[id="v9.0.0"]')).toHaveCount(0);
    });

    test('a link to a version that was added just now lands on it', async ({ page }) => {
      await page.goto(`${SITE_URL}${site.path}#${LIVE}`, { waitUntil: 'networkidle' });
      await expect(liveEntry(page)).toBeInViewport();
    });

    test('a candidate of a released version has no heading, and a link to it lands on the release', async ({ page }) => {
      await page.goto(`${SITE_URL}${site.path}#v8.9.0-rc.2`, { waitUntil: 'networkidle' });
      await expect(page.locator('article[id="v8.9.0-rc.2"]')).toHaveCount(0);
      await expect(page.locator('[data-notes-toc] a[href="#v8.9.0-rc.2"]')).toHaveCount(0);
      const release = page.locator('article[id="v8.9.0"]');
      await expect(release.locator('li')).toContainText(site.locale === 'nl' ? 'Iets nieuws.' : 'Something new.');
      await expect(release).toBeInViewport();
    });

    test('keyboard: the skip link comes first, the list of versions leads to a version', async ({ page }) => {
      await open(page, site);
      await page.keyboard.press('Tab');
      await expect(page.locator('a.skip')).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page).toHaveURL(/#main$/);
      const first = page.locator('[data-notes-toc] a').first();
      await tabTo(page, first);
      await page.keyboard.press('Enter');
      await expect(page).toHaveURL(new RegExp(`#${LIVE.replaceAll('.', '\\.')}$`));
      await expect(liveEntry(page)).toBeInViewport();
    });

    test('320 px: the content reflows without scrolling sideways (1.4.10)', async ({ page }) => {
      await page.setViewportSize({ width: 320, height: 640 });
      await open(page, site);
      await expect(liveEntry(page)).toBeVisible();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow).toBeLessThanOrEqual(0);
      await expectNoAxeViolationsAtRest(page);
    });

    test('privacy: no cookie, no storage, no request beyond the page and GitHub', async ({ page, context }) => {
      const origins = new Set<string>();
      page.on('request', (request) => {
        if (request.url().startsWith('data:')) return;
        origins.add(new URL(request.url()).origin);
      });
      await open(page, site);
      await expect(liveEntry(page)).toBeVisible();
      expect(await context.cookies()).toEqual([]);
      expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
      expect([...origins].sort()).toEqual([GITHUB_API, new URL(SITE_URL).origin].sort());
    });
  });
}

test('the release notes pages link to each other and keep the version', async ({ page }) => {
  await page.goto(`${SITE_URL}/release-notes/#${LIVE}`, { waitUntil: 'networkidle' });
  await page.locator('a.lang').click();
  await expect(page).toHaveURL(`${SITE_URL}/en/release-notes/#${LIVE}`);
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  await expect(liveEntry(page)).toBeInViewport();
  await page.locator('a.lang').click();
  await expect(page).toHaveURL(`${SITE_URL}/release-notes/#${LIVE}`);
  await expect(page.locator('html')).toHaveAttribute('lang', 'nl');
});

test('the main page leads to the release notes', async ({ page }) => {
  await page.goto(`${SITE_URL}/`);
  await page.locator('#releases-title').scrollIntoViewIfNeeded();
  await page.locator('a[href="/release-notes/"]').first().click();
  await expect(page).toHaveURL(`${SITE_URL}/release-notes/`);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
});
