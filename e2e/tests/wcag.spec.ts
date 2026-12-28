/**
 * What axe on a page at rest does not see (ADR 0161), the same on every page of pages.json: a walk
 * with the Tab key over every control in light and dark, the contrast in the appearances a person
 * can choose (dark, more contrast), text spacing and reflow. The checks are in wcag.ts; a new page
 * gets them all by being in pages.json, and a new check runs on every page by being called here.
 *
 * With LOOK=<folder> each page is also saved as a picture in every appearance, for the person or the
 * agent who judges what no test can (the skill accessibility-review, step 2).
 *
 * One locale and one browser: colours, tab order and spacing come from the same template and style
 * sheet in each, and the other specs already open every page in every locale and browser.
 *
 * Admin pages need Keycloak and the demo seed, like admin-shell.spec.ts.
 */
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

import { holdCookie } from '../helpers';
import { loginAs, requireKeycloak } from '../keycloak';
import { adminPageVariants, pageVariants, type Variant } from '../pages';
import { brokenWords, keyboardProblems, missingComponents, reflowProblems, textSpacingProblems } from '../wcag';

requireKeycloak();
test.skip(({ browserName }) => browserName !== 'chromium', 'the same in every browser');

// End the admin session, as in admin-shell.spec.ts: a person keeps a few sessions at most.
test.afterEach(async ({ page }) => {
  await page.request.post('/admin/logout', { maxRedirects: 0 }).catch(() => undefined);
});

/** The elements whose text or icon has too little contrast in the appearance now shown. */
async function contrastProblems(page: Page): Promise<string[]> {
  const { violations } = await new AxeBuilder({ page }).withRules(['color-contrast', 'link-in-text-block']).analyze();
  return violations.flatMap((v) => v.nodes.map((n) => `${v.id}: ${n.target.join(' ')}`));
}

async function open(page: Page, variant: Variant, baseURL?: string): Promise<void> {
  await holdCookie(page, variant, baseURL);
  if (variant.user) {
    await loginAs(page, variant.user, variant.path);
    if (!page.url().endsWith(variant.path)) await page.goto(variant.path);
  } else {
    const response = await page.goto(variant.path, { waitUntil: 'networkidle' });
    if (variant.cookie) expect(response?.status()).toBe(200);
  }
}

/** Save the page as it looks now, when LOOK names a folder. */
async function look(page: Page, variant: Variant, appearance: string): Promise<void> {
  if (!process.env.LOOK) return;
  const name = variant.title.replace(/\W+/g, '-').replace(/^-|-nl-$/g, '');
  await page.screenshot({ path: `${process.env.LOOK}/${name}.${appearance}.png`, fullPage: true });
}

const APPEARANCES = [
  { colorScheme: 'light', contrast: 'more' },
  { colorScheme: 'dark', contrast: 'no-preference' },
  { colorScheme: 'dark', contrast: 'more' },
] as const;

const variants = [
  ...pageVariants(),
  ...adminPageVariants().map((v) => Object.create(v, { title: { value: `admin ${v.title}` } }) as Variant),
].filter((v) => v.title.endsWith('[nl]'));

for (const variant of variants) {
  test(`wcag: ${variant.title}`, async ({ page, baseURL }) => {
    await open(page, variant, baseURL);
    expect(await missingComponents(page)).toEqual([]);
    await look(page, variant, 'light');
    // Only the portal has a dark side; the participant pages are the same in both.
    for (const colorScheme of variant.user ? (['light', 'dark'] as const) : (['light'] as const)) {
      await test.step(`the Tab key reaches every control, in order, and its focus shows (${colorScheme})`, async () => {
        await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
        expect.soft(await keyboardProblems(page)).toEqual([]);
      });
    }
    for (const appearance of APPEARANCES) {
      await test.step(`contrast: ${appearance.colorScheme}, ${appearance.contrast}`, async () => {
        await page.emulateMedia({ ...appearance, reducedMotion: 'reduce' });
        expect.soft(await contrastProblems(page)).toEqual([]);
        await look(page, variant, `${appearance.colorScheme}-${appearance.contrast}`);
      });
    }
    await test.step('no text is cut off at the spacing of 1.4.12', async () => {
      expect.soft(await textSpacingProblems(page)).toEqual([]);
    });
    await test.step('no sideways scroll and no broken words at 320 px', async () => {
      expect.soft(await reflowProblems(page)).toEqual([]);
      expect.soft(await brokenWords(page)).toEqual([]);
      await page.emulateMedia({ colorScheme: 'light', contrast: 'no-preference' });
      await look(page, variant, '320px');
    });
  });
}
