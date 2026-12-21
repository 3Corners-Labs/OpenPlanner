/**
 * The participant's side of the release scenarios: booking the first free time on a service's
 * page, confirming by the emailed link (ADR 0056), opening the management page from an email and
 * cancelling there. The steps are the verify-openplanner skill's (journey.mjs), with every emailed
 * link opened through `openEmailedLink`, so no token reaches a step title, an error or a report.
 */
import { expect, test, type Page } from '@playwright/test';

import { target } from './env';
import { type Evidence, mailRun, openEmailedLink, type Participant } from './fixtures';
import {
  chooseDay,
  confirmLinkIn,
  h1,
  HAS_TOKEN,
  linksIn,
  mailFor,
  manageLinkIn,
  NL,
  referenceOf,
  SUBJECT,
  statusText,
  T,
  until,
  waitForMail,
  waitH1,
  waitStatus,
  type MailMessage,
} from './shared';
import { timeClearOfNotice } from '../helpers';

/** An appointment the scenario made: where it lives and what the agenda shows of it. */
export type Booked = { service: string; day: string; start: string; time: string; reference?: string };

/** The scenario's mailbox in Mailpit: the messages seen so far, so each wait takes a new one. */
export class Mailbox {
  private readonly seen = new Set<string>();

  constructor(
    private readonly who: Participant,
    private readonly evidence: Evidence,
  ) {}

  /** Mark what is there already (from an earlier, failed run with the same id). */
  async open(): Promise<void> {
    for (const message of await mailFor(mailRun(this.who))) this.seen.add(message.ID);
  }

  /** Wait for a new message whose subject matches, keep a note of it (no body) and return it. */
  async next(subject: RegExp, note: string, links = true): Promise<MailMessage> {
    const run = mailRun(this.who);
    const message = await waitForMail(run, this.seen, subject);
    await this.evidence.email(note, message, linksIn(run, message, links).urls);
    return message;
  }

  manageLink(message: MailMessage): string {
    return manageLinkIn(mailRun(this.who), message);
  }

  confirmLink(message: MailMessage): string {
    return confirmLinkIn(mailRun(this.who), message);
  }
}

/** Book the first time of the first free day that lies clear of the service's minimum notice. */
export async function bookFirstFreeTime(page: Page, service: string, who: Participant, evidence: Evidence): Promise<Booked> {
  return test.step('Deelnemer boekt de eerste vrije tijd', async () => {
    await page.goto(`/g/${service}`);
    await page.locator('a.calendar__day').first().waitFor({ timeout: 30_000 });
    let day = await chooseDay(page);
    let time = await timeClearOfNotice(page, target.noticeMinutes());
    if (!time) {
      // Today's free times all lie inside the notice: the next free day.
      const next = page.locator('a.calendar__day').nth(1);
      day = await chooseDay(page, await next.getAttribute('data-day'));
      time = await timeClearOfNotice(page, target.noticeMinutes());
    }
    if (!time) throw new Error(`no free time clear of the notice on the first two free days of ${service}`);
    const start = (await time.getAttribute('value')) ?? '';
    const label = (await time.innerText()).trim();
    await evidence.shot(page, 'tijden');

    await time.click();
    await waitH1(page, NL.formTitle);
    await page.getByLabel(NL.firstName).fill(who.first);
    await page.getByLabel(NL.lastName).fill(who.last);
    await page.getByLabel(NL.email).fill(who.email);
    await evidence.shot(page, 'formulier');
    await page.getByRole('button', { name: NL.submit }).click();

    await waitH1(page, NL.bookedTitle);
    expect(await statusText(page)).toContain(NL.bookedText);
    await evidence.shot(page, 'controleer-uw-e-mail');
    return { service, day, start, time: label };
  });
}

/** Confirm by the link of the confirmation request (ADR 0056); return the booking reference. */
export async function confirmByMail(page: Page, mailbox: Mailbox, evidence: Evidence): Promise<string> {
  return test.step('Deelnemer bevestigt met de link uit de e-mail', async () => {
    const request = await mailbox.next(SUBJECT.confirmRequest, 'mail-bevestigingsverzoek');
    await openEmailedLink(page, mailbox.confirmLink(request));
    await until(`h1 "${NL.confirm}" on /b/m/<reference>/confirm`, async () =>
      /^\/b\/m\/[\w-]+\/confirm$/.test(new URL(page.url()).pathname) && (await h1(page)) === NL.confirm);
    // ADR 0093: the token is traded for a cookie; the address that stays holds none.
    expect(HAS_TOKEN.test(new URL(page.url()).pathname)).toBe(false);
    const reference = referenceOf(page);
    await evidence.shot(page, 'bevestigpagina');

    await page.getByRole('button', { name: NL.confirm }).click();
    await waitStatus(page, NL.confirmed);
    await expect(status(page, T.statusConfirmed)).toBeVisible();
    await evidence.shot(page, 'bevestigd');
    return reference;
  });
}

/** The status the management page shows (its "Status" detail), as a locator for `text`. */
export const status = (page: Page, text: string) =>
  page.getByRole('definition').filter({ hasText: new RegExp(`^\\s*${text}\\s*$`) });

/** Open the management page from an email's plain management link. */
export async function openManagePage(page: Page, mailbox: Mailbox, message: MailMessage, evidence: Evidence): Promise<string> {
  return test.step('Deelnemer opent de beheerpagina uit de e-mail', async () => {
    await openEmailedLink(page, mailbox.manageLink(message));
    await waitH1(page, NL.manageTitle);
    await evidence.shot(page, 'beheerpagina');
    return referenceOf(page);
  });
}

/** Cancel on the management page that is open. */
export async function cancelHere(page: Page, evidence: Evidence): Promise<void> {
  await test.step('Deelnemer annuleert de afspraak', async () => {
    await page.getByRole('link', { name: NL.cancel }).click();
    await waitH1(page, NL.cancel);
    await page.getByRole('button', { name: NL.cancelSubmit }).click();
    await waitStatus(page, NL.cancelledNotice);
    await evidence.shot(page, 'geannuleerd');
  });
}

/**
 * Leave the service as the scenario found it: cancel the appointment from the confirmation email
 * so the service's times do not fill up run after run. A scenario calls it after its checks.
 */
export async function tidyUp(page: Page, mailbox: Mailbox, confirmation: MailMessage, evidence: Evidence): Promise<void> {
  await test.step('Opruimen: de afspraak annuleren', async () => {
    await openEmailedLink(page, mailbox.manageLink(confirmation));
    await waitH1(page, NL.manageTitle);
    await cancelHere(page, evidence);
  });
}
