/**
 * The standard check of every page (ADR 0161), the same for each page of pages.json: accessibility
 * beyond what axe sees on a page at rest, layout, form, text and content. The checks themselves are
 * in page-checks.ts and layout.mjs; a new page gets them all by being in pages.json, and a new check
 * runs on every page by being called here.
 *
 * With LOOK=<folder> each page is also saved as a picture in every appearance, for the person or the
 * agent who judges what no test can (the skill page-review).
 *
 * Layout, text and content are checked in every locale, because a longer word or a missing
 * translation shows in one only. Colours, tab order and spacing come from the same template and
 * style sheet in each, so those run in Dutch. One browser: the other specs open every page in all.
 *
 * Admin pages need Keycloak and the demo seed, like admin-shell.spec.ts.
 */
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

import { openVariant, requireKeycloak } from '../keycloak';
import { contentProblems, cutTables, layoutProblems, textProblems } from '../layout.mjs';
import { keyboardProblems, textSpacingProblems } from '../page-checks';
import { allVariants, type Variant } from '../pages';

requireKeycloak();
test.skip(({ browserName }) => browserName !== 'chromium', 'the same in every browser');

// One page gets every check in turn, and its links are asked for: more than one ordinary test.
test.describe.configure({ timeout: 120_000 });

// End the admin session, as in admin-shell.spec.ts: a person keeps a few sessions at most.
test.afterEach(async ({ page }) => {
  await page.request.post('/admin/logout', { maxRedirects: 0 }).catch(() => undefined);
});

/** The elements whose text or icon has too little contrast in the appearance now shown. */
async function contrastProblems(page: Page): Promise<string[]> {
  const { violations } = await new AxeBuilder({ page }).withRules(['color-contrast', 'link-in-text-block']).analyze();
  return violations.flatMap((v) => v.nodes.map((n) => `${v.id}: ${n.target.join(' ')}`));
}

/** Save the page as it looks now, when LOOK names a folder. */
async function look(page: Page, variant: Variant, appearance: string): Promise<void> {
  if (!process.env.LOOK) return;
  const name = variant.title.replace(/\W+/g, '-').replace(/^-|-$/g, '');
  await page.screenshot({ path: `${process.env.LOOK}/${name}.${appearance}.png`, fullPage: true });
}

const APPEARANCES = [
  { colorScheme: 'light', contrast: 'more' },
  { colorScheme: 'dark', contrast: 'no-preference' },
  { colorScheme: 'dark', contrast: 'more' },
] as const;

for (const variant of allVariants()) {
  test(`page: ${variant.title}`, async ({ page }) => {
    await openVariant(page, variant);
    await look(page, variant, 'light');
    await test.step('content', async () => {
      expect.soft(await contentProblems(page, { as: variant.user })).toEqual([]);
    });
    await test.step('text', async () => {
      expect.soft(await textProblems(page)).toEqual([]);
    });
    await test.step('layout and form on a laptop', async () => {
      expect.soft(await layoutProblems(page)).toEqual([]);
      expect.soft(await cutTables(page)).toEqual([]);
    });
    if (variant.locale === 'nl') {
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
    }
    await test.step('layout and form at 320 px, which is 400 % zoom on a laptop (1.4.10)', async () => {
      await page.emulateMedia({ colorScheme: 'light', contrast: 'no-preference' });
      await page.setViewportSize({ width: 320, height: 800 });
      expect.soft(await layoutProblems(page)).toEqual([]);
      await look(page, variant, '320px');
    });
  });
}
