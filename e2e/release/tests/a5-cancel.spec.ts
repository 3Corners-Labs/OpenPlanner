/**
 * A5, cancel by the participant (ADR 0147 point 8): the participant opens the management link of
 * the confirmation email and cancels. Passed: the cancellation email arrives, the time is offered
 * again on the service's page, and the planner's agenda shows the appointment as cancelled.
 */
import { target } from '../env';
import { expect, filed, test } from '../fixtures';
import { bookFirstFreeTime, cancelHere, confirmByMail, Mailbox, openManagePage } from '../participant';
import { SUBJECT } from '../shared';
import { AgendaDay, signIn } from '../staff';

test(
  'A5 een deelnemer annuleert via de beheerlink',
  filed({ epic: 'Afspraken', feature: 'Annuleren', story: 'A5 annuleren door de deelnemer', tags: ['@A5', '@phase1', '@mail'] }),
  async ({ page, browser, who, evidence }) => {
    const mailbox = new Mailbox(who, evidence);
    await mailbox.open();
    const booked = await bookFirstFreeTime(page, target.bookService(), who, evidence);
    await confirmByMail(page, mailbox, evidence);
    const confirmation = await mailbox.next(SUBJECT.confirmation, 'mail-bevestiging');

    const staff = await browser.newContext();
    const planner = await staff.newPage();
    const agenda = new AgendaDay(planner, booked.service, booked.day, booked.time);
    const before = await test.step('Planner meldt zich aan en telt de afspraken op dat tijdstip', async () => {
      await signIn(planner, target.planner());
      await agenda.open();
      return agenda.count();
    });

    await openManagePage(page, mailbox, confirmation, evidence);
    await cancelHere(page, evidence);
    await mailbox.next(SUBJECT.cancellation, 'mail-annulering', false);

    await test.step('De tijd is weer vrij op de pagina van de dienst', async () => {
      await page.goto(`/g/${booked.service}?day=${booked.day}`);
      await expect(page.locator(`#times .time-button[value="${booked.start}"]`)).toHaveCount(1, { timeout: 30_000 });
      await evidence.shot(page, 'tijd-weer-vrij');
    });

    await test.step('Planner ziet de afspraak als geannuleerd', async () => {
      await expect
        .poll(async () => (await agenda.open(), await agenda.count()), { timeout: 30_000 })
        .toEqual({ cancelled: before.cancelled + 1, pending: before.pending, held: before.held - 1 });
      await evidence.shot(planner, 'agenda-geannuleerd');
    });
    await staff.close();
  },
);
