/**
 * A1, book (ADR 0147 point 8): a participant books the first free time on the service's page,
 * confirms it (every booking asks for that, ADR 0056) and gets the confirmation email with the
 * management link; the planner signs in at the bundled identity provider and sees the appointment
 * in the service's agenda. Passed: the confirmation email holds a working management link, and
 * the planner's agenda has one more held appointment of a made-up participant at that time.
 */
import { target } from '../env';
import { expect, filed, test } from '../fixtures';
import { bookFirstFreeTime, confirmByMail, Mailbox, openManagePage, tidyUp } from '../participant';
import { SUBJECT } from '../shared';
import { AgendaDay, signIn } from '../staff';

test(
  'A1 een deelnemer boekt en de planner ziet de afspraak in de agenda',
  filed({ epic: 'Afspraken', feature: 'Boeken', story: 'A1 boeken', tags: ['@A1', '@phase1', '@mail'] }),
  async ({ page, browser, who, evidence }) => {
    const mailbox = new Mailbox(who, evidence);
    await mailbox.open();
    const booked = await bookFirstFreeTime(page, target.bookService(), who, evidence);

    const staff = await browser.newContext();
    const planner = await staff.newPage();
    const agenda = new AgendaDay(planner, booked.service, booked.day, booked.time);
    const before = await test.step('Planner meldt zich aan en telt de afspraken op dat tijdstip', async () => {
      await signIn(planner, target.planner());
      await agenda.open();
      return agenda.count();
    });

    await confirmByMail(page, mailbox, evidence);
    const confirmation = await mailbox.next(SUBJECT.confirmation, 'mail-bevestiging');
    await openManagePage(page, mailbox, confirmation, evidence);

    await test.step('Planner ziet de afspraak in de agenda', async () => {
      await expect.poll(async () => (await agenda.open(), (await agenda.count()).held), { timeout: 30_000 }).toBe(before.held + 1);
      await evidence.shot(planner, 'agenda');
    });

    await tidyUp(page, mailbox, confirmation, evidence);
    await staff.close();
  },
);
