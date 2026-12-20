/**
 * V1, trial call on the call page (ADR 0071, 0123, 0136; ADR 0147 point 8), from the management
 * page of an appointment on the service whose join client is the call page (`embedded`). The
 * browser has its own fake camera and microphone (playwright.config.ts).
 *
 * For a call-page service the trial call is the call page in test mode (ADR 0136): no meeting, no
 * token, no video SDK and no request to the video platform; the echo test (record, play back, "do
 * you hear yourself?") stands where the join button would be. Passed: the device check reaches
 * "ready" with live camera and microphone tracks, the echo test ends on its success text, the page
 * asks nothing of another origin and loads no SDK, the browser reports no CSP violation, and the
 * back link leads to the trial call page. Joining a real meeting with the SDK is not on this
 * route since ADR 0136: the staff side's video scenarios (V2 onwards) take that path.
 */
import { watchCsp, watchExternal, type Violation } from '../browser';
import { target } from '../env';
import { expect, filed, test } from '../fixtures';
import { bookFirstFreeTime, confirmByMail, Mailbox, openManagePage, tidyUp } from '../participant';
import { SUBJECT, T, until, waitH1 } from '../shared';
import { acceptAnySpeaker, live, said, spy } from '../../call-page';

test(
  'V1 een deelnemer test camera en microfoon in het proefgesprek',
  filed({ epic: 'Video', feature: 'Proefgesprek', story: 'V1 proefgesprek op de gesprekspagina', tags: ['@V1', '@phase1', '@mail', '@video'] }),
  async ({ page, who, evidence }) => {
    await spy(page, { devices: 'real' });
    await acceptAnySpeaker(page);
    const violations = await watchCsp(page);
    const found: Violation[] = [];

    const mailbox = new Mailbox(who, evidence);
    await mailbox.open();
    await bookFirstFreeTime(page, target.videoService(), who, evidence);
    await confirmByMail(page, mailbox, evidence);
    const confirmation = await mailbox.next(SUBJECT.confirmation, 'mail-bevestiging');
    await openManagePage(page, mailbox, confirmation, evidence);

    await test.step('Deelnemer opent het proefgesprek', async () => {
      await page.getByRole('link', { name: T.trialFromManage }).click();
      await waitH1(page, T.trialTitle);
      await evidence.shot(page, 'proefgesprekpagina');
      await page.getByRole('link', { name: T.trialOpen }).click();
      // The test call keeps the trial page's heading; its address is /b/m/<reference>/test/call.
      await until('the test call', () => /\/test\/call$/.test(new URL(page.url()).pathname));
      await waitH1(page, T.trialTitle);
      await expect(page.locator('[data-call]')).not.toHaveAttribute('data-call-sdk', /.*/);
      await expect(page.locator('[data-call]')).toHaveAttribute('data-call-token-url', '');
    });

    const external = watchExternal(page, target.baseUrl());
    await test.step('Deelnemer test camera en microfoon', async () => {
      await page.getByRole('button', { name: T.callBegin }).click();
      await expect(page.getByRole('heading', { level: 1, name: T.callCheck })).toBeVisible();
      await said(page, T.callReady);
      const [video, audio] = await live(page);
      expect(video, 'live camera tracks').toBeGreaterThan(0);
      expect(audio, 'live microphone tracks').toBeGreaterThan(0);
      await evidence.shot(page, 'apparaten-klaar');
    });

    await test.step('Deelnemer hoort zichzelf terug', async () => {
      const echo = page.getByRole('group', { name: T.echoGroup });
      await echo.getByRole('button', { name: T.echoStart }).click();
      await expect(echo.locator('[data-call-echo-step="question"]')).toBeVisible({ timeout: 30_000 });
      await page.getByRole('button', { name: T.echoYes }).click();
      await expect(echo.getByText(T.echoHeard)).toBeVisible();
      await evidence.shot(page, 'echo-gelukt');
    });

    await test.step('Geen CSP-melding en geen verzoek naar buiten', async () => {
      found.push(...(await violations()));
      await evidence.note('csp-en-verzoeken', { violations: found, external: external() });
      expect(external(), 'requests to another origin').toEqual([]);
    });

    await test.step('Deelnemer verlaat het proefgesprek', async () => {
      await page.getByRole('link', { name: T.trialBack }).click();
      await until('the trial call page', () => /\/test$/.test(new URL(page.url()).pathname));
      await waitH1(page, T.trialTitle);
      found.push(...(await violations()));
      await evidence.shot(page, 'terug-op-proefgesprekpagina');
      expect(found, 'CSP violations').toEqual([]);
    });

    await tidyUp(page, mailbox, confirmation, evidence);
  },
);
