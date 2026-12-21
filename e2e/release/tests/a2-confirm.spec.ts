/**
 * A2, confirm by email (ADR 0056; ADR 0147 point 8): after booking, the participant gets the
 * confirmation request, opens its link (the token is traded for a cookie, ADR 0093, so the page's
 * address holds none) and confirms. Passed: the planner's agenda shows the appointment as not yet
 * confirmed before and as held after, the management page says "Bevestigd", and the confirmation
 * email arrives.
 */
import { target } from '../env';
import { expect, filed, test } from '../fixtures';
import { bookFirstFreeTime, confirmByMail, Mailbox, tidyUp } from '../participant';
import { SUBJECT } from '../shared';
import { AgendaDay, signIn } from '../staff';

test(
  'A2 een deelnemer bevestigt de afspraak met de link uit de e-mail',
  filed({ epic: 'Afspraken', feature: 'Bevestigen', story: 'A2 bevestigen per e-mail', tags: ['@A2', '@phase1', '@mail'] }),
  async ({ page, browser, who, evidence }) => {
    const mailbox = new Mailbox(who, evidence);
    await mailbox.open();

    const staff = await browser.newContext();
    const planner = await staff.newPage();
    await test.step('Planner meldt zich aan', async () => signIn(planner, target.planner()));

    const booked = await bookFirstFreeTime(page, target.bookService(), who, evidence);
    const agenda = new AgendaDay(planner, booked.service, booked.day, booked.time);
    const pending = await test.step('Planner ziet de afspraak als niet bevestigd', async () => {
      await agenda.open();
      const seen = await agenda.count();
      expect(seen.pending).toBeGreaterThan(0);
      await evidence.shot(planner, 'agenda-niet-bevestigd');
      return seen;
    });

    await confirmByMail(page, mailbox, evidence);
    const confirmation = await mailbox.next(SUBJECT.confirmation, 'mail-bevestiging');

    await test.step('Planner ziet de afspraak als bevestigd', async () => {
      await expect
        .poll(async () => (await agenda.open(), await agenda.count()), { timeout: 30_000 })
        .toEqual({ cancelled: pending.cancelled, pending: pending.pending - 1, held: pending.held + 1 });
      await evidence.shot(planner, 'agenda-bevestigd');
    });

    await tidyUp(page, mailbox, confirmation, evidence);
    await staff.close();
  },
);
