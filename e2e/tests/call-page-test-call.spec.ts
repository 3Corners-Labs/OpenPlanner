/**
 * The test call in the call page (ADR 0136), walked in a browser: the start state without an
 * appointment time or a button that joins, the device check with the echo test in its place, the
 * record-and-play-back run with its two answers, the missing microphone, and that nothing leaves
 * the page but our own pages.
 *
 * The page is the trial call of the seeded call-page booking (`fixtures.json`, `call_page`) on a
 * stack that runs with EMBEDDED_CALL_ENABLED: the emailed link sets the participant's cookie and
 * redirects to `/b/m/{reference}`, and the test call is `/test/call` under it. The devices are the
 * made-up ones of `call-page.ts` (an oscillator for the microphone), in every browser.
 */
import { expect, test, type Page } from '@playwright/test';

import { spy, statuses } from '../call-page';
import { fixture } from '../pages';
import { expectNoAxeViolations } from '../helpers';

test.use({ locale: 'en-US' });

async function openTestCall(page: Page): Promise<void> {
  await page.goto(`${fixture('call_page')}?lang=en`);
  // The emailed link lands on the appointment's call page; the test call is `/test/call` under the booking.
  const base = new URL(page.url()).pathname.replace(/\/call\/?$/, '');
  await page.goto(`${base}/test/call?lang=en`);
  await expect(page.getByRole('heading', { level: 1, name: 'Trial call' })).toBeVisible();
}

// The texts are read inside the group: the page also keeps hidden copies of them for the live region.
const echo = (page: Page) => page.getByRole('group', { name: 'Hear yourself' });
/** The step of the echo test that shows now: a failed run names the step it stopped at. */
const step = (page: Page) => echo(page).locator('[data-call-echo-step]:not([hidden])');

/**
 * The made-up speakers do not exist, so a real browser refuses to send sound to them: they take
 * the sound, as the made-up microphone gives one. The page's own refusal path is a unit of its own.
 */
async function madeUpSpeakers(page: Page): Promise<void> {
  await page.addInitScript(() => {
    if ('setSinkId' in HTMLMediaElement.prototype) {
      (HTMLMediaElement.prototype as unknown as { setSinkId: () => Promise<void> }).setSinkId = async () => {};
    }
  });
}

/** A browser without MediaRecorder says so at once (the page's own answer); it cannot run the rest. */
async function cannotRecord(page: Page): Promise<boolean> {
  if (await page.evaluate(() => Boolean(window.MediaRecorder))) return false;
  await expect(step(page)).toHaveAttribute('data-call-echo-step', 'unsupported');
  await expect(echo(page).getByText(/cannot play back a recording/)).toBeVisible();
  return true;
}
const start = (page: Page) => page.getByRole('button', { name: 'Record and play back' });

test('the start state has no appointment time and no way into a call', async ({ page }) => {
  await spy(page, { devices: 'made-up' });
  await openTestCall(page);

  await expect(page.locator('dl.details')).toContainText('Team');
  await expect(page.locator('dl.details')).not.toContainText('When');
  await expect(page.getByRole('button', { name: 'Test camera and microphone' })).toBeVisible();
  await expect(page.getByRole('button', { name: /^Join/ })).toHaveCount(0);
  await expect(page.locator('[data-call]')).not.toHaveAttribute('data-call-sdk', /.*/);
  await expect(page.locator('[data-call]')).toHaveAttribute('data-call-token-url', '');
});

test('the echo test: record, play back, and say that you heard yourself', async ({ page }) => {
  await spy(page, { devices: 'made-up' });
  await madeUpSpeakers(page);
  await openTestCall(page);
  // From here on the page may ask only its own origin (the recording is held in memory, not sent).
  const external: string[] = [];
  const origin = new URL(page.url()).origin;
  page.on('request', (request) => {
    const url = request.url();
    if (url.startsWith('http') && !url.startsWith(origin)) external.push(url);
  });
  await page.getByRole('button', { name: 'Test camera and microphone' }).click();
  await expect(echo(page)).toBeVisible();
  if (await cannotRecord(page)) return;

  await start(page).click();
  await expect(echo(page).getByText('Recording. Speak now, for 5 seconds.')).toBeVisible();
  // The recording is played back by the page's audio context and the question follows.
  await expect(step(page)).toHaveAttribute('data-call-echo-step', 'question', { timeout: 30_000 });
  await expect(page.getByRole('button', { name: 'Yes, I hear myself' })).toBeFocused();
  expect(await statuses(page)).toContain('Playing your recording.');
  await expectNoAxeViolations(page);

  await page.getByRole('button', { name: 'Yes, I hear myself' }).click();
  await expect(echo(page).getByText('Good: your microphone and your speakers work.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible();
  expect(external).toEqual([]);
});

test('"not well" says what to look at, and trying again starts over', async ({ page }) => {
  await spy(page, { devices: 'made-up' });
  await madeUpSpeakers(page);
  await openTestCall(page);
  await page.getByRole('button', { name: 'Test camera and microphone' }).click();
  await expect(echo(page)).toBeVisible();
  if (await cannotRecord(page)) return;
  await start(page).click();
  await expect(step(page)).toHaveAttribute('data-call-echo-step', 'question', { timeout: 30_000 });

  await page.getByRole('button', { name: 'No, I hear nothing or not well' }).click();
  await expect(echo(page).getByText('Check the following, then try again:')).toBeVisible();
  await expect(echo(page).getByText('Use a headset, or move closer to the microphone.')).toBeVisible();
  await expectNoAxeViolations(page);

  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(echo(page).getByText('Recording. Speak now, for 5 seconds.')).toBeVisible();
});

test('without a microphone the test says so and the page keeps working', async ({ page }) => {
  await spy(page, { devices: 'none' });
  await openTestCall(page);
  await page.getByRole('button', { name: 'Test camera and microphone' }).click();
  await expect(echo(page)).toBeVisible();
  if (await cannotRecord(page)) return;

  await start(page).click();
  await expect(echo(page).getByText('No microphone is on.')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Back to the trial call page' })).toBeVisible();
});
