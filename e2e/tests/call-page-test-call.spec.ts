/**
 * The test call in the call page (ADR 0136), walked in a browser: the start state without an
 * appointment time or a button that joins, the device check with the echo test in its place, the
 * record-and-play-back run with its two answers, the missing microphone, a speaker or a player that is refused, the
 * organisation's instruction video, and that nothing leaves
 * the page but our own pages.
 *
 * The page is the trial call of the seeded call-page booking (`fixtures.json`, `call_page`) on a
 * stack that runs with EMBEDDED_CALL_ENABLED: the emailed link sets the participant's cookie and
 * redirects to `/b/m/{reference}`, and the test call is `/test/call` under it. The devices are the
 * made-up ones of `call-page.ts` (an oscillator for the microphone), in every browser.
 */
import { expect, test, type Page } from '@playwright/test';

import { acceptAnySpeaker, spy, statuses } from '../call-page';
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

  await expect(page.locator('[data-call-state="start"] dl.details')).toContainText('Team');
  await expect(page.locator('[data-call-state="start"] dl.details')).not.toContainText('When');
  await expect(page.getByRole('button', { name: 'Test camera and microphone' })).toBeVisible();
  await expect(page.getByRole('button', { name: /^Join/ })).toHaveCount(0);
  await expect(page.locator('[data-call]')).not.toHaveAttribute('data-call-sdk', /.*/);
  await expect(page.locator('[data-call]')).toHaveAttribute('data-call-token-url', '');
});

test('the echo test: record, play back, and say that you heard yourself', async ({ page }) => {
  await spy(page, { devices: 'made-up' });
  await acceptAnySpeaker(page);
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
  await acceptAnySpeaker(page);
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

// The two ways the recording's own audio element can be refused: the speaker chosen in the check is gone
// (`setSinkId` rejects), or the browser will not play it (`play` rejects). Either way the question would ask about a
// sound that never came, so the page goes to the trouble step instead.
const refusals = {
  'a speaker that is gone': () => {
    (HTMLMediaElement.prototype as unknown as { setSinkId: (id: string) => Promise<void> }).setSinkId = function (
      this: HTMLMediaElement,
    ) {
      return this.hasAttribute('data-call-echo-audio')
        ? Promise.reject(new DOMException('gone', 'NotAllowedError'))
        : Promise.resolve();
    };
  },
  'a browser that will not play the recording': () => {
    (HTMLMediaElement.prototype as unknown as { setSinkId: () => Promise<void> }).setSinkId = async () => {};
    const play = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function (this: HTMLMediaElement) {
      return this.hasAttribute('data-call-echo-audio') ? Promise.reject(new DOMException('no', 'NotAllowedError')) : play.call(this);
    };
  },
};

for (const [name, refuse] of Object.entries(refusals)) {
  test(`${name}: the page says to check, not whether you heard yourself`, async ({ page }) => {
    await spy(page, { devices: 'made-up' });
    await page.addInitScript(refuse);
    await openTestCall(page);
    await page.getByRole('button', { name: 'Test camera and microphone' }).click();
    await expect(echo(page)).toBeVisible();
    if (await cannotRecord(page)) return;
    // The speaker is chosen in the check, as a participant does; the call's own audio element accepts it.
    await page.locator('#call-speaker').selectOption({ label: 'Speaker two' });

    await start(page).click();
    await expect(step(page)).toHaveAttribute('data-call-echo-step', 'trouble', { timeout: 30_000 });
    await expect(echo(page).getByText('Check the following, then try again:')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Yes, I hear myself' })).toBeHidden();
    await expectNoAxeViolations(page);
  });
}

test.describe('the organisation\'s instruction (ADR 0136 step 2)', () => {
  const section = (page: Page) => page.locator('.call-instruction');

  test('a video with captions that never starts by itself, and the same words as text', async ({ page }) => {
    await spy(page, { devices: 'made-up' });
    // Listening from the start, so the requests of the page's own load count too.
    const asked: string[] = [];
    page.on('request', (request) => asked.push(request.url()));
    await openTestCall(page);
    const origin = new URL(page.url()).origin;

    await expect(section(page).getByRole('heading', { level: 2, name: 'Watch first: how the trial call works' })).toBeVisible();
    const video = section(page).locator('video');
    await expect(video).toHaveAttribute('controls', '');
    await expect(video).not.toHaveAttribute('autoplay', /.*/);
    expect(await video.evaluate((el: HTMLVideoElement) => el.paused)).toBe(true);
    const track = video.locator('track');
    await expect(track).toHaveAttribute('kind', 'captions');
    await expect(track).toHaveAttribute('srclang', 'en');
    await expect(track).toHaveAttribute('label', 'Captions');

    // Both files are our own, versioned by their content, and the video answers a byte range.
    const videoSrc = (await video.getAttribute('src')) ?? '';
    const captionsSrc = (await track.getAttribute('src')) ?? '';
    expect(videoSrc).toMatch(/^\/o\/demo\/instruction\/en\/video\?v=[0-9a-f]{16}$/);
    expect(captionsSrc).toMatch(/^\/o\/demo\/instruction\/en\/captions\?v=[0-9a-f]{16}$/);
    const ranged = await page.request.get(videoSrc, { headers: { Range: 'bytes=0-9' } });
    expect(ranged.status()).toBe(206);
    expect(ranged.headers()['content-type']).toBe('video/mp4');
    expect(ranged.headers()['content-range']).toMatch(/^bytes 0-9\/\d+$/);
    const captions = await page.request.get(captionsSrc);
    expect(captions.status()).toBe(200);
    expect(await captions.text()).toMatch(/^WEBVTT/);

    // The transcript is behind a disclosure and reads in the same language, one paragraph each.
    const text = section(page).locator('details.call-instruction__text');
    await expect(text.getByText('Turn on your camera first.')).toBeHidden();
    await text.getByText('Read the text of the video').click();
    await expect(text.getByText('Turn on your camera first.')).toBeVisible();
    await expect(text.getByText('Then say something into the microphone.')).toBeVisible();
    await expectNoAxeViolations(page);
    expect(asked.filter((url) => url.startsWith('http') && !url.startsWith(origin))).toEqual([]);
  });

  test('the instruction follows the participant\'s language', async ({ page }) => {
    await spy(page, { devices: 'made-up' });
    await openTestCall(page);

    await page.goto(`${page.url().split('?')[0]}?lang=nl`);

    await expect(section(page).getByRole('heading', { level: 2, name: 'Kijk eerst: zo werkt het proefgesprek' })).toBeVisible();
    await expect(section(page).locator('video')).toHaveAttribute('src', /^\/o\/demo\/instruction\/nl\/video\?v=/);
    await expect(section(page).locator('track')).toHaveAttribute('srclang', 'nl');
    await section(page).getByText('Lees de tekst van de video').click();
    await expect(section(page).getByText('Zet eerst uw camera aan.')).toBeVisible();
  });

  test('an address with another version is not served (a replaced file is covered by the API tests)', async ({ page }) => {
    await openTestCall(page);

    const stale = await page.request.get('/o/demo/instruction/en/video?v=0000000000000000');

    expect(stale.status()).toBe(404);
  });
});
